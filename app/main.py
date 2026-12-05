import asyncio
import logging
import os
import time
from datetime import date
from typing import Optional

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from dotenv import load_dotenv
from google import genai
from google.genai import types

from .database import Database

load_dotenv()
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("app-world-ai")

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = (os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite").strip()
ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("ADMIN_IDS", "").split(",")
    if value.strip().isdigit()
}
DAILY_LIMIT = int(os.getenv("DAILY_USER_LIMIT", "30"))
MINUTE_LIMIT = int(os.getenv("MINUTE_USER_LIMIT", "5"))
MAX_HISTORY = int(os.getenv("MAX_HISTORY_MESSAGES", "16"))
MAX_OUTPUT_TOKENS = int(os.getenv("MAX_OUTPUT_TOKENS", "1800"))
DB_PATH = os.getenv("DATABASE_PATH") or (
    "/data/app_world_ai.sqlite3"
    if os.path.isdir("/data")
    else "data/app_world_ai.sqlite3"
)

if not BOT_TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is missing. Add it to .env")
if not GEMINI_API_KEY:
    raise RuntimeError("GEMINI_API_KEY is missing. Add it to .env")
if not ADMIN_IDS:
    raise RuntimeError("ADMIN_IDS is missing. Add your numeric Telegram user ID to .env")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
db = Database(DB_PATH)
ai = genai.Client(api_key=GEMINI_API_KEY)

SYSTEM_INSTRUCTION = """
You are App World AI, a capable, respectful, multilingual AI assistant.
Automatically answer in the language used by the user. Support Kurdish Sorani,
Kurmanji, Arabic, English, Japanese and other languages.
Be accurate, clear and helpful. Explain educational questions step by step.
For coding, provide safe, runnable examples and explain important parts.
If you are uncertain, say so. Never claim to have browsed the web or performed
an external action unless that capability was actually used.
Use readable plain text. Do not output Telegram HTML tags.
"""


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def main_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="💬 New conversation", callback_data="new_chat")
    kb.button(text="📊 My usage", callback_data="my_usage")
    kb.button(text="ℹ️ Help", callback_data="help")
    kb.adjust(1)
    return kb.as_markup()


def admin_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="📊 Statistics", callback_data="admin_stats")
    kb.button(text="👥 Recent users", callback_data="admin_users")
    kb.button(text="📣 Admin commands", callback_data="admin_commands")
    kb.adjust(1)
    return kb.as_markup()


async def send_long(message: Message, text: str):
    # Telegram text messages have a 4096-character limit.
    chunks = [text[i:i + 3900] for i in range(0, len(text), 3900)] or [""]
    for chunk in chunks:
        await message.answer(chunk)


@dp.message(Command("start"))
async def start(message: Message):
    user = message.from_user
    db.upsert_user(user.id, user.username, user.full_name)
    await message.answer(
        "✨ سڵاو! بەخێربێیت بۆ App World AI\n\n"
        "من یاریدەدەری زیرەکی دەستکردتم. دەتوانیت پرسیار بکەیت، "
        "وەرگێڕان بکەیت، وانە فێرببیت، کۆد بنووسیت و زۆر شتی تر.\n\n"
        "🌍 زمانەکان بە شێوەی خۆکار دەناسمەوە.\n"
        "🧠 مێژووی گفتوگۆکەت بۆ هەر بەکارهێنەرێک جیاوازە.\n\n"
        "فەرمانەکان:\n"
        "/new — گفتوگۆی نوێ\n"
        "/usage — بەکارهێنانی ئەمڕۆ\n"
        "/help — یارمەتی",
        reply_markup=main_menu(),
    )


@dp.message(Command("help"))
async def help_command(message: Message):
    await message.answer(
        "🤖 App World AI Help\n\n"
        "تەنها پرسیارەکەت بنووسە و بنێرە.\n\n"
        "/new — پاککردنەوەی مێژووی چات\n"
        "/usage — بینینی بەکارهێنان\n"
        "/help — ئەم ڕێنماییە\n\n"
        "تێبینی: بۆتەکە AI ـە و هەندێک وەڵام پێویستی بە پشتڕاستکردنەوە هەیە."
    )


@dp.message(Command("new"))
async def new_chat(message: Message):
    db.clear_history(message.from_user.id)
    await message.answer("🆕 گفتوگۆی نوێ دەستی پێکرد. پرسیارێکی نوێ بنووسە.")


