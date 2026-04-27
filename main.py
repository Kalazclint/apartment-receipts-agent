"""Apartment Receipts Agent — entry point.

Run me on the 20th of each month to:
  1. Find every Uber/Lyft receipt email since the 21st of the previous month.
  2. Render each one to a PDF (mimicking browser "Print to PDF").
  3. Email all PDFs to the apartment office, signed with name + unit.

Manual re-run examples:
  python main.py                                  # default window: prev 21 → today (20th)
  python main.py --from 2026-03-21 --to 2026-04-20
  python main.py --dry-run                        # render PDFs, but do NOT send the email
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import yaml
from dateutil.relativedelta import relativedelta

from email_sender import build_and_send
from gmail_client import (
    build_query,
    fetch_message,
    get_service,
    list_message_ids,
)
from pdf_generator import build_pdf_filename, render_html_to_pdf

HERE = Path(__file__).resolve().parent


# --------------------------------------------------------------------------- #
# Config + date window
# --------------------------------------------------------------------------- #

def load_config(path: Path) -> dict:
    if not path.exists():
        sys.exit(
            f"Config file not found: {path}\n"
            "Copy config.example.yaml to config.yaml and fill in the recipient address."
        )
    with open(path) as f:
        return yaml.safe_load(f)


def default_date_window(today: date, start_day: int, end_day: int) -> tuple[date, date]:
    """Compute the standard window: start_day of previous month → end_day of this month."""
    end = today.replace(day=end_day)
    prev_month = today - relativedelta(months=1)
    start = prev_month.replace(day=start_day)
    return start, end


def parse_iso(s: str) -> date:
    try:
        return date.fromisoformat(s)
    except ValueError:
        sys.exit(f"Invalid date '{s}'. Expected YYYY-MM-DD.")


# --------------------------------------------------------------------------- #
# Pretty labels
# --------------------------------------------------------------------------- #

def pretty(d: date) -> str:
    """E.g. 'Mar 21, 2026'."""
    return d.strftime("%b %d, %Y")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main() -> int:
    parser = argparse.ArgumentParser(description="Download Uber/Lyft receipts and email them.")
    parser.add_argument("--config", default=str(HERE / "config.yaml"), help="Path to config.yaml")
    parser.add_argument("--from", dest="start", help="Start date YYYY-MM-DD (override).")
    parser.add_argument("--to", dest="end", help="End date YYYY-MM-DD (inclusive, override).")
    parser.add_argument("--dry-run", action="store_true", help="Render PDFs but do not send the email.")
    parser.add_argument(
        "--keep-existing-pdfs",
        action="store_true",
        help="Don't wipe the per-month PDF folder before rendering.",
    )
    args = parser.parse_args()

    cfg = load_config(Path(args.config))

    # ---- Resolve date window ------------------------------------------------
    today = date.today()
    if args.start and args.end:
        start = parse_iso(args.start)
        end = parse_iso(args.end)
    else:
        start, end = default_date_window(
            today,
            cfg["date_window"]["start_day"],
            cfg["date_window"]["end_day"],
        )
    if end < start:
        sys.exit(f"End date {end} must be on or after start date {start}.")

    print(f"📅 Date window: {pretty(start)} → {pretty(end)}")

    # ---- Authenticate -------------------------------------------------------
    print("🔐 Authenticating with Gmail…")
    service = get_service()

    # ---- Search -------------------------------------------------------------
    # Gmail's `before:` is exclusive, so add one day.
    query = build_query(
        cfg["sources"],
        start.strftime("%Y/%m/%d"),
        (end + timedelta(days=1)).strftime("%Y/%m/%d"),
    )
    print(f"🔎 Gmail query: {query}")
    message_ids = list_message_ids(service, query)
    print(f"📨 Found {len(message_ids)} matching message(s).")

    if not message_ids:
        print("Nothing to send. Exiting.")
        return 0

    # ---- Prepare PDF output folder -----------------------------------------
    pdf_root = (HERE / cfg["output"]["pdf_dir"]).resolve()
    month_dir = pdf_root / end.strftime("%Y-%m")
    if month_dir.exists() and not args.keep_existing_pdfs:
        shutil.rmtree(month_dir)
    month_dir.mkdir(parents=True, exist_ok=True)
    print(f"📂 PDFs → {month_dir}")

    # ---- Fetch + render -----------------------------------------------------
    pdf_paths: list[Path] = []
    counts: Counter = Counter()

    # Build a quick lookup: source name → required subject keyword (lowercased).
    subject_keywords = {
        s["name"]: s.get("subject_keyword", "").strip().lower()
        for s in cfg["sources"]
    }

    for i, mid in enumerate(message_ids, start=1):
        msg = fetch_message(service, mid, cfg["sources"])

        # Second-layer guard: reject anything where the subject doesn't contain
        # the required keyword (catches promos that slip past the Gmail query).
        required_keyword = subject_keywords.get(msg.sender_label, "")
        if required_keyword and required_keyword not in msg.subject.lower():
            print(f"  [{i}/{len(message_ids)}] SKIPPED — subject missing '{required_keyword}': {msg.subject!r}")
            continue

        # Use the email's Date header to label the file when possible; fall back to today.
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(msg.date_header)
            date_iso = dt.strftime("%Y-%m-%d")
        except Exception:
            date_iso = end.strftime("%Y-%m-%d")

        filename = build_pdf_filename(msg.sender_label, date_iso, msg.subject, msg.message_id)
        out_path = month_dir / filename
        print(f"  [{i}/{len(message_ids)}] {msg.sender_label}  {date_iso}  → {filename}")
        render_html_to_pdf(msg.html_body, out_path)
        pdf_paths.append(out_path)
        counts[msg.sender_label] += 1

    print(f"✅ Rendered {len(pdf_paths)} PDF(s).  Uber: {counts.get('Uber', 0)}  Lyft: {counts.get('Lyft', 0)}")

    # ---- Send ---------------------------------------------------------------
    recipient_to = cfg["recipient"]["to"]
    if recipient_to.startswith("TODO"):
        sys.exit(
            "❌ Recipient email is still set to a TODO placeholder in config.yaml.\n"
            "   Edit config.yaml → recipient.to before running for real."
        )

    subject = cfg["email"]["subject"].format(
        start=pretty(start),
        end=pretty(end),
        unit=cfg["tenant"]["unit"],
    )

    if args.dry_run:
        print(f"💌 [DRY RUN] Would send to {recipient_to}")
        print(f"   Subject: {subject}")
        print(f"   Attachments: {len(pdf_paths)}")
        return 0

    print(f"💌 Sending to {recipient_to}…")
    result = build_and_send(
        service,
        to=recipient_to,
        cc=cfg["recipient"].get("cc") or [],
        sender_email=cfg["sender"].get("email"),
        subject=subject,
        tenant_name=cfg["tenant"]["name"],
        unit=cfg["tenant"]["unit"],
        start_label=pretty(start),
        end_label=pretty(end),
        uber_count=counts.get("Uber", 0),
        lyft_count=counts.get("Lyft", 0),
        pdf_paths=pdf_paths,
    )
    print(f"✅ Sent. Gmail message ID: {result.get('id')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
