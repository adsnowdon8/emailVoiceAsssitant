"""
Attachment content extraction.

Supports:
  - PDF  → text via pypdf
  - Word (.docx) → text via python-docx
  - Excel (.xlsx / .xls) → cell text via openpyxl
  - Plain text / CSV / Markdown → decoded UTF-8
  - Images → description via OpenAI GPT-4o vision
  - Everything else → notice that content cannot be extracted
"""

from __future__ import annotations

import io
import os
from typing import Any

from loguru import logger


# ─── PDF ──────────────────────────────────────────────────────────────────────

def extract_pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages = []
        for page in reader.pages:
            text = page.extract_text() or ""
            pages.append(text)
        combined = "\n".join(pages).strip()
        if not combined:
            return "[PDF contains no extractable text (may be scanned/image-based)]"
        # Truncate very large PDFs to avoid overflowing the context
        if len(combined) > 12_000:
            combined = combined[:12_000] + "\n\n[… content truncated for brevity …]"
        return combined
    except Exception as exc:
        logger.error(f"PDF extraction error: {exc}")
        return f"[Could not extract PDF text: {exc}]"


# ─── Word ─────────────────────────────────────────────────────────────────────

def extract_docx_text(data: bytes) -> str:
    try:
        from docx import Document

        doc = Document(io.BytesIO(data))
        text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        if len(text) > 12_000:
            text = text[:12_000] + "\n\n[… content truncated …]"
        return text or "[Document appears to be empty]"
    except Exception as exc:
        logger.error(f"DOCX extraction error: {exc}")
        return f"[Could not extract Word document text: {exc}]"


# ─── Excel ────────────────────────────────────────────────────────────────────

def extract_xlsx_text(data: bytes) -> str:
    try:
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        parts: list[str] = []
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            parts.append(f"--- Sheet: {sheet_name} ---")
            for row in ws.iter_rows(values_only=True):
                row_text = "\t".join("" if c is None else str(c) for c in row)
                if row_text.strip():
                    parts.append(row_text)
        result = "\n".join(parts)
        if len(result) > 12_000:
            result = result[:12_000] + "\n\n[… content truncated …]"
        return result or "[Spreadsheet appears to be empty]"
    except Exception as exc:
        logger.error(f"XLSX extraction error: {exc}")
        return f"[Could not extract spreadsheet text: {exc}]"


# ─── Images ───────────────────────────────────────────────────────────────────

async def describe_image(data: bytes, content_type: str) -> str:
    """Use OpenAI GPT-4o vision to describe an image attachment."""
    try:
        import base64
        import httpx

        api_key = os.getenv("OPENAI_API_KEY", "")
        if not api_key:
            return "[Image description unavailable: OPENAI_API_KEY not set]"

        # Strip any parameters (e.g. 'image/png; name="..."') — OpenAI wants bare MIME type
        mime_type = content_type.split(";")[0].strip()

        b64 = base64.b64encode(data).decode()
        payload = {
            "model": "gpt-4o-mini",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime_type};base64,{b64}",
                                "detail": "low",
                            },
                        },
                        {
                            "type": "text",
                            "text": (
                                "Describe the content of this image in detail. "
                                "If it contains text, transcribe it. "
                                "If it is a chart or graph, describe the data shown."
                            ),
                        },
                    ],
                }
            ],
            "max_tokens": 1024,
        }

        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
            )
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"]

    except Exception as exc:
        logger.error(f"Image description error: {exc}")
        return f"[Could not describe image: {exc}]"


# ─── Plain text ───────────────────────────────────────────────────────────────

def extract_text(data: bytes) -> str:
    for encoding in ("utf-8", "latin-1", "cp1252"):
        try:
            text = data.decode(encoding)
            if len(text) > 12_000:
                text = text[:12_000] + "\n\n[… content truncated …]"
            return text
        except UnicodeDecodeError:
            continue
    return "[Could not decode text file]"


# ─── Dispatcher ───────────────────────────────────────────────────────────────

async def extract_attachment_content(
    data: bytes, filename: str, content_type: str
) -> dict[str, Any]:
    """
    Route to the correct extractor based on file type.
    Returns {"filename": ..., "content_type": ..., "text": ...}
    """
    ct = (content_type or "").lower()
    fn = (filename or "").lower()

    if ct == "application/pdf" or fn.endswith(".pdf"):
        text = extract_pdf_text(data)
    elif ct in (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/msword",
    ) or fn.endswith((".docx", ".doc")):
        text = extract_docx_text(data)
    elif ct in (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-excel",
    ) or fn.endswith((".xlsx", ".xls")):
        text = extract_xlsx_text(data)
    elif ct.startswith("image/") or fn.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")):
        # Use the extension to build a valid MIME type if content_type wasn't provided
        if not ct.startswith("image/"):
            ext = fn.rsplit(".", 1)[-1]
            ct = f"image/{ext}"
        text = await describe_image(data, ct)
    elif ct.startswith("text/") or fn.endswith((".txt", ".csv", ".md", ".log")):
        text = extract_text(data)
    else:
        text = (
            f"[Unsupported attachment type '{content_type}'. "
            "Cannot extract content from this file.]"
        )

    return {"filename": filename, "content_type": content_type, "text": text}