@dp.message(Command("usage"))
async def usage(message: Message):
    user_id = message.from_user.id
    used = db.daily_usage(user_id, date.today().isoformat())
    await message.answer(
        f"📊 بەکارهێنانی ئەمڕۆت: {used}/{DAILY_LIMIT} داواکاری\n"
        f"سنووری خێرایی: {MINUTE_LIMIT} داواکاری لە خولەکێکدا."
    )


@dp.callback_query(F.data == "new_chat")
async def callback_new_chat(callback: CallbackQuery):
    db.clear_history(callback.from_user.id)
    await callback.message.answer("🆕 گفتوگۆی نوێ دەستی پێکرد.")
    await callback.answer()


@dp.callback_query(F.data == "my_usage")
async def callback_usage(callback: CallbackQuery):
    used = db.daily_usage(callback.from_user.id, date.today().isoformat())
    await callback.message.answer(f"📊 بەکارهێنانی ئەمڕۆت: {used}/{DAILY_LIMIT}")
    await callback.answer()


@dp.callback_query(F.data == "help")
async def callback_help(callback: CallbackQuery):
    await callback.message.answer(
        "پرسیارەکەت بنووسە بۆ دەستپێکردنی گفتوگۆ. /new بۆ چاتی نوێ."
    )
    await callback.answer()


