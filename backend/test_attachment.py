"""
Smoke-test for read_attachment.

Finds the first email that has an attachment, downloads it, and runs it
through extract_attachment_content — printing the extracted text.

Run from the backend directory:  python test_attachment.py
"""

from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

import asyncio
import os
from nylas_service import NylasService
from email_tools import extract_attachment_content

api_key = os.getenv("NYLAS_API_KEY", "")
grant_id = os.getenv("NYLAS_GRANT_ID", "")
print(f"NYLAS_API_KEY  : {'SET (' + api_key[:6] + '…)' if api_key else 'NOT SET'}")
print(f"NYLAS_GRANT_ID : {'SET (' + grant_id[:6] + '…)' if grant_id else 'NOT SET'}")

svc = NylasService()


async def main():
    # ── Find an email with attachments ───────────────────────────────────────
    print("\n── searching for emails with attachments ──────────────────────────────")
    try:
        results, *_ = svc.client.messages.list(
            svc.grant_id,
            query_params={"has_attachment": True, "limit": 5},
        )
        emails_with_attachments = [svc._message_summary(m) for m in results]
    except Exception as exc:
        print(f"  ERROR querying Nylas: {exc}")
        return

    if not emails_with_attachments:
        print("  No emails with attachments found.")
        return

    print(f"  Found {len(emails_with_attachments)} email(s) with attachments")

    # ── Get the full email to retrieve attachment metadata ───────────────────
    target = emails_with_attachments[0]
    print(f"\n── get_email: {target['subject']!r} ───────────────────────────────────")
    detail = svc.get_email(target["id"])
    if "error" in detail:
        print(f"  ERROR: {detail['error']}")
        return

    attachments = detail.get("attachments", [])
    if not attachments:
        print("  No attachment metadata returned.")
        return

    for att in attachments:
        print(f"  Attachment: {att['filename']!r}  type={att['content_type']}  size={att['size']} bytes")

    # ── Download and extract the first attachment ─────────────────────────────
    att = attachments[0]
    print(f"\n── read_attachment: {att['filename']!r} ─────────────────────────────────")
    data = svc.download_attachment(att["id"], target["id"])
    if data is None:
        print("  ERROR: download returned None")
        return

    print(f"  Downloaded {len(data)} bytes")
    print(f"  Extracting content from filename={att['filename']!r}  type={att['content_type']!r}")

    result = await extract_attachment_content(data, att["filename"], att["content_type"])

    print(f"  Filename     : {result['filename']}")
    print(f"  Content-Type : {result['content_type']}")
    print(f"  Extracted text ({len(result['text'])} chars):")
    preview = result["text"][:500].replace("\n", " ")
    print(f"    {preview}{'…' if len(result['text']) > 500 else ''}")


asyncio.run(main())
print("\n── done ───────────────────────────────────────────────────────────────\n")
