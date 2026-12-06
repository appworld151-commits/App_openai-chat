"""Shared configuration and singletons (bot, database, Gemini client)."""
import logging
import os

from aiogram import Bot
from dotenv import load_dotenv
from google import genai

from .database import Database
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
ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("ADMIN_IDS", "").split(",")
    if value.strip().isdigit()
}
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


class RuntimeState:
    """Mutable settings changed by admins at runtime (/setlimit)."""
    daily_limit = _int("DAILY_USER_LIMIT", 30)


state = RuntimeState()

if not BOT_TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is missing. Add it to .env")
if not GEMINI_API_KEY:
    raise RuntimeError("GEMINI_API_KEY is missing. Add it to .env")
if not ADMIN_IDS:
    raise RuntimeError("ADMIN_IDS is missing. Add your numeric Telegram user ID to .env")

bot = Bot(token=BOT_TOKEN)
db = Database(DB_PATH)
ai_client = genai.Client(api_key=GEMINI_API_KEY)
services = AIServices(
    client=ai_client,
    text_model=GEMINI_MODEL,
    image_model=GEMINI_IMAGE_MODEL,
    tts_model=GEMINI_TTS_MODEL,
    tts_voice=GEMINI_TTS_VOICE,
    search_model=GEMINI_SEARCH_MODEL,
    max_output_tokens=MAX_OUTPUT_TOKENS,
)
