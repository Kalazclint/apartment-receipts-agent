"""Render an email's HTML body to a PDF.

We use headless Chromium via Playwright because it's the closest thing to
the "right-click → Print → Save as PDF" flow you do manually in the browser.
Other libraries (weasyprint, pdfkit) tend to mangle the inline-style-heavy
HTML that Uber/Lyft receipts use.
"""

from __future__ import annotations

import re
from pathlib import Path

from playwright.sync_api import sync_playwright

# Inject a small style block to ensure receipts print cleanly even if the
# original HTML doesn't include @page rules.
_PRINT_CSS = """
<style>
  @page { size: Letter; margin: 0.5in; }
  body { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
</style>
"""


def _safe_filename(value: str, max_len: int = 80) -> str:
    """Strip characters that misbehave in filenames; collapse whitespace."""
    cleaned = re.sub(r"[^A-Za-z0-9._\- ]+", "", value)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_len] or "receipt"


def build_pdf_filename(sender_label: str, date_iso: str, subject: str, message_id: str) -> str:
    """E.g. 'Uber_2026-04-15_Trip-with-Driver_19af3c.pdf'."""
    short_id = message_id[:6]
    base = f"{sender_label}_{date_iso}_{_safe_filename(subject)}_{short_id}"
    return f"{_safe_filename(base)}.pdf"


def render_html_to_pdf(html: str, output_path: Path) -> None:
    """Render the given HTML string to a single PDF file at output_path."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Inject our print CSS just before </head> if a head exists, otherwise prepend.
    if "</head>" in html.lower():
        # Case-insensitive replace for the first occurrence of </head>.
        idx = html.lower().find("</head>")
        html = html[:idx] + _PRINT_CSS + html[idx:]
    else:
        html = _PRINT_CSS + html

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context()
            page = context.new_page()
            # `set_content` loads the HTML directly without needing a temp file.
            # We wait for "load" so any inline images/CSS finish.
            page.set_content(html, wait_until="load", timeout=30_000)
            page.pdf(
                path=str(output_path),
                format="Letter",
                print_background=True,
                margin={"top": "0.5in", "bottom": "0.5in", "left": "0.5in", "right": "0.5in"},
            )
        finally:
            browser.close()
