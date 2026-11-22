# 📊 Genesys Ventures LLP: Daily Market Brief

Every weekday at **7:30 AM IST**, this project emails Dad **one ready-to-forward image**. The image summarises the previous trading day in the Indian market and includes one simple money tip. Dad opens the email, taps the image, then **Share → WhatsApp**. That takes about 30 seconds.

It runs free on GitHub's servers, so your computer doesn't need to be on. Running cost: **₹0**. Data comes from Yahoo Finance (via `yfinance`) and free RSS feeds. It uses no paid APIs and no AI services.

![Example brief](docs/design-iterations/v5_final.png)

---

## How it works

```
                 Mon–Fri 02:00 UTC (07:30 IST)
                              │
                 ┌────────────▼────────────┐
                 │  GitHub Actions (free)  │
                 └────────────┬────────────┘
                              │  python -m brief
     ┌────────────────────────┼─────────────────────────┐
     │                        │                         │
 Is today a trading day?   Fetch data                Pick today's tip
 (weekends + holidays.json) • Yahoo Finance: Nifty,  (tips.json, no repeat
     │ no → stop quietly      Sensex, Bank Nifty,     within 60 days;
     │                        6 sectors, 5-day trend  history in state/)
     │                      • RSS headlines (ET, Mint,
     │                        Business Standard…) →
     │                        compliance filter
     │                        │
     │                 Data OK after 3 tries?
     │               ┌────────┴─────────┐
     │              yes                 no
     │               │                  │
     │      Draw 1080×1350 PNG      ⚠️ Alert email to YOU
     │      (Pillow + matplotlib)    (Dad gets nothing broken)
     │               │
     │      Gmail → Dad (CC you):
     │      image inline + attached + WhatsApp caption
     │               │
     │      Save tip history back to the repo
```

---

## One-time setup (about 20 minutes)

### Step 1: Create a Gmail App Password

The brief is sent **from** a Gmail account (yours, or a new one such as `genesys.brief@gmail.com`). Gmail needs an *App Password* for this. An App Password is a 16-letter password that only works for sending mail from a program and can be revoked any time.

1. Sign in to the sending Gmail account and go to **https://myaccount.google.com/security**.
2. Under **"How you sign in to Google"**, click **2-Step Verification** and turn it **on**. Follow the prompts (phone number + code). App Passwords don't exist until this is on.
3. Go to **https://myaccount.google.com/apppasswords**. You can also search "App passwords" in the search bar at the top of your Google Account page.
4. Type a name such as `Market Brief` and click **Create**.
5. Google shows a 16-letter password like `abcd efgh ijkl mnop`. **Copy it now.** Google won't show it again. You'll paste it into GitHub in Step 3.

> If you ever think it leaked, delete it on that same page and create a new one.

### Step 2: Create the GitHub repository and upload the code