@dp.message(Command("admin"))
async def admin_panel(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ دەستگەیشتنت بەم بەشە نییە.")
        return
    await message.answer(
        "🛠 App World AI — Admin Panel\n\n"
        "بەخێربێیت بەڕێوەبەر. لێرە دەتوانیت ئامار و بەکارهێنەران ببینیت.",
        reply_markup=admin_menu(),
    )


@dp.callback_query(F.data.startswith("admin_"))
async def admin_callbacks(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Access denied", show_alert=True)
        return

    if callback.data == "admin_stats":
        stats = db.stats()
        await callback.message.answer(
            "📊 ئاماری بۆت\n\n"
            f"👥 بەکارهێنەری تۆمارکراو: {stats['users']}\n"
            f"💬 کۆی نامەکانی AI: {stats['messages']}\n"
            f"📅 بەکارهێنەری ئەمڕۆ: {stats['today_users']}\n"
            f"🚫 بەکارهێنەری بلۆککراو: {stats['banned']}"
        )
    elif callback.data == "admin_users":
        users = db.recent_users(15)
        if not users:
            text = "هێشتا بەکارهێنەرێک تۆمار نەکراوە."
        else:
            lines = ["👥 دوا بەکارهێنەران:"]
            for user in users:
                label = user["name"] or "No name"
                username = f"@{user['username']}" if user["username"] else "No username"
                lines.append(f"• {label} | {username} | ID: {user['user_id']}")
            text = "\n".join(lines)
        await callback.message.answer(text)
    elif callback.data == "admin_commands":
        await callback.message.answer(
            "فەرمانەکانی بەڕێوەبەر:\n"
            "/stats — ئاماری گشتی\n"
            "/users — دوا بەکارهێنەران\n"
            "/ban USER_ID — بلۆککردن\n"
            "/unban USER_ID — لابردنی بلۆک\n"
            "/setlimit NUMBER — گۆڕینی سنووری ڕۆژانە بۆ هەر بەکارهێنەرێک\n"
            "/admin — کردنەوەی ئەم پەڕەیە"
        )
    await callback.answer()


def admin_only(message: Message) -> bool:
    return is_admin(message.from_user.id)


@dp.message(Command("stats"))
async def admin_stats_command(message: Message):
    if not admin_only(message):
        return
    s = db.stats()
    await message.answer(
        f"Users: {s['users']}\nAI messages: {s['messages']}\n"
        f"Today's users: {s['today_users']}\nBanned: {s['banned']}"
    )


@dp.message(Command("users"))
async def admin_users_command(message: Message):
    if not admin_only(message):
        return
    users = db.recent_users(20)
    lines = ["Recent users:"]
    for u in users:
        lines.append(f"{u['name'] or 'No name'} | @{u['username'] or '-'} | {u['user_id']}")
    await message.answer("\n".join(lines))


@dp.message(Command("ban"))
async def ban_user(message: Message, command: CommandObject):
    if not admin_only(message):
        return
    if not command.args or not command.args.strip().isdigit():
        await message.answer("بەکارهێنان: /ban USER_ID")
        return
    target = int(command.args.strip())
    db.set_banned(target, True)
    await message.answer(f"🚫 User {target} blocked.")


@dp.message(Command("unban"))
async def unban_user(message: Message, command: CommandObject):
    if not admin_only(message):
        return
    if not command.args or not command.args.strip().isdigit():
        await message.answer("بەکارهێنان: /unban USER_ID")
        return
    target = int(command.args.strip())
    db.set_banned(target, False)
    await message.answer(f"✅ User {target} unblocked.")


@dp.message(Command("setlimit"))
async def set_limit(message: Message, command: CommandObject):
    global DAILY_LIMIT
    if not admin_only(message):
        return
    if not command.args or not command.args.strip().isdigit():
        await message.answer("بەکارهێنان: /setlimit NUMBER")
        return
    value = int(command.args.strip())
    if value < 1 or value > 1000:
        await message.answer("سنوور دەبێت لە 1 تا 1000 بێت.")
        return
    DAILY_LIMIT = value
    await message.answer(f"✅ سنووری ڕۆژانە بوو بە {DAILY_LIMIT}.")


async def generate_answer(user_id: int, question: str) -> str:
    history = db.get_history(user_id, MAX_HISTORY)
    contents = []
    for row in history:
        role = "user" if row["role"] == "user" else "model"
        contents.append(
            types.Content(
                role=role,
                parts=[types.Part.from_text(text=row["content"])],
            )
        )
    contents.append(
        types.Content(
            role="user",
            parts=[types.Part.from_text(text=question)],
        )
    )

    response = await asyncio.to_thread(
        ai.models.generate_content,
        model=GEMINI_MODEL,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=0.7,
            max_output_tokens=MAX_OUTPUT_TOKENS,
        ),
    )
    return (response.text or "").strip()


@dp.message(F.text)
async def chat(message: Message):
    user = message.from_user
    user_id = user.id
    question = message.text.strip()

    if not question or question.startswith("/"):
        return

    db.upsert_user(user_id, user.username, user.full_name)

    if db.is_banned(user_id):
        await message.answer("⛔ ئەم هەژمارە لە بەکارهێنانی بۆتەکە ڕاگیراوە.")
        return

    now = time.monotonic()
    if not db.check_minute_limit(user_id, now, MINUTE_LIMIT):
        await message.answer("⏳ داواکارییەکانت زۆرن. تکایە کەمێک چاوەڕێ بکە.")
        return

    today = date.today().isoformat()
    if db.daily_usage(user_id, today) >= DAILY_LIMIT:
        await message.answer(
            f"📌 سنووری ڕۆژانەی {DAILY_LIMIT} داواکاری تەواو بووە. "
            "سبەی دووبارە هەوڵ بدەرەوە."
        )
        return

    status = await message.answer("🤔 App World AI بیر دەکاتەوە...")

    try:
        answer = await generate_answer(user_id, question)
        if not answer:
            answer = "ببورە، وەڵامێکم بۆ ئەم پرسیارە نەدۆزییەوە."

        db.add_message(user_id, "user", question)
        db.add_message(user_id, "model", answer)
        db.increment_usage(user_id, today)

        await status.delete()
        await send_long(message, answer)

    except Exception as exc:
        code = getattr(exc, "code", None)
        if code == 429:
            reason = "⚠️ AI ئێستا قەرەباڵغە (سنووری داواکاری). کەمێک بوەستە و دووبارە هەوڵ بدەرەوە."
        elif code == 404:
            reason = "⚠️ مۆدێلی AI بەردەست نییە. تکایە بەڕێوەبەر ئاگادار بکەرەوە."
        else:
            reason = (
                "⚠️ کێشەیەک لە پەیوەندی بە AI ڕوویدا. "
                "تکایە دواتر دووبارە هەوڵ بدەرەوە."
            )
        # Log only type and code; never the full exception text (may echo secrets).
        log.error("AI generation failed: %s (code=%s)", type(exc).__name__, code)
        try:
            await status.edit_text(reason)
        except Exception:
            await message.answer("⚠️ کێشەیەک ڕوویدا. تکایە دواتر هەوڵ بدەرەوە.")


@dp.message()
async def unsupported_message(message: Message):
    await message.answer(
        "لە ئێستادا تکایە پرسیارەکەت بە دەق بنێرە. "
        "پشتگیری وێنە و فایل لە وەشانی داهاتوودا زیاد دەکرێت."
    )


async def main():
    log.info("Starting App World AI with model %s", GEMINI_MODEL)
    try:
        for attempt in range(1, 6):
            try:
                await bot.delete_webhook(drop_pending_updates=True)
                break
            except TelegramUnauthorizedError:
                log.error("TELEGRAM_BOT_TOKEN is invalid")
                raise
            except Exception as exc:
                log.error("delete_webhook failed (%s), attempt %d/5", type(exc).__name__, attempt)
                if attempt == 5:
                    raise
                await asyncio.sleep(5 * attempt)
        await dp.start_polling(bot, handle_signals=True)
    finally:
        db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
