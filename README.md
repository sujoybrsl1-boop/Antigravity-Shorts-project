# US History & Mysteries — YouTube Shorts Automation

End-to-end automated pipeline that researches United States history & mystery topics, writes fact-checked 30–60 second American English scripts, synthesizes male American neural narration, produces 6 vertical `9:16` (`1080×1920`) cinematic scenes, generates synchronized word-highlighted subtitles and original cinematic underscore, masters the final Short with FFmpeg (`-14 LUFS`), generates YouTube SEO metadata, schedules daily `9:00 PM America/New_York` (DST-aware) uploads via YouTube Data API v3 OAuth 2.0, prevents duplicates via SQLite, and provides a local Web Review Dashboard.

> **Safety Gate Enabled by Default:** Automatic public publishing is **disabled** until you manually review and approve your first test video in the dashboard or CLI.

---

## Architecture & Pipeline

```text
[1. TopicResearcher]  Wikipedia REST/API + Library of Congress + Curated US History Catalog
         │            (skips any topic slug already stored in SQLite)
         ▼
[2. ScriptWriter]     OpenAI / Gemini / Deterministic Fact-Grounded Generator
         │            (6 beats, 35–58s spoken length, hook scorer, SHA-256 script dedup)
         ▼
[3. Voiceover]        Edge-TTS male American voice (en-US-ChristopherNeural) + WordBoundary
         │            (optional OpenAI TTS adapter; 48 kHz stereo PCM)
         ▼
[4. 6 Scene Plates]   OpenAI gpt-image-1 / Gemini Imagen / Wikimedia+LOC 9:16 compositor / FFmpeg
         │            (guaranteed 1080×1920 vertical documentary framing)
         ▼
[5. Music & Subtitles] Procedural 48 kHz minor-key underscore + SRT & word-highlighted ASS
         ▼
[6. FFmpeg Renderer]  Ken Burns motion + xfade + vignette + libass burn-in + sidechain ducking
         │            + EBU R128 loudnorm (-14 LUFS) -> H.264 High 1080×1920 30fps MP4
         ▼
[7. SEO & Scheduler]  SEO Title/Description/Hashtags + America/New_York 9:00 PM DST slot
         ▼
[8. Review & Gate]    Web Dashboard (http://127.0.0.1:8787) + First-Video Approval Lock
         │
         ▼ (only after explicit approval & AUTO_PUBLISH_ENABLED=true)
[9. YouTube Uploader] OAuth 2.0 Resumable Upload (videos().insert + status.publishAt)
```

---

## Project Structure

```text
Antigravity-Shorts-project/
├── .env.example                    # Environment configuration template (never commit .env)
├── .github/workflows/
│   ├── ci.yml                      # Automated pytest suite on push/PR
│   └── daily_shorts.yml            # DST-safe daily 9 PM ET GitHub Actions workflow
├── config/
│   ├── client_secrets.example.json # Google OAuth Desktop client JSON template
│   └── settings.py                 # Typed environment loader
├── deploy/
│   ├── crontab.example             # Cron examples (CRON_TZ + UTC --enforce-window)
│   ├── us-history-shorts.service   # Systemd oneshot service
│   └── us-history-shorts.timer     # Systemd America/New_York 21:00 DST-aware timer
├── scripts/
│   ├── setup_oauth.py              # Interactive YouTube OAuth 2.0 setup
│   └── run_daily.sh                # Daily cron/systemd wrapper script
├── src/shorts_automation/
│   ├── db.py                       # SQLite deduplication, audit logs, safety gate state
│   ├── scheduler.py                # America/New_York 9:00 PM DST slot calculator
│   ├── researcher.py               # Automatic US History & Mysteries topic research
│   ├── scriptwriter.py             # 6-beat 30–60s American English script & hook scorer
│   ├── voiceover.py                # Male US AI narration + WordBoundary timing
│   ├── scenes.py                   # 6 vertical 9:16 (1080×1920) scene generator
│   ├── music.py                    # Original copyright-free underscore generator
│   ├── subtitles.py                # Synchronized SRT + gold-highlighted ASS captions
│   ├── renderer.py                 # FFmpeg Ken Burns, transitions, subtitles, audio mix
│   ├── seo.py                      # Title linter, SEO description, tags, hashtags
│   ├── youtube_uploader.py         # OAuth 2.0 YouTube Data API v3 resumable uploader
│   ├── dashboard.py                # Local HTTP Review Dashboard + 206 Range video player
│   └── pipeline.py                 # End-to-end orchestrator & CLI
├── tests/                          # Pytest test suite
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
├── requirements.txt                # Pure-Python cross-platform deps (Termux + Linux + CI)
└── requirements-google-sdk.txt     # Optional official google-api-python-client extras
```

