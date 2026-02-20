"""
Pipecat voice bot — Email Assistant pipeline.

Pipeline:
  Daily WebRTC input
    → Deepgram STT
    → OpenAI LLM context aggregator (user turn)
    → OpenAI GPT-4o (with email function tools)
    → OpenAI TTS
    → Daily WebRTC output
    → OpenAI LLM context aggregator (assistant turn)

Long-running tasks:
  When an email function may take time (e.g. reading large attachments), the
  LLM is prompted to say "let me look that up, it may take a moment" before
  calling the tool.  For truly background tasks (triggered by the user but
  not blocking the conversation), the function queues an asyncio task and
  injects the result back into the pipeline when ready.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime

from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMMessagesFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.openai.tts import OpenAITTSService
from pipecat.transports.services.daily import DailyParams, DailyTransport
from pipecat.services.llm_service import FunctionCallParams



from email_tools import extract_attachment_content
from nylas_service import NylasService


# ─── System prompt ────────────────────────────────────────────────────────────

SYSTEM_PROMPT = f"""You are a helpful personal email assistant with access to the user's email inbox.
Today's date is {datetime.now().strftime("%A, %B %d, %Y")}.

You can:
- List and search emails
- Read the full content of individual emails
- Read and analyse email attachments (PDFs, Word documents, spreadsheets, images, etc.)
- Answer questions about email content

Guidelines:
1. Before calling any tool, briefly acknowledge what you are about to do — for example:
   "Let me check your inbox." or "I'll pull up that email now."
2. For attachment processing, always warn the user first:
   "Reading that attachment will take a moment — please hold on."
3. When a background task finishes, proactively tell the user:
   "I've finished processing that — here's what I found: ..."
