# App World AI — Telegram AI Bot

A multilingual Telegram AI assistant powered by Google Gemini, built with Python, aiogram 3 and SQLite.

## Features

- Multilingual text chat (responds in the user's language)
- Separate conversation history for each Telegram user
- Persistent SQLite storage (history survives bot restarts)
- Admin panel: `/admin`
- Admin statistics: `/stats`
- Recent users: `/users`
- Ban/unban users: `/ban USER_ID`, `/unban USER_ID`
- Change daily per-user limit at runtime: `/setlimit NUMBER`
- Per-minute and daily request limits
- Secrets stored in environment variables, not source code

## New in this version

- `/menu` inline menu: AI Chat, Generate Image, Edit Image, Voice Assistant, Read Documents, Read Website, Settings, Help
- `/image <description>` and `/edit` (photo + instructions) via `GEMINI_IMAGE_MODEL`
- Voice messages: transcription via Gemini, spoken replies via Gemini TTS (OGG voice if `ffmpeg` exists on the host, otherwise a WAV file)
- Documents: PDF, DOCX, TXT/MD/CSV/JSON/HTML/code; ask questions about the last uploaded file
- Web: `/web <url>` summary (public sites only, SSRF-guarded), `/search <query>` with Google Search sources
- Settings: reply language (auto / Sorani / Kurmanji / Arabic / English) and spoken replies on/off
- Limits: daily + per-minute (existing) plus `IMAGE_DAILY_LIMIT`; one heavy task per user at a time
- On Railway, mount a volume at `/data` so the SQLite database persists. See `.env.example`.

## Requirements

- Python 3.11+
- A Telegram bot token from [@BotFather](https://t.me/BotFather)
- A Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey)

Free API availability, model access, and quotas depend on Google's current terms, region, and account. Free usage is not unlimited. Check the model list in AI Studio and set `GEMINI_MODEL` to a model currently available to your account.

## Setup on Windows

1. Install Python 3.11 or newer.
2. Extract this project ZIP.
3. Open PowerShell in the project folder.
4. Create and activate a virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

5. Install packages:

```powershell
pip install -r requirements.txt
```

6. Copy `.env.example` to `.env`:

```powershell
Copy-Item .env.example .env
```

7. Edit `.env` and add:
   - `TELEGRAM_BOT_TOKEN`
   - `GEMINI_API_KEY`
   - `ADMIN_IDS` (your numeric Telegram user ID)

8. Start the bot:

```powershell
python -m app.main
```

To find your numeric Telegram user ID, message a trusted user-ID lookup bot, or temporarily add a log statement for `message.from_user.id`. Do not use your bot token as your user ID.

## Setup on Linux/macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your private keys and numeric admin ID
python -m app.main
```

## Telegram commands

### Everyone
- `/start` — welcome and menu
- `/help` — instructions
- `/new` — clear your conversation history
- `/usage` — today's request usage

### Admins only
- `/admin` — admin panel
- `/stats` — bot statistics
- `/users` — recent users
- `/ban USER_ID` — block a user
- `/unban USER_ID` — unblock a user
- `/setlimit NUMBER` — set the daily request limit for each user (runtime only)

## Deploying

Run the bot on a Python hosting service that supports a continuously running worker/process. Configure all `.env` values as the host's secret environment variables and use this start command:

```bash
python -m app.main
```

Do not commit `.env`, tokens, API keys, or the SQLite database to a public GitHub repository. The free tier of a hosting provider may sleep, restart, or have usage limits. Use persistent disk storage if the provider's filesystem is ephemeral.

## Important limitations in this starter release

- This release handles text messages. Image, voice, PDF and document understanding are not included yet.
- Conversation history is stored locally in SQLite. For multi-instance deployment, use a shared database and a production database server.
- The per-minute limiter is in memory and resets when the process restarts.
- `/setlimit` changes the limit until the process restarts.
- There is no public web dashboard yet; admin controls are available inside Telegram.
- Add backups, monitoring, abuse reporting, and stronger global budget controls before opening the bot to a large audience.

## Security checklist

- Keep `.env` private.
- Use a private GitHub repository while testing.
- Restrict admin IDs to trusted numeric Telegram user IDs.
- Set conservative daily limits.
- Monitor Gemini API usage and billing/quota settings.
- Never ask users to send passwords, payment details, or other secrets.


## Deploy on FadeHost

The project can run as a Telegram bot worker (no web server or public port is needed).

1. Push this repository to GitHub.
2. In FadeHost, open **Bots** or **Apps → Host an app** and choose **Telegram bot** (or **Something else / worker** if that option is shown).
3. Connect GitHub and select `app-world-ai`.
4. Set the start command to:

```bash
python -m app.main
```

5. Add these environment variables in the hosting panel:
   - `TELEGRAM_BOT_TOKEN`
   - `GEMINI_API_KEY`
   - `GEMINI_MODEL` (for example `gemini-2.5-flash`, if available to your API account)
   - `ADMIN_IDS` (your numeric Telegram user ID)
   - `DATABASE_PATH=/data/app_world_ai.sqlite3`
   - `DAILY_USER_LIMIT=30`
   - `MINUTE_USER_LIMIT=5`
   - `MAX_HISTORY_MESSAGES=16`
   - `MAX_OUTPUT_TOKENS=1800`

6. Deploy and inspect the live console for startup errors.

Use `/data` for SQLite persistence on FadeHost; files outside `/data` may be replaced during deployment. Confirm the provider's current free-tier limits and persistent-storage behavior in its documentation.

Do not put secrets in GitHub or in screenshots. Add them only in the hosting provider's environment-variable settings.


## v2 upgrade notes

- **Owner**: Telegram ID `6450069400` is always a super admin (plus any `ADMIN_IDS`). Authorization uses the numeric sender ID only. The owner bypasses *internal* limits; Gemini/OpenAI quotas still apply.
- **Limits**: separate daily + per-minute limits for text, image, voice and documents. Admin commands: `/limits`, `/setlimit [minute] [text|image|voice|doc] N`, `/userlimit ID CATEGORY N|reset`, `/userinfo ID`, `/ban`, `/unban`, `/stats`, `/users`. Changes persist in SQLite.
- **Groups**: the bot answers commands, @mentions and replies to it. History is per chat ID. In groups use `/image`, `/edit` (caption on a photo, or reply to a photo), `/search`, `/web`, `/file`, `/askdoc`. With Telegram privacy mode ON, bots only get commands, replies and mentions; to read every message disable it in @BotFather -> `/setprivacy` -> Disable, then remove and re-add the bot.
- **Education / programming / files**: menu buttons plus `/math /physics /biology /chemistry /language /quiz /flashcards /study /steps /gencode /explaincode /debug /error /file`.
- **Providers**: Gemini by default; optional OpenAI-compatible fallback (see `.env.example`). Web search needs Gemini (Google Search grounding).
- **PDF output** uses a bundled DejaVu Sans font (Arabic/Kurdish shaped RTL; no Japanese glyphs). DOCX/PPTX/XLSX carry RTL flags.
- Tests: `pip install -r requirements-dev.txt && pytest`.