---

## Prerequisites

- **Python 3.11+** (`python3`, `venv`)
- **FFmpeg** with `libx264`, `aac`, `libass`, and `ffprobe`
- **Fonts**: DejaVu Sans (`fonts-dejavu-core` on Debian/Ubuntu, preinstalled in Termux)

---

## Local Setup

1. **Create virtual environment & install dependencies:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
   *(On standard Linux/macOS servers where `cryptography` wheels are supported, you can optionally install `-r requirements-google-sdk.txt` as well, though `requirements.txt` already includes pure-Python OAuth 2.0 and YouTube Resumable Upload support.)*

2. **Configure environment variables:**
   ```bash
   cp .env.example .env
   ```
   Edit `.env` to add optional `OPENAI_API_KEY` or `GEMINI_API_KEY` (leave blank to use the free zero-key Wikipedia/Library of Congress + Wikimedia + Edge-TTS + FFmpeg pipeline).

3. **Generate your first test Short (no upload):**
   ```bash
   PYTHONPATH=src:. python -m shorts_automation.pipeline run
   ```

4. **Launch the Review Dashboard:**
   ```bash
   PYTHONPATH=src:. python -m shorts_automation.pipeline dashboard
   ```
   Open `http://127.0.0.1:8787` to watch the rendered `1080×1920` video, inspect the 6 scene frames, check the SEO metadata, and review upload logs.

---

## YouTube Data API v3 OAuth 2.0 Setup (Required Before Upload)

Never hardcode secrets or commit JSON keys into Git. (`secrets/` and `.env` are gitignored.)

