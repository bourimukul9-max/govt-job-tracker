# সরকারি চাকরি ট্র্যাকার (Government Job Tracker & Bengali AI Summarizer)

A completely **silent, cloud-only, twice-daily** Government Job & Recruitment Tracker that scrapes your favorite recruitment sites in GitHub Actions, deduplicates newly posted notices, summarizes them into clean **Bengali (বাংলা)** using the **Gemini API (`google-genai`)**, and publishes a pin-ready **cross-device PWA dashboard** via GitHub Pages.

- **Zero background popups on your PC or phone** — runs 100% inside GitHub Actions.
- **Schedule (IST / `Asia/Kolkata`):**
  - **সকাল (Morning):** ~8:30 AM IST (`0 3 * * *` UTC)
  - **বিকেল (Afternoon):** ~5:30 PM IST (`0 12 * * *` UTC)
  - *(Note: GitHub Actions scheduled jobs can occasionally start a few minutes past the exact minute during peak hours.)*
- **Pre-configured sites:** Anil Sir ITI (`wordpress_list`), FreeJobAlert 10th Pass, ITI, and Diploma (`job_table`), plus an easy `"type": "auto"` template to add 5–10+ more websites anytime without touching Python code.

---

## Project Structure

```text
.
├── config.json                        # Edit here to add sites, change rules, or enable quiet notifications
├── requirements.txt                   # Python dependencies
├── .github/workflows/daily_digest.yml # Twice-daily cloud scheduler + auto-commit to docs/data/
├── scripts/
│   ├── fetch_and_summarize.py         # Smart scraper + deduplicator + Gemini summarizer + quiet notifier
│   └── generate_icons.py              # Regenerates crisp PWA PNG icons (no external deps)
├── docs/                              # GitHub Pages dashboard (PWA)
│   ├── index.html
│   ├── styles.css
│   ├── app.js
│   ├── manifest.json
│   ├── sw.js
│   ├── icons/
│   └── data/
│       ├── summaries.json             # Last 30 days grouped by date -> Morning / Afternoon
│       ├── status.json                # Last update time (IST), active tags, and per-site health
│       └── seen_urls.json             # Deduplication memory (URLs + normalized title/org keys)
└── tests/
    └── test_tracker.py                # Automated tests
```

---

## 1. Upload & Add `GEMINI_API_KEY` in GitHub Secrets

1. Create a new **GitHub repository** (e.g., `govt-job-tracker`) and push all files from this folder to the `main` branch.
   - Tip: A **public** repo gives you free unlimited GitHub Actions minutes and free GitHub Pages on standard accounts.
