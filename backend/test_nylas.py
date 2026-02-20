"""
Quick smoke-test for NylasService.
Run from the backend directory:  python test_nylas.py
"""

from pathlib import Path
from dotenv import load_dotenv
from datetime import datetime, timedelta, timezone

# Load .env from the project root regardless of where this script is run from
load_dotenv(Path(__file__).parent.parent / ".env")

import os
from nylas_service import NylasService

api_key = os.getenv("NYLAS_API_KEY", "")
grant_id = os.getenv("NYLAS_GRANT_ID", "")
print(f"NYLAS_API_KEY  : {'SET (' + api_key[:6] + '…)' if api_key else 'NOT SET'}")
print(f"NYLAS_GRANT_ID : {'SET (' + grant_id[:6] + '…)' if grant_id else 'NOT SET'}")

svc = NylasService()

print("\n── list_emails (limit=5) ──────────────────────────────────────────────")
emails = svc.list_emails(limit=5)
if not emails:
    print("  No emails returned — check NYLAS_GRANT_ID / NYLAS_API_KEY")
for e in emails:
    print(f"  [{e['date']}] {e['subject']!r}  from={e['from']}")

print("\n── search_emails ('invoice') ──────────────────────────────────────────")
results = svc.search_emails("invoice", limit=3)
if not results:
    print("  No results (or search failed)")
for e in results:
    print(f"  [{e['date']}] {e['subject']!r}")

if emails:
    # first_id = emails[0]
    first_id = emails[0]["id"]
    print(f"\n── get_email (id={first_id[:16]}…) ────────────────────────────────────")
    detail = svc.get_email(first_id)
    if "error" in detail:
        print(f"  ERROR: {detail['error']}")
    else:
        print(f"  Subject   : {detail['subject']}")
        print(f"  Body len  : {len(detail['body'])} chars")
        print(f"  Attachments: {[a['filename'] for a in detail['attachments']]}")

print("\n── done ───────────────────────────────────────────────────────────────\n")
