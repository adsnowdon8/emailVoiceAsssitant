"""
FastAPI backend for the Email Voice Assistant.

Endpoints:
  GET  /api/health                  — health check
  POST /api/session/start           — create Daily room + launch Pipecat bot
  DELETE /api/session/{session_id}  — end a session
  GET  /api/nylas/auth              — start Nylas OAuth flow
  GET  /api/nylas/callback          — OAuth callback (exchange code for grant)
"""

from __future__ import annotations

import asyncio
import os
import uuid
from contextlib import asynccontextmanager

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, JSONResponse
from loguru import logger
from pydantic import BaseModel

load_dotenv()

# ─── Active bot tasks ─────────────────────────────────────────────────────────
# Maps session_id → asyncio.Task
_bot_tasks: dict[str, asyncio.Task] = {}

# ─── Lifespan ─────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Email Voice Assistant backend starting up.")
    yield
    # Cancel all running bot tasks on shutdown
    for task in _bot_tasks.values():
        task.cancel()
    logger.info("Backend shutting down.")


# ─── App ──────────────────────────────────────────────────────────────────────

app = FastAPI(title="Email Voice Assistant", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        os.getenv("FRONTEND_URL", "http://localhost:5173"),
        "http://localhost:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─── Daily.co helpers ─────────────────────────────────────────────────────────

DAILY_API_URL = "https://api.daily.co/v1"


async def create_daily_room() -> dict:
    """Create an ephemeral Daily.co room valid for 2 hours."""
    api_key = os.environ.get("DAILY_API_KEY")
    if not api_key:
        raise HTTPException(status_code=500, detail="DAILY_API_KEY not configured")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{DAILY_API_URL}/rooms",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "properties": {
                        "exp": int(__import__("time").time()) + 7200,
                        "enable_prejoin_ui": False,
                    }
                },
            )
            print(f"DEBUG: Daily responded with status {resp.status_code}")
            
            if resp.status_code != 200:
                error_msg = f"Daily API error: {resp.status_code} - {resp.text}"
                print(f"DEBUG ERROR: {error_msg}")
                raise HTTPException(status_code=502, detail=error_msg)

            return resp.json()

    except httpx.ConnectError:
        print("DEBUG ERROR: Could not connect to Daily API. Check your DAILY_API_URL or internet.")
        raise HTTPException(status_code=503, detail="Service Unreachable")
    except Exception as e:
        print(f"DEBUG ERROR: Unexpected error: {type(e).__name__} - {e}")
        raise HTTPException(status_code=500, detail=str(e))
    


async def create_daily_token(room_name: str, is_owner: bool = False) -> str:
    """Create a meeting token for a Daily room."""
    api_key = os.environ.get("DAILY_API_KEY")
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{DAILY_API_URL}/meeting-tokens",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "properties": {
                    "room_name": room_name,
                    "is_owner": is_owner,
                    "exp": int(__import__("time").time()) + 7200,
                }
            },
        )
        if resp.status_code != 200:
            raise HTTPException(status_code=502, detail=f"Daily token error: {resp.text}")
        return resp.json()["token"]


# ─── Routes ───────────────────────────────────────────────────────────────────

@app.get("/api/health")
async def health():
    return {"status": "ok", "nylas_grant_configured": bool(os.getenv("NYLAS_GRANT_ID"))}


class StartSessionResponse(BaseModel):
    session_id: str
    room_url: str
    token: str


@app.post("/api/session/start", response_model=StartSessionResponse)
async def start_session():
    """
    1. Create a Daily.co room.
    2. Mint a participant token for the browser.
    3. Launch the Pipecat bot as a background task.
    4. Return the room URL + token to the frontend.
    """

    room = await create_daily_room()
    room_url: str = room["url"]
    room_name: str = room["name"]
    # Token for the human participant (browser)
    user_token = await create_daily_token(room_name, is_owner=False)
    # Token for the bot (owner so it can manage the room)
    bot_token = await create_daily_token(room_name, is_owner=True)
    print('DEBUG use and bot tokens:',user_token, bot_token)
    session_id = str(uuid.uuid4())

    # Launch bot in background
    async def _run_bot():
        # Import here to avoid loading heavy deps at startup
        from bot import run_bot
        try:
            await run_bot(room_url, bot_token)
        except asyncio.CancelledError:
            logger.info(f"Bot task for session {session_id} was cancelled.")
        except Exception as exc:
            logger.error(f"Bot task error for session {session_id}: {exc}")
        finally:
            _bot_tasks.pop(session_id, None)

    bot_task = asyncio.create_task(_run_bot())
    _bot_tasks[session_id] = bot_task

    logger.info(f"Session {session_id} started — room: {room_url}")

    return StartSessionResponse(
        session_id=session_id,
        room_url=room_url,
        token=user_token,
    )


@app.delete("/api/session/{session_id}")
async def end_session(session_id: str):
    """Cancel the bot task for a session."""
    task = _bot_tasks.pop(session_id, None)
    if task and not task.done():
        task.cancel()
        logger.info(f"Session {session_id} cancelled by user.")
    return {"status": "ended"}


# ─── Nylas OAuth ──────────────────────────────────────────────────────────────

@app.get("/api/nylas/auth")
async def nylas_auth():
    """Redirect the browser to the Nylas OAuth consent page."""
    from nylas_service import NylasService

    redirect_uri = os.getenv("NYLAS_REDIRECT_URI", "http://localhost:8000/api/nylas/callback")
    service = NylasService()
    auth_url = service.get_auth_url(redirect_uri)
    return RedirectResponse(url=auth_url)


@app.get("/api/nylas/callback")
async def nylas_callback(code: str = Query(...)):
    """
    Exchange the OAuth code for a grant ID.
    In production you'd persist this; here we just display it so the user
    can copy it into their .env file.
    """
    from nylas_service import NylasService

    redirect_uri = os.getenv("NYLAS_REDIRECT_URI", "http://localhost:8000/api/nylas/callback")
    service = NylasService()
    result = service.exchange_code_for_grant(code, redirect_uri)

    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])

    grant_id = result.get("grant_id", "")
    email = result.get("email", "")

    logger.success(f"Nylas OAuth complete — grant_id={grant_id}, email={email}")

    return JSONResponse(
        content={
            "message": (
                f"Successfully connected {email}. "
                f"Add NYLAS_GRANT_ID={grant_id} to your .env file and restart the server."
            ),
            "grant_id": grant_id,
            "email": email,
        }
    )
