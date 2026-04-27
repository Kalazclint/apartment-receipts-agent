"""Gmail API client: OAuth, search, and message-body fetching.

We deliberately use the official Gmail API (over IMAP) so that 2FA and
modern Google security settings work out of the box. The first run pops
a browser window for OAuth consent and writes token.json next to this
file; subsequent runs reuse the cached token and refresh it silently.
"""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# We need to read messages AND send messages, so we ask for both scopes.
# `gmail.modify` covers reading and sending without granting full account access.
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]

HERE = Path(__file__).resolve().parent
DEFAULT_CREDENTIALS_PATH = HERE / "credentials.json"
DEFAULT_TOKEN_PATH = HERE / "token.json"


@dataclass
class FetchedMessage:
    """A single email pulled from Gmail, ready to be rendered to PDF."""

    message_id: str
    sender_label: str          # "Uber" or "Lyft"
    from_address: str          # raw From header
    subject: str
    date_header: str           # raw Date header from the message
    html_body: str             # HTML payload (or text wrapped in <pre> as fallback)


def get_service(
    credentials_path: Path = DEFAULT_CREDENTIALS_PATH,
    token_path: Path = DEFAULT_TOKEN_PATH,
):
    """Return an authorized Gmail API service object.

    On first run, opens a browser for OAuth consent. On subsequent runs,
    reuses cached credentials and refreshes automatically when expired.
    """
    creds: Credentials | None = None

    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not credentials_path.exists():
                raise FileNotFoundError(
                    f"OAuth client file not found at {credentials_path}.\n"
                    "Follow the setup steps in README.md to download credentials.json "
                    "from Google Cloud Console."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), SCOPES)
            # Use a fixed port so the OAuth redirect URI is deterministic.
            creds = flow.run_local_server(port=0)
        token_path.write_text(creds.to_json())

    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def build_query(
    sources: Iterable[dict],
    start_yyyymmdd: str,
    end_yyyymmdd_exclusive: str,
) -> str:
    """Build a Gmail search query.

    Gmail's `before:` is exclusive, so we pass end_date + 1 day from the caller.
    Each source may specify a subject_keyword to reject promos from the same sender.
    Example output:
        ((from:noreply@uber.com subject:trip) OR (from:no-reply@lyftmail.com subject:ride)) after:2026/03/21 before:2026/04/21
    """
    clauses = []
    for s in sources:
        keyword = s.get("subject_keyword", "").strip()
        if keyword:
            clauses.append(f"(from:{s['from_address']} subject:{keyword})")
        else:
            clauses.append(f"from:{s['from_address']}")
    return f"({'  OR  '.join(clauses)}) after:{start_yyyymmdd} before:{end_yyyymmdd_exclusive}"


def list_message_ids(service, query: str) -> list[str]:
    """Page through messages.list and return every matching message ID."""
    ids: list[str] = []
    page_token: str | None = None
    user_id = "me"
    while True:
        try:
            response = (
                service.users()
                .messages()
                .list(userId=user_id, q=query, pageToken=page_token, maxResults=100)
                .execute()
            )
        except HttpError as e:
            raise RuntimeError(f"Gmail search failed: {e}") from e

        ids.extend(m["id"] for m in response.get("messages", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            break
    return ids


def _decode_body(data: str) -> str:
    """Gmail returns body data as URL-safe base64. Decode to UTF-8 text."""
    return base64.urlsafe_b64decode(data.encode("ascii")).decode("utf-8", errors="replace")


def _walk_parts(payload: dict) -> Iterable[dict]:
    """Yield every part in a (possibly nested) MIME tree."""
    yield payload
    for part in payload.get("parts", []) or []:
        yield from _walk_parts(part)


def _extract_html_body(payload: dict) -> str:
    """Find the best HTML body in the message. Falls back to text/plain."""
    html_part = None
    text_part = None
    for part in _walk_parts(payload):
        mime = part.get("mimeType", "")
        body_data = part.get("body", {}).get("data")
        if not body_data:
            continue
        if mime == "text/html" and html_part is None:
            html_part = body_data
        elif mime == "text/plain" and text_part is None:
            text_part = body_data

    if html_part:
        return _decode_body(html_part)
    if text_part:
        # Wrap plain text in minimal HTML so the PDF renderer has something usable.
        text = _decode_body(text_part)
        escaped = (
            text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        )
        return f"<html><body><pre style='font-family: sans-serif; white-space: pre-wrap;'>{escaped}</pre></body></html>"
    return "<html><body><p><em>(No body content)</em></p></body></html>"


def _header(headers: list[dict], name: str) -> str:
    name_lower = name.lower()
    for h in headers:
        if h.get("name", "").lower() == name_lower:
            return h.get("value", "")
    return ""


def fetch_message(service, message_id: str, sources: list[dict]) -> FetchedMessage:
    """Fetch a single message and extract the bits we need to render a PDF."""
    msg = (
        service.users()
        .messages()
        .get(userId="me", id=message_id, format="full")
        .execute()
    )
    payload = msg.get("payload", {})
    headers = payload.get("headers", [])

    from_header = _header(headers, "From")
    subject = _header(headers, "Subject")
    date_header = _header(headers, "Date")

    # Determine which source this is by matching the From header against config.
    sender_label = "Receipt"
    for src in sources:
        if src["from_address"].lower() in from_header.lower():
            sender_label = src["name"]
            break

    return FetchedMessage(
        message_id=message_id,
        sender_label=sender_label,
        from_address=from_header,
        subject=subject,
        date_header=date_header,
        html_body=_extract_html_body(payload),
    )


def send_message(service, raw_mime_b64: str) -> dict:
    """Send a pre-built MIME message via Gmail API."""
    return (
        service.users()
        .messages()
        .send(userId="me", body={"raw": raw_mime_b64})
        .execute()
    )