4. If asked about an email you haven't retrieved yet, use the search or get_email tool first.
5. Keep responses concise and conversational — you are speaking, not writing.
6. Refer to email senders by their first name when possible.
7. Do not read out raw HTML; summarise the plain-text content instead.
"""

# ─── Tool definitions (OpenAI function-calling format) ────────────────────────

EMAIL_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_emails",
            "description": (
                "List recent emails from the inbox. Returns id, subject, sender, "
                "date, unread status, whether there are attachments, and a short snippet."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Number of emails to return (1-50). Default 10.",
                    },
                    "subject": {
                        "type": "string",
                        "description": "Filter by subject keyword.",
                    },
                    "sender": {
                        "type": "string",
                        "description": "Filter by sender email address.",
                    },
                    "unread_only": {
                        "type": "boolean",
                        "description": "Return only unread emails.",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_email",
            "description": (
                "Retrieve the full content of a single email by its ID, "
                "including the body and a list of attachments with their IDs."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "message_id": {
                        "type": "string",
                        "description": "The email message ID.",
                    }
                },
                "required": ["message_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_emails",
            "description": "Full-text search across the inbox (subject and body).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The search query string.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum results (1-50). Default 10.",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_attachment",
            "description": (
                "Download and extract the text content of an email attachment. "
                "Supports PDF, Word, Excel, plain text, and images. "
                "IMPORTANT: Always tell the user this will take a moment before calling this tool."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "message_id": {
                        "type": "string",
                        "description": "The parent email message ID.",
                    },
                    "attachment_id": {
                        "type": "string",
                        "description": "The attachment ID from the email's attachments list.",
                    },
                    "filename": {
                        "type": "string",
                        "description": "The attachment filename (used to infer type).",
                    },
                    "content_type": {
                        "type": "string",
                        "description": "The attachment MIME content type.",
                    },
                },
                "required": ["message_id", "attachment_id"],
            },
        },
    },
]


# ─── Bot runner ───────────────────────────────────────────────────────────────

async def run_bot(room_url: str, token: str) -> None:
    """
    Build and run the Pipecat pipeline.
    Exits when the Daily room is empty or the session is ended.
    """
    nylas = NylasService()
    logger.info(f"run_bot called — room_url={room_url}")

    # ── Transport ────────────────────────────────────────────────────────────
    transport = DailyTransport(
        room_url,
        token,
        "Email Assistant",
        DailyParams(
            audio_out_enabled=True,
            vad_enabled=True,
            vad_analyzer=SileroVADAnalyzer(),
            transcription_enabled=False,  # We use Deepgram directly
        ),
    )

    # ── STT ──────────────────────────────────────────────────────────────────
    stt = DeepgramSTTService(api_key=os.environ["DEEPGRAM_API_KEY"])

    # ── TTS ──────────────────────────────────────────────────────────────────
    tts = OpenAITTSService(
        api_key=os.environ["OPENAI_API_KEY"],
        voice="alloy",
    )

    # ── LLM ──────────────────────────────────────────────────────────────────
    llm = OpenAILLMService(
        api_key=os.environ["OPENAI_API_KEY"],
        model="gpt-4o",
    )

    # ── Context ──────────────────────────────────────────────────────────────
    context = OpenAILLMContext(
        messages=[{"role": "system", "content": SYSTEM_PROMPT}],
        tools=EMAIL_TOOLS,
    )
    context_aggregator = llm.create_context_aggregator(context)

    # ── Pipeline ─────────────────────────────────────────────────────────────
    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            context_aggregator.user(),
            llm,
            tts,
            transport.output(),
            context_aggregator.assistant(),
        ]
    )

    task = PipelineTask(
        pipeline,
        params=PipelineParams(allow_interruptions=True),
    )

    # ── Register tool handlers ────────────────────────────────────────────────

    async def handle_list_emails(params: FunctionCallParams):
        logger.info(f"list_emails called with {params.arguments}")
        results = nylas.list_emails(
            limit=params.arguments.get("limit", 10),
            subject=params.arguments.get("subject"),
            sender=params.arguments.get("sender"),
            unread_only=params.arguments.get("unread_only", False),
        )
        await params.result_callback(json.dumps(results))

    llm.register_function("list_emails", handle_list_emails)

    async def handle_get_email(params: FunctionCallParams):
        logger.info(f"get_email called with {params.arguments}")
        email = nylas.get_email(params.arguments["message_id"])
        await params.result_callback(json.dumps(email))

    llm.register_function("get_email", handle_get_email)


    async def handle_search_emails(params: FunctionCallParams):
        logger.info(f"search_emails called with {params.arguments}")
        results = nylas.search_emails(
            query=params.arguments["query"],
            limit=params.arguments.get("limit", 10),
        )
        await params.result_callback(json.dumps(results))

    llm.register_function("search_emails", handle_search_emails)


    async def handle_read_attachment(params: FunctionCallParams):
        logger.info(f"read_attachment called with {params.arguments}")
        message_id = params.arguments["message_id"]
        attachment_id = params.arguments["attachment_id"]
        filename = params.arguments.get("filename", "attachment")
        content_type = params.arguments.get("content_type", "application/octet-stream")

        data = nylas.download_attachment(attachment_id, message_id)
        if data is None:
            await params.result_callback(json.dumps({"error": "Could not download attachment"}))
            return

        content = await extract_attachment_content(data, filename, content_type)
        await params.result_callback(json.dumps(content))

    llm.register_function("read_attachment", handle_read_attachment)

    # ── Transport event handlers ──────────────────────────────────────────────

    @transport.event_handler("on_first_participant_joined")
    async def on_first_participant_joined(transport_obj, participant):
        print(f"DEBUG [bot] first participant joined: id={participant['id']}")
        logger.info(f"First participant joined: {participant['id']}")

    @transport.event_handler("on_participant_left")
    async def on_participant_left(transport_obj, participant, reason):
        print(f"DEBUG [bot] participant left: id={participant['id']} reason={reason}")
        logger.info(f"Participant left: {participant['id']} ({reason})")
        await task.cancel()

    # ── Run ──────────────────────────────────────────────────────────────────
    print("DEBUG [bot] all handlers registered — starting pipeline runner")
    runner = PipelineRunner()
    await runner.run(task)
    print("DEBUG [bot] pipeline runner finished")
