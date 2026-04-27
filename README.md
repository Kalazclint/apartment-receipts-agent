# Apartment Receipts Agent

An automated agent that, every month, finds all your Uber and Lyft receipt
emails for the prior reimbursement window, renders each one as a PDF
(the same way "right-click → Print → Save as PDF" does in your browser),
attaches them to a single email, and sends it to your apartment office.

- **Date window**: 21st of previous month → 20th of current month (configurable)
- **Strict sender filter**: only `noreply@uber.com` and `no-reply@lyftmail.com`, and subject must contain `trip` (Uber) or `ride` (Lyft) to reject promotions
- **Gmail API** (OAuth) for both reading and sending — works with 2FA
- **Playwright headless Chromium** for accurate PDF rendering
- **Single command**: `python main.py`

---

## 1. One-time setup

### 1a. Install Python dependencies

```bash
cd apartment_receipts_agent
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium          # downloads the headless browser binary
```

### 1b. Get Gmail API credentials

You need an OAuth client file from Google Cloud. This is free and takes ~5 min.

1. Go to https://console.cloud.google.com/ and create a new project
   (e.g. "Apartment Receipts").
2. In the left menu, search for **"Gmail API"** and click **Enable**.
3. Go to **APIs & Services → OAuth consent screen**:
   - Choose **External**, click Create.
   - App name: anything (e.g. "Apartment Receipts").
   - User support email: your Gmail.
   - Developer contact: your Gmail.
   - Skip the Scopes screen.
   - On **Test users**, click **Add users** and add your own Gmail address. Save.
4. Go to **APIs & Services → Credentials → + Create Credentials → OAuth client ID**:
   - Application type: **Desktop app**.
   - Name: anything.
   - Click **Create**, then **Download JSON**.
5. Save the downloaded file as `credentials.json` next to `main.py`.

### 1c. Configure the agent

```bash
cp config.example.yaml config.yaml
```

Open `config.yaml` and set `recipient.to` to your apartment office's email.
Everything else has sensible defaults.

### 1d. First-run authorization

```bash
python main.py --dry-run
```

The first run pops a browser tab asking you to grant the app permission
to read and send Gmail. You'll see a "Google hasn't verified this app"
warning (normal for personal apps in test mode) — click **Advanced →
Go to {your app name} (unsafe)** to proceed. After consent, the script
writes `token.json` next to `main.py` and reuses it forever (auto-refresh).

`--dry-run` renders the PDFs but does not send the email — perfect for
verifying everything works before going live.

---

## 2. Running it

```bash
# Standard monthly run (default window: 21st of last month → today as 20th)
python main.py

# Re-run for a specific window
python main.py --from 2026-03-21 --to 2026-04-20

# Render PDFs but skip sending (for testing)
python main.py --dry-run
```

Each run drops PDFs into `./receipts/<YYYY-MM>/` so you have a local archive.

---

## 3. Scheduling (runs every 20th)

Pick the section that matches your OS.

### macOS (launchd) — recommended

`scheduling/com.clinton.apartment-receipts.plist` is included as a starting
point. To install:

```bash
# 1. Edit the plist: replace /ABSOLUTE/PATH/TO with your actual project path
#    e.g. /Users/yourname/apartment_receipts_agent
nano scheduling/com.clinton.apartment-receipts.plist

# 2. Copy into LaunchAgents and load it
mkdir -p ~/Library/LaunchAgents
cp scheduling/com.clinton.apartment-receipts.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.clinton.apartment-receipts.plist
```

It runs at 9:00 AM on the 20th of every month. Logs go to
`~/Library/Logs/apartment-receipts.{out,err}.log`.

To disable later: `launchctl unload ~/Library/LaunchAgents/com.clinton.apartment-receipts.plist`

### Linux (cron)

```bash
crontab -e
```

Add the line in `scheduling/crontab.example` (edit paths first):

```
0 9 20 * * /ABSOLUTE/PATH/TO/.venv/bin/python /ABSOLUTE/PATH/TO/main.py >> /ABSOLUTE/PATH/TO/run.log 2>&1
```

### Windows (Task Scheduler)

1. Open Task Scheduler → Create Basic Task.
2. Trigger: **Monthly**, on day **20**, at 9:00 AM.
3. Action: **Start a program**.
   - Program: `C:\Path\To\apartment_receipts_agent\.venv\Scripts\python.exe`
   - Arguments: `C:\Path\To\apartment_receipts_agent\main.py`
   - Start in: `C:\Path\To\apartment_receipts_agent`

---

## 4. File layout

```
apartment_receipts_agent/
├── main.py                 # entry point + CLI
├── gmail_client.py         # Gmail API: auth, search, fetch
├── pdf_generator.py        # HTML → PDF via headless Chromium
├── email_sender.py         # MIME assembly + send
├── config.example.yaml     # copy → config.yaml, edit recipient
├── requirements.txt
├── scheduling/
│   ├── com.clinton.apartment-receipts.plist   # macOS launchd
│   └── crontab.example                        # Linux cron
├── credentials.json        # YOU add this from Google Cloud (gitignored)
├── token.json              # auto-created on first run (gitignored)
└── receipts/               # auto-created; one folder per month
```

Don't commit `credentials.json`, `token.json`, or `config.yaml` — they
contain secrets / personal info. A `.gitignore` is included.

---

## 5. Adding OpenAI later (optional)

If you want OpenAI to write the email body (e.g. a friendlier tone, or a
summary of total spend), edit `email_sender.py` → `_plain_body()`. You
already have all the structured data: counts, date range, name, unit.
A drop-in replacement looks like:

```python
from openai import OpenAI
client = OpenAI()  # reads OPENAI_API_KEY from env
resp = client.chat.completions.create(
    model="gpt-4o-mini",
    messages=[
        {"role": "system", "content": "You write short, polite emails to apartment management."},
        {"role": "user", "content": f"Write a 4-line email forwarding {uber_count} Uber and {lyft_count} Lyft receipts for {start_label}–{end_label}. Sign as {tenant_name}, Unit {unit}."},
    ],
)
return resp.choices[0].message.content
```

Then `pip install openai` and `export OPENAI_API_KEY=sk-...`.

---

## 6. Troubleshooting

- **"OAuth client file not found"** — you didn't save `credentials.json`
  next to `main.py`. See step 1b.
- **"Access blocked: This app's request is invalid"** — make sure you added
  your Gmail under *Test users* in the OAuth consent screen.
- **No messages found** — verify the senders in `config.yaml` match what
  Uber/Lyft actually use for your account (they sometimes localize).
  You can also paste the printed query into Gmail's search bar to debug.
- **Playwright errors about missing browser** — run `playwright install chromium`.
- **PDFs look broken** — some receipts contain remote images. Make sure your
  machine has internet access during the run; Chromium fetches them just like
  a real browser.