2. Create a Gemini API key in [Google AI Studio](https://aistudio.google.com/apikey).
3. In your GitHub repo, go to:
   **Settings → Secrets and variables → Actions → New repository secret**
4. Set:
   - **Name:** `GEMINI_API_KEY`
   - **Secret:** *(paste your Gemini API key)*
5. Click **Add secret**.
6. *(Never paste your API key inside `config.json` or commit it to Git!)*

### Give GitHub Actions Permission to Save Data

Still under **Settings → Actions → General → Workflow permissions**:
1. Select **Read and write permissions**.
2. Click **Save**.

*(This lets the workflow commit updated `docs/data/*.json` files automatically.)*

---

## 2. Enable GitHub Pages from `/docs`

1. In your GitHub repo, go to **Settings → Pages**.
2. Under **Build and deployment → Source**, select **Deploy from a branch**.
3. Under **Branch**, choose **`main`** and folder **`/docs`**.
4. Click **Save**.
5. After ~1–2 minutes, GitHub shows your live dashboard URL, e.g.:
   ```text
   https://<your-username>.github.io/<repo-name>/
   ```
6. Run your first manual update right away:
   - Open the **Actions** tab → **Daily Government Job Digest** → **Run workflow** → click **Run workflow**.
   - Once it finishes, refresh your dashboard URL to see today's Bengali job summaries!

*(Optional: you can also paste your live dashboard URL into `"dashboard_url"` in `config.json`, or leave it blank and GitHub Actions will auto-derive it from `GITHUB_REPOSITORY`.)*

---

## 3. How to Add 5–10+ More Websites Anytime (`config.json`)

You **never** need to edit Python code to add new sites. Just open `config.json` on GitHub (click the pencil **Edit** icon) and paste a new object inside the `"sites"` array:

```json
{
  "id": "wb_psc_jobs",
  "name": "WBPSC Latest Recruitment",
  "tag": "West Bengal",
  "url": "https://example-job-site.in/wbpsc-jobs/",
  "type": "auto",
  "use_playwright": false,
  "enabled": true
}
```

### Field Guide

| Field | What to put |
| :--- | :--- |
| `id` | Unique short ID (letters, numbers, `_` or `-`, no spaces) |
| `name` | Friendly name shown in card footer & status panel |
| `tag` | Category chip label shown automatically on the dashboard (e.g., `10th Pass`, `ITI`, `Diploma`, `Railway`, `SSC`, `West Bengal`) |
| `url` | Full `https://` listing page or RSS feed URL |
| `type` | `"auto"` (recommended for new sites — tries RSS/Atom → job table → article cards → smart link extraction), `"wordpress_list"`, or `"job_table"` |
| `use_playwright` | Leave `false` for speed. Switch to `true` **only** if a site loads listings purely with JavaScript (GitHub Actions will then automatically install headless Chromium for you) |
| `enabled` | `true` to track it, `false` to pause it temporarily |

> **Tip:** Make sure `"config.json"` stays valid JSON (keep commas between entries, no trailing comma after the last entry, and no `//` comments). Lines starting with `"_comment"` are safe notes you can keep.

### Customizing AI Model & Extraction Rules

- `"extraction_instructions"`: Add/edit plain English rules telling Gemini what to emphasize in Bengali.
- `"max_items_per_site"`: Default `8` newest listings per run per site.
- `"gemini_model"`: Default `"gemini-helium"` (fast, accurate current model via `google-genai`). You can switch to `"gemini-3.5-flash-lite"` if you prefer lower cost / higher throughput.
- `"retention_days"`: Default `30` days kept in `docs/data/summaries.json`.

---

## 4. Optional Quiet Notifications (Never Urgent / Alarm Priority)

Notifications are **disabled by default** (`"enabled": false`). When turned on, the workflow sends **at most ONE calm, normal-priority summary** per run **only when `new_count > 0`**.

### Option A: `ntfy.sh` (Simplest — No Account Needed)

1. Install the **ntfy** app on Android/iOS (or open `https://ntfy.sh` in your browser).
2. Subscribe to a private, hard-to-guess topic name (e.g., `muku-sarkari-jobs-9f4k2x`).
3. In `config.json`, update `"notification"`:
   ```json
   "notification": {
     "enabled": true,
     "provider": "ntfy",
     "ntfy_topic": "",
     "ntfy_server": "https://ntfy.sh",
     "telegram_enabled": false,
     "telegram_silent": false
   }
   ```
4. Store your private topic name safely in **GitHub Secrets** as `NTFY_TOPIC` *(or paste it into `ntfy_topic` if your repo is private)*.
5. Priority is hardcoded to **default / normal (`priority: 3`)** — never high, urgent, or alarm.

### Option B: Telegram Bot

1. Message `@BotFather` on Telegram → `/newbot` → copy the **Bot Token**.
2. Send one message to your new bot, then find your numeric **Chat ID** (e.g., via `@userinfobot` or `getUpdates`).
3. Add two **GitHub Repository Secrets**:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
4. In `config.json`:
   ```json
   "notification": {
     "enabled": true,
     "provider": "telegram",
     "ntfy_topic": "",
     "ntfy_server": "https://ntfy.sh",
     "telegram_enabled": true,
     "telegram_silent": false
   }
   ```
   *(Set `"telegram_silent": true` if you want completely soundless Telegram messages.)*

---

## 5. Pin the Dashboard Like a Native App (Cross-Device PWA)

Open your GitHub Pages URL (`https://<username>.github.io/<repo-name>/`) on each device once:

- **Windows (Chrome / Edge) → Pin to Taskbar:**
  - Click the **ইনস্টল (Install)** button in the top bar (or the install icon in the address bar) → **Install**.
  - When the app window opens, right-click its icon on the Taskbar → **Pin to taskbar**.
- **macOS (Chrome / Edge / Safari):**
  - Chrome/Edge: click **ইনস্টল** (or address bar install icon) → **Install**, then right-click Dock icon → **Options → Keep in Dock**.
  - Safari (macOS Sonoma+): **File → Add to Dock…**
- **Android (Chrome):**
  - Tap **ইনস্টল** (or `⋮` menu → **Install app / Add to Home screen**).
  - Long-press the home-screen icon anytime to jump straight to **সকাল (Morning)** or **বিকেল (Afternoon)**!
- **iPhone / iPad (Safari):**
  - Tap the **Share** button → **Add to Home Screen** → **Add**.

*(Your **দেখা হয়েছে / Save** checkboxes and **Light/Dark theme** preference stay stored locally in each device's browser `localStorage`.)*

---

## 6. Local Development & Testing

Run the offline test suite (works with Python stdlib alone):

```bash
python -m unittest discover -s tests -v
```

To test live scraping locally without spending Gemini API quota or changing tracked files:

```bash
pip install -r requirements.txt
python scripts/fetch_and_summarize.py --dry-run --skip-ai
```

To regenerate the PNG app icons:

```bash
python scripts/generate_icons.py
```

---

## Troubleshooting

- **Site shows `ত্রুটি` (error) in the top status pill:** Click the status pill to see the exact error message for that site. Other sites continue running normally. If a site loads listings only with JavaScript, set `"use_playwright": true` for that site in `config.json`.
- **Dashboard says `GEMINI_API_KEY` is missing:** Add `GEMINI_API_KEY` in **Settings → Secrets and variables → Actions**. Unsummarized jobs are intentionally *not* marked as seen, so the next run automatically summarizes them once the key is added.
- **Need to re-fetch everything from scratch?** Reset `docs/data/seen_urls.json` to `{"schema_version": 1, "urls": {}, "title_org_keys": {}}` and trigger **Run workflow**.
- **Always verify details on the official site:** AI summaries save reading time, but always double-check dates, fees, and eligibility via the **বিস্তারিত দেখুন ↗** link before applying.
