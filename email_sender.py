"""Build a multipart MIME email with PDF attachments and send it via Gmail API."""

from __future__ import annotations

import base64
import mimetypes
from email.message import EmailMessage
from pathlib import Path
from typing import Iterable

from gmail_client import send_message


def _plain_body(
    tenant_name: str,
    unit: str,
    start_label: str,
    end_label: str,
    uber_count: int,
    lyft_count: int,
) -> str:
    """A short, professional body. No OpenAI needed."""
    total = uber_count + lyft_count
    lines = [
        "Hello,",
        "",
        f"Please find attached my Uber and Lyft receipts for the period "
        f"{start_label} through {end_label} for reimbursement.",
        "",
        f"  • Uber receipts: {uber_count}",
        f"  • Lyft receipts: {lyft_count}",
        f"  • Total: {total}",
        "",
        "Let me know if you need anything else.",
        "",
        "Thank you,",
        tenant_name,
        f"Unit {unit}",
    ]
    return "\n".join(lines)


def build_and_send(
    service,
    *,
    to: str,
    cc: list[str] | None,
    sender_email: str | None,
    subject: str,
    tenant_name: str,
    unit: str,
    start_label: str,
    end_label: str,
    uber_count: int,
    lyft_count: int,
    pdf_paths: Iterable[Path],
) -> dict:
    """Compose the email, attach all PDFs, and send via Gmail API."""
    msg = EmailMessage()
    msg["To"] = to
    if cc:
        msg["Cc"] = ", ".join(cc)
    if sender_email:
        msg["From"] = sender_email
    msg["Subject"] = subject

    msg.set_content(
        _plain_body(tenant_name, unit, start_label, end_label, uber_count, lyft_count)
    )

    for pdf_path in pdf_paths:
        ctype, _ = mimetypes.guess_type(str(pdf_path))
        if ctype is None:
            ctype = "application/pdf"
        maintype, subtype = ctype.split("/", 1)
        with open(pdf_path, "rb") as f:
            msg.add_attachment(
                f.read(),
                maintype=maintype,
                subtype=subtype,
                filename=pdf_path.name,
            )

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    return send_message(service, raw)
