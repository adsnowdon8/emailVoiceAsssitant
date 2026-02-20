"""
Nylas email service — wraps the Nylas v3 Python SDK.

All methods return plain dicts/lists so they can be JSON-serialised and passed
directly to the LLM as tool results.
"""

from __future__ import annotations

import base64
import os
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

from bs4 import BeautifulSoup
from loguru import logger
from nylas import Client  # nylas >= 6.x uses this import


# ─── Email body cleaning ──────────────────────────────────────────────────────

def html_to_plain_text(html_content: str) -> str:
    if not html_content:
        return ""
    soup = BeautifulSoup(html_content, "html.parser")
    for element in soup(["script", "style", "header", "footer", "nav"]):
        element.decompose()
    text = soup.get_text(separator=" ")
    return re.sub(r'\s+', ' ', text).strip()


def strip_email_garbage(text: str) -> str:
    text = "".join(ch for ch in text if unicodedata.category(ch)[0] != "C")
    garbage_patterns = [
        r'Unsubscribe',
        r'View (this email )?in (your )?browser',
        r'Manage (your )?preferences',
        r'© \d{4} .* All rights reserved',
        r'Privacy Policy',
        r'Terms of Service',
    ]
    for pattern in garbage_patterns:
        text = re.compile(pattern, re.IGNORECASE).sub('', text)
    text = re.sub(r'\s*\.+\s*', '. ', text)
    text = re.sub(r'/[a-zA-Z0-9]+>', '', text)
    text = re.sub(r'&#[xX]?[0-9a-fA-F]+;?', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text[:4000]


def refine_for_llm(text: str) -> str:
    segments = re.split(r'([.!?])', text)
    unique_segments = []
    seen: set[str] = set()
    for i in range(0, len(segments) - 1, 2):
        sentence = (segments[i] + segments[i + 1]).strip()
        if sentence.lower() not in seen:
            unique_segments.append(sentence)
            seen.add(sentence.lower())
    text = " ".join(unique_segments)
    guillotine_phrases = [
        r"Terms and Conditions",
        r"Privacy Policy",
        r"This email is coming from",
        r"All rights reserved",
    ]
    for phrase in guillotine_phrases:
        match = re.search(phrase, text, re.IGNORECASE)
        if match:
            text = text[:match.start()]
    return text.strip()


def clean_email_body(raw_body: str) -> str:
    """Full pipeline: HTML → plain text → strip garbage → refine for LLM."""
    text = html_to_plain_text(raw_body)
    text = strip_email_garbage(text)
    text = refine_for_llm(text)
    return text


class NylasService:
    def __init__(self) -> None:
        api_key = os.getenv("NYLAS_API_KEY")
        api_uri = os.getenv("NYLAS_API_URI", "https://api.us.nylas.com")
        if not api_key:
            raise ValueError("NYLAS_API_KEY is not set")
        self.client = Client(api_key=api_key, api_uri=api_uri)
        self.grant_id = os.getenv("NYLAS_GRANT_ID", "")

    # ──────────────────────────────────────────────────────────────────────────
    # Email listing / retrieval
    # ──────────────────────────────────────────────────────────────────────────

    def list_emails(
        self,
        limit: int = 10,
        subject: str | None = None,
        sender: str | None = None,
        unread_only: bool = False,
    ) -> list[dict]:
        """Return a list of email summaries (no body)."""
        three_weeks_ago = int((datetime.now(timezone.utc) - timedelta(weeks=3)).timestamp())
        query: dict[str, Any] = {"limit": min(limit, 50), "received_after": three_weeks_ago}
        if subject:
            query["subject"] = subject
        if sender:
            query["from"] = sender
        if unread_only:
            query["unread"] = True

        try:
            messages, _, _ = self.client.messages.list(
                self.grant_id, query_params=query
            )
            return [self._message_summary(m) for m in messages]
        except Exception as exc:
            logger.error(f"list_emails error: {exc}")
            return []

    def get_email(self, message_id: str) -> dict:
        """Return full email including body and attachment metadata."""
        try:
            message, _ = self.client.messages.find(self.grant_id, message_id)
            return self._message_detail(message)
        except Exception as exc:
            logger.error(f"get_email error: {exc}")
            return {"error": str(exc)}

    def search_emails(self, query: str, limit: int = 10) -> list[dict]:
        """Full-text search across subject and body."""
        try:
            messages, _, _ = self.client.messages.list(
                self.grant_id,
                query_params={"search_query_native": query, "limit": min(limit, 50)},
            )
            return [self._message_summary(m) for m in messages]
        except Exception as exc:
            logger.error(f"search_emails error: {exc}")
            return []

    # ──────────────────────────────────────────────────────────────────────────
    # Attachment retrieval
    # ──────────────────────────────────────────────────────────────────────────

    def download_attachment(self, attachment_id: str, message_id: str) -> bytes | None:
        """Download raw attachment bytes."""
        try:
            response = self.client.attachments.download(
                self.grant_id,
                attachment_id,
                query_params={"message_id": message_id},
            )
            # Nylas SDK returns a requests.Response object
            if hasattr(response, "content"):
                content = response.content
                # Sometimes Nylas wraps the file in a JSON envelope: {"request_id":..., "data":"<base64>"}
                if content.startswith(b"{"):
                    try:
                        import json as _json
                        body = _json.loads(content)
                        if "data" in body:
                            return base64.b64decode(body["data"])
                    except Exception:
                        pass
                return content
            if hasattr(response, "data"):
                data = response.data
                if isinstance(data, str):
                    return base64.b64decode(data)
                return bytes(data)
            if isinstance(response, (bytes, bytearray)):
                return bytes(response)
            logger.error(f"download_attachment: unrecognised response structure: {response!r}")
            return None
        except Exception as exc:
            logger.error(f"download_attachment error: {exc}", exc_info=True)
            return None

    # ──────────────────────────────────────────────────────────────────────────
    # OAuth helpers (used by main.py)
    # ──────────────────────────────────────────────────────────────────────────

    def get_auth_url(self, redirect_uri: str) -> str:
        """Build the Nylas OAuth authorization URL."""
        client_id = os.getenv("NYLAS_API_KEY", "")
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "access_type": "online",
        }
        api_uri = os.getenv("NYLAS_API_URI", "https://api.us.nylas.com")
        query_string = "&".join(f"{k}={v}" for k, v in params.items())
        return f"{api_uri}/v3/connect/auth?{query_string}"

    def exchange_code_for_grant(self, code: str, redirect_uri: str) -> dict:
        """Exchange OAuth code for a grant."""
        try:
            client_id = os.getenv("NYLAS_API_KEY", "")
            client_secret = os.getenv("NYLAS_CLIENT_SECRET", "")
            result = self.client.auth.exchange_code_for_token(
                {
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": redirect_uri,
                    "code": code,
                }
            )
            return {"grant_id": result.grant_id, "email": result.email}
        except Exception as exc:
            logger.error(f"exchange_code error: {exc}")
            return {"error": str(exc)}

    # ──────────────────────────────────────────────────────────────────────────
    # Private helpers
    # ──────────────────────────────────────────────────────────────────────────

    @staticmethod
    def _parse_address(addr) -> dict:
        """Handle both object-style (addr.name) and dict-style (addr['name']) responses."""
        if isinstance(addr, dict):
            return {"name": addr.get("name", ""), "email": addr.get("email", "")}
        return {"name": getattr(addr, "name", ""), "email": getattr(addr, "email", "")}

    @staticmethod
    def _parse_attachment(att) -> dict:
        if isinstance(att, dict):
            return {
                "id": att.get("id", ""),
                "filename": att.get("filename") or "attachment",
                "content_type": att.get("content_type") or "application/octet-stream",
                "size": att.get("size") or 0,
            }
        return {
            "id": getattr(att, "id", ""),
            "filename": getattr(att, "filename", None) or "attachment",
            "content_type": getattr(att, "content_type", None) or "application/octet-stream",
            "size": getattr(att, "size", None) or 0,
        }

    def _message_summary(self, msg) -> dict:
        return {
            "id": msg.id,
            "subject": msg.subject or "(no subject)",
            "from": [self._parse_address(f) for f in (msg.from_ or [])],
            "date": msg.date,
            "unread": msg.unread,
            "has_attachments": bool(msg.attachments),
            "snippet": (msg.snippet or "")[:200],
        }

    def _message_detail(self, msg) -> dict:
        return {
            "id": msg.id,
            "subject": msg.subject or "(no subject)",
            "from": [self._parse_address(f) for f in (msg.from_ or [])],
            "to": [self._parse_address(t) for t in (msg.to or [])],
            "date": msg.date,
            "body": clean_email_body(msg.body or ""),
            "attachments": [self._parse_attachment(a) for a in (msg.attachments or [])],
        }
