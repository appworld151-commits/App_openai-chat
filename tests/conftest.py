import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update({
    "TELEGRAM_BOT_TOKEN": "123456:TESTTOKEN",
    "GEMINI_API_KEY": "test-key",
    "ADMIN_IDS": "6450069400",
    "DATABASE_PATH": os.path.join(tempfile.mkdtemp(), "t.sqlite3"),
    "MINUTE_USER_LIMIT": "100",
    "DAILY_USER_LIMIT": "3",
    "IMAGE_DAILY_LIMIT": "1",
})