1. Open [Google Cloud Console](https://console.cloud.google.com/), create a project, and enable **YouTube Data API v3**.
2. Go to **APIs & Services → OAuth consent screen**:
   - Choose **External** (or Internal for Workspace).
   - Add scope `https://www.googleapis.com/auth/youtube.upload` and `https://www.googleapis.com/auth/youtube.readonly`.
   - Under **Test users**, add your YouTube channel's Google account email while the app is in Testing mode.
3. Go to **APIs & Services → Credentials → Create Credentials → OAuth client ID**:
   - Application type: **Desktop app**.
   - Download the JSON file and save it as `secrets/client_secrets.json` (see `config/client_secrets.example.json` for schema).
4. Run the interactive OAuth consent flow:
   ```bash
   PYTHONPATH=src:. python scripts/setup_oauth.py
   # On Android / Termux if localhost callback is interrupted by backgrounding:
   PYTHONPATH=src:. python scripts/setup_oauth.py --manual
   ```
   Open the printed consent URL in your browser, approve access, and the refresh token will be saved securely (`chmod 600`) to `secrets/token.json`. You can then sync credentials to GitHub Actions secrets safely (without printing values) using `PYTHONPATH=src:. python scripts/setup_oauth.py --sync-github`.

---

## First-Video Safety Gate & Publishing Workflow

Automatic public publishing stays **disabled** by default (`AUTO_PUBLISH_ENABLED=false`, `REQUIRE_FIRST_VIDEO_APPROVAL=true`).

1. **Produce & review locally:** Run `pipeline run` and inspect the video in the dashboard (`http://127.0.0.1:8787`).
2. **Optional private test upload:** Before unlocking public publishing, you can test your OAuth pipeline safely with:
   ```bash
   PYTHONPATH=src:. python -m shorts_automation.pipeline upload <video_id> --mode private_test
   ```
   This forces `privacyStatus="private"` and omits `publishAt` so it never goes public.
3. **Approve the first test video:** Click **Approve Video** in the dashboard (or run `pipeline approve <video_id>`). This flips `first_video_approved=true` in SQLite.
4. **Enable scheduled 9:00 PM ET publishing:** Set `AUTO_PUBLISH_ENABLED=true` in `.env` (or click **Enable Auto-Publish** in the dashboard). Subsequent daily runs schedule videos for `21:00 America/New_York` (automatically switching between `01:00 UTC` during EDT and `02:00 UTC` during EST).

---

## CLI Reference

```bash
# Produce one Short locally (never auto-publishes while gate is locked)
PYTHONPATH=src:. python -m shorts_automation.pipeline run
PYTHONPATH=src:. python -m shorts_automation.pipeline run --topic "D.B. Cooper"

# Run daily scheduled cycle (respects safety gate & optional --enforce-window)
PYTHONPATH=src:. python -m shorts_automation.pipeline run --daily --enforce-window

# Check safety gate, OAuth readiness, next 9:00 PM America/New_York slot, and video status
PYTHONPATH=src:. python -m shorts_automation.pipeline status

# Approve first test video & unlock safety gate
PYTHONPATH=src:. python -m shorts_automation.pipeline approve <video_id>

# Toggle auto-publish override
PYTHONPATH=src:. python -m shorts_automation.pipeline autopublish on   # or off

# Upload manually (private_test | scheduled | public) with optional --dry-run
PYTHONPATH=src:. python -m shorts_automation.pipeline upload <video_id> --mode private_test --dry-run

# Verify uploaded video status, privacy, and publishAt on YouTube
PYTHONPATH=src:. python -m shorts_automation.pipeline verify <video_id>

# Launch Review Dashboard
PYTHONPATH=src:. python -m shorts_automation.pipeline dashboard
```

---

## Deployment Options

### 1. Systemd Timer (Recommended for Linux VPS)
Uses systemd's native `America/New_York` calendar timer so DST is handled automatically:
```bash
sudo cp deploy/us-history-shorts.service /etc/systemd/system/
sudo cp deploy/us-history-shorts.timer /etc/systemd/system/
# Edit paths in the .service file to match your install directory, then:
sudo systemctl daemon-reload
sudo systemctl enable --now us-history-shorts.timer
systemctl list-timers us-history-shorts.timer
```

### 2. Cron (Termux / Linux)
See `deploy/crontab.example`:
- If your cron supports `CRON_TZ=America/New_York`: `0 21 * * * /path/to/scripts/run_daily.sh`
- On UTC-only cron: schedule at `0 1,2 * * *` and pass `--enforce-window` so the script executes only when `America/New_York` is 9:00 PM.

### 3. Docker Compose (Dashboard + Persistent Volumes)
```bash
docker compose up -d --build
```
Dashboard is served at `http://localhost:8787` with `./data`, `./output`, `./logs`, and `./secrets` mounted persistently.

### 4. GitHub Actions (Cloud Scheduled Workflow)
`.github/workflows/daily_shorts.yml` runs once daily at `23:20 UTC` (`7:20 PM EDT` in summer / `6:20 PM EST` in winter), giving YouTube 1.5–2.5 hours to process HD before scheduling `publishAt` for `9:00 PM America/New_York` (`01:00Z` EDT / `02:00Z` EST). Manual `workflow_dispatch` supports `review_only` (artifact only) and `private_test` (private upload test).
Configure these in **GitHub Repository → Settings → Secrets and variables → Actions**:
- **Secrets**: `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN`, and optionally `OPENAI_API_KEY` / `GEMINI_API_KEY`.
- **Variables**: keep `AUTO_PUBLISH_ENABLED=false` and `FIRST_VIDEO_APPROVED=false` until you inspect a downloaded artifact Short, then set both to `true` when ready for automated 9:00 PM ET scheduling.

---

## Running Tests

```bash
PYTHONPATH=src:. pytest -v
```