1. Sign in at **https://github.com** (a free account is enough).
2. Click **+** (top right) → **New repository**.
   * Name: `genesys-market-brief`
   * Visibility: **Private** (recommended: it's a business tool, and private repos get 2,000 free Actions minutes a month; this uses about 50).
   * Leave "Add a README" **unticked**.
   * Click **Create repository**.
3. Upload the code. Pick **one** of these:

   **Option A: with Git (recommended).** Open Terminal in the `genesys-market-brief` folder and run these, replacing `YOUR-USERNAME`:

   ```bash
   git init
   ```
   ```bash
   git add .
   ```
   ```bash
   git commit -m "Daily Market Brief"
   ```
   ```bash
   git branch -M main
   ```
   ```bash
   git remote add origin https://github.com/YOUR-USERNAME/genesys-market-brief.git
   ```
   ```bash
   git push -u origin main
   ```

   **Option B: in the browser.** On the empty repo page click **"uploading an existing file"** and drag in *everything inside* the project folder **except** `.venv` and `output`. The hidden `.github` folder must be included. On a Mac, press `Cmd + Shift + .` in Finder to show hidden folders.

### Step 3: Add the Secrets (passwords and email addresses)

In your repo: **Settings** → **Secrets and variables** → **Actions** → **New repository secret**. Add these four, one at a time:

| Name | Value |
|---|---|
| `GMAIL_ADDRESS` | the Gmail address that sends the brief |
| `GMAIL_APP_PASSWORD` | the 16-letter App Password from Step 1 (spaces are fine) |
| `DAD_EMAIL` | Dad's email address |
| `MY_EMAIL` | your email (you get CC'd, error alerts, and previews) |

Secrets are encrypted. They never appear in the code or in the run logs.

### Step 4: Fill in the firm details

Open `config.yaml` (on GitHub, click the file → ✏️ pencil icon) and set:

```yaml
firm:
  phone: "+91 98XXX XXXXX"        # ← real phone number
  website: "www.genesysventures.in" # ← real website (or "" to hide it)
  registration_line: ""           # ← e.g. "SEBI Reg. No. INA000000000" (recommended)
```

Click **Commit changes**. Until the placeholder phone number is replaced, preview emails show a reminder.

### Step 5: Do a test run

1. In your repo, click the **Actions** tab. If asked, click **"I understand my workflows, go ahead and enable them"**.
2. Click **Daily Market Brief** in the left list → **Run workflow** (right side).
3. Leave **mode = preview** and click the green **Run workflow** button.
4. After about 2 minutes, a green ✓ appears and **you** get an email titled `[PREVIEW] 📊 Daily Market Brief – …`. Dad gets nothing in preview mode.
5. Happy with it? You're done. From the next weekday it runs by itself and emails Dad at 7:30 AM IST.

> Testing on a weekend? Preview always runs. To try a real send on a weekend, choose **mode = send** and tick **force**.

---

## What Dad receives

* **Subject:** `📊 Daily Market Brief – Tuesday, 24 Nov 2026`
* **Body:** "Good morning! Today's brief is attached and ready to forward." with the image shown inline, plus a short WhatsApp caption he can copy (under 40 words).
* **Attachment:** the same image as a PNG. He opens it, taps **Share**, then **WhatsApp**.

## How the dates work

* No email is sent on **Saturdays, Sundays, or NSE holidays** (from `holidays.json`).
* The image header shows **today's date**. A label underneath shows which day the numbers are from: **"Market close · Fri, 20 Nov 2026"**.
* After a holiday, the image says so. For example, on Wednesday 25 Nov 2026 it shows *Market close: Mon, 23 Nov* and *"Markets were closed on Tue, 24 Nov (Guru Nanak Jayanti)"*.

---

## Changing things

### Branding (name, colours, phone, website)
Edit `config.yaml`. Colours are hex codes under `brand:`. The font (Inter, free under the SIL Open Font License) is stored in `assets/fonts/`, so the image looks identical everywhere.

### Tips
Edit `tips.json`. Add new tips at the end with the next `id` number. Rules for every tip:
* 25 words or fewer
* educational only: **no** buy/sell/hold calls, target prices, return promises or predictions, and **no** named fund houses or schemes

The automatic test suite checks every tip against these rules (`brief/compliance.py`). That check is a safety net, not a substitute for your own reading.

### Holidays (do this every December!)
Edit `holidays.json`. NSE publishes next year's list in mid or late December (search "NSE trading holidays 2027 circular"). Replace that year's `holidays` list and set `"provisional": false`.
* The **2027 list included now is provisional** (estimated festival dates). NSE hadn't published the real one yet.
* While a year is provisional or missing, you get reminder emails (on your previews or as a "housekeeping" note), so it won't be forgotten.

### Send time
Edit `.github/workflows/daily-brief.yml`, line `cron: "0 2 * * 1-5"`. The time is in **UTC**, which is **IST minus 5 hours 30 minutes**:

| IST | cron line |
|---|---|
| 7:00 AM | `"30 1 * * 1-5"` |
| 7:30 AM | `"0 2 * * 1-5"` (current) |
| 8:00 AM | `"30 2 * * 1-5"` |

GitHub sometimes starts scheduled runs 5–15 minutes late. That's normal.

### Pause it
* **Pause:** repo → **Actions** → **Daily Market Brief** → **⋯** (top right) → **Disable workflow**.
* **Resume:** the same menu → **Enable workflow**.

---

## Running it on your own computer (optional)

Needs Python 3.12.

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
```

| Command | What it does |
|---|---|
| `python -m brief --test` | Live data → saves `output/brief_<date>.png`, **no email** |
| `python -m brief --preview` | Live data → emails **only you** (needs a `.env`, see `.env.example`) |
| `python -m brief --test --scenario big_down` | Fake data edge cases: `big_up`, `big_down`, `holiday`, `rss_fail`, `flat`, `stress` |
| `python -m brief --test --date 2026-11-25` | Pretend today is another date |
| `python -m pytest` | Runs all 58 automated tests (about 6 seconds) |

---

## Reliability: what happens when something breaks

| Problem | What happens |
|---|---|
| Yahoo Finance down or slow | 3 attempts, 60 s apart. If all fail, **you** get "⚠️ Market Brief NOT sent" with the reason. Dad gets nothing that day. Re-run from the Actions tab once it's fixed. |
| A value is missing, zero, or absurd (e.g. ±20%) | Treated as bad data. Same alert, no image sent. |
| One sector index missing | That tile is dropped (needs at least 4 of 6), and you get a note. |
| RSS feeds fail or no headline passes the filter | The headlines section is hidden and the layout adjusts. The brief is still sent. |
| Any unexpected crash | Alert email to you. GitHub also emails the repo owner when a run fails. |

Every run's log and image are kept for 14 days. Open the run on the **Actions** tab and look under **Artifacts**.

> **Public repos only:** GitHub pauses scheduled workflows after 60 days without repository activity. The daily tip-history commit counts as activity, but a private repo avoids the question entirely.

---

## Compliance notes (SEBI)

* The image is **factual and educational**: index levels and changes, a neutral rule-based summary, macro headlines, and a general money tip. It has **no** stock tips, buy/sell/hold calls, targets, return promises, predictions, or named schemes.
* Headlines are filtered strictly. Anything about specific stocks or companies, targets, "stocks to buy", IPOs, F&O, outlooks or predictions is dropped. Headlines quoting index numbers are also dropped, so they can never contradict the verified figures on the card. On a quiet day you may see only 1–2 headlines, or none. That's by design.
* The footer carries the disclaimer: *"For educational purposes only. Not investment advice. Mutual fund investments are subject to market risks; read all scheme-related documents carefully."*
* **Recommended:** fill `registration_line` in `config.yaml` with the firm's SEBI/AMFI registration details. Ask your compliance officer whether forwarding to clients needs any further wording under SEBI's advertisement code.

---

## Project layout

```
brief/
  main.py              orchestration + CLI flags (--test / --preview / --scenario / --date / --force)
  trading_calendar.py  weekends + holidays.json
  market.py            Yahoo Finance fetch, retries, strict validation
  news.py              RSS → compliance filter → plain-English ≤11-word headlines
  summary.py           rule-based summary sentence (38 templates) + WhatsApp caption
  tips.py              tip rotation (no repeat within 60 sends)
  compliance.py        automated screen for risky wording
  render.py            the 1080×1350 image (Pillow + matplotlib, drawn at 2× for sharpness)
  mailer.py            Gmail SMTP: inline image + attachment
  scenarios.py         fake data for edge-case testing
tests/                 58 automated tests (incl. end-to-end email against a local fake mail server)
config.yaml            branding & settings (non-secret)
holidays.json          NSE holidays (edit every December)
tips.json              76 money tips
state/tips_state.json  which tips were used when (updated by the workflow)
assets/fonts/          Inter font (SIL OFL)
docs/design-iterations design history: v1 → v5
.github/workflows/daily-brief.yml   the schedule
```
