"""Shared configuration and singletons (bot, database, Gemini client)."""
import logging
import os

from aiogram import Bot
from dotenv import load_dotenv
from google import genai

from .database import Database
from .providers import OpenAICompat
from .services import AIServices

load_dotenv()
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("app-world-ai")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = (os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite").strip()
GEMINI_IMAGE_MODEL = (os.getenv("IMAGE_MODEL") or os.getenv("GEMINI_IMAGE_MODEL") or "gemini-2.5-flash-image").strip()
GEMINI_TTS_MODEL = (os.getenv("GEMINI_TTS_MODEL") or "gemini-2.5-flash-preview-tts").strip()
GEMINI_TTS_VOICE = (os.getenv("GEMINI_TTS_VOICE") or "Kore").strip()
GEMINI_SEARCH_MODEL = (os.getenv("GEMINI_SEARCH_MODEL") or GEMINI_MODEL).strip()
# Primary owner / super administrator. Authorization is ALWAYS by numeric
# Telegram sender ID, never by username or display name.
OWNER_ID = 6450069400
ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("ADMIN_IDS", str(OWNER_ID)).replace(";", ",").split(",")
    if value.strip().isdigit()
} | {OWNER_ID}
MINUTE_LIMIT = _int("MINUTE_USER_LIMIT", 5)
IMAGE_DAILY_LIMIT = _int("IMAGE_DAILY_LIMIT", 5)
IMAGE_MAX_RETRIES = max(0, _int("IMAGE_MAX_RETRIES", 3))
IMAGE_BASE_DELAY = max(1, _int("IMAGE_RETRY_BASE_SECONDS", 4))
IMAGE_MAX_DELAY = max(1, _int("IMAGE_RETRY_MAX_SECONDS", 60))
IMAGE_CONCURRENCY = max(1, _int("IMAGE_MAX_CONCURRENCY", 1))
IMAGE_QUOTA_COOLDOWN = max(0, _int("IMAGE_QUOTA_COOLDOWN_SECONDS", 900))
MAX_HISTORY = _int("MAX_HISTORY_MESSAGES", 16)
MAX_OUTPUT_TOKENS = _int("MAX_OUTPUT_TOKENS", 1800)
MAX_CONCURRENT_TASKS = max(1, _int("MAX_CONCURRENT_TASKS", 4))
MAX_FILE_BYTES = _int("MAX_FILE_MB", 15) * 1024 * 1024
MAX_DOC_CHARS = _int("MAX_DOC_CHARS", 60000)
DB_PATH = os.getenv("DATABASE_PATH") or (
    "/data/app_world_ai.sqlite3"
    if os.path.isdir("/data")
    else "data/app_world_ai.sqlite3"
)


CATEGORIES = ("text", "image", "voice", "doc")
DEFAULT_DAILY = {
    "text": _int("DAILY_USER_LIMIT", 30),
    "image": IMAGE_DAILY_LIMIT,
    "voice": _int("VOICE_DAILY_LIMIT", 15),
    "doc": _int("DOC_DAILY_LIMIT", 10),
}
DEFAULT_MINUTE = {
    "text": MINUTE_LIMIT,
    "image": _int("IMAGE_MINUTE_LIMIT", 2),
    "voice": _int("VOICE_MINUTE_LIMIT", 3),
    "doc": _int("DOC_MINUTE_LIMIT", 3),
}
BOT_USERNAME = ""  # filled at startup from getMe
BOT_ID = 0


class RuntimeState:
    """Limits for regular users. Env values are defaults; admin changes
    (/setlimit) are stored in SQLite and survive restarts."""

    def __init__(self):
        self.daily = dict(DEFAULT_DAILY)
        self.minute = dict(DEFAULT_MINUTE)

    def load(self, database):
        for cat in CATEGORIES:
            for kind, store in (("daily", self.daily), ("minute", self.minute)):
                val = database.get_setting(f"limit_{kind}_{cat}")
                if val is not None and val.lstrip("-").isdigit():
                    store[cat] = int(val)

    @property
    def daily_limit(self):  # backwards compatible name (text limit)
        return self.daily["text"]


state = RuntimeState()

if not BOT_TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is missing. Add it to .env")
if not GEMINI_API_KEY:
    raise RuntimeError("GEMINI_API_KEY is missing. Add it to .env")

bot = Bot(token=BOT_TOKEN)
db = Database(DB_PATH)
state.load(db)
ai_client = genai.Client(api_key=GEMINI_API_KEY)
services = AIServices(
    client=ai_client,
    text_model=GEMINI_MODEL,
    image_model=GEMINI_IMAGE_MODEL,
    tts_model=GEMINI_TTS_MODEL,
    tts_voice=GEMINI_TTS_VOICE,
    search_model=GEMINI_SEARCH_MODEL,
    max_output_tokens=MAX_OUTPUT_TOKENS,
    alt=OpenAICompat(
        api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        base_url=os.getenv("OPENAI_BASE_URL", "").strip(),
        text_model=os.getenv("OPENAI_TEXT_MODEL", "").strip(),
        image_model=os.getenv("OPENAI_IMAGE_MODEL", "").strip(),
        stt_model=os.getenv("OPENAI_STT_MODEL", "").strip(),
        tts_model=os.getenv("OPENAI_TTS_MODEL", "").strip(),
        tts_voice=(os.getenv("OPENAI_TTS_VOICE") or "alloy").strip(),
        max_output_tokens=MAX_OUTPUT_TOKENS,
    ),
    prefs={
        cap: (os.getenv(f"{cap.upper()}_PROVIDER") or "gemini").strip().lower()
        for cap in ("text", "image", "edit", "audio")
    },
    text_retries=max(0, _int("TEXT_MAX_RETRIES", 2)),
)
