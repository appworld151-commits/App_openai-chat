import asyncio
import logging
from datetime import date

from aiogram import Dispatcher, F
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

from . import core
from .core import ADMIN_IDS, GEMINI_MODEL, bot, db, log, state
from .features import HELP_TEXT, main_menu, router as features_router

dp = Dispatcher()
dp.include_router(features_router)  # registered last-resort handlers (chat, media)


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def admin_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="📊 Statistics", callback_data="admin_stats")
    kb.button(text="👥 Recent users", callback_data="admin_users")
    kb.button(text="📣 Admin commands", callback_data="admin_commands")
    kb.adjust(1)
    return kb.as_markup()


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
        "/menu — مێنیو\n"
        "/image — دروستکردنی وێنە\n"
        "/edit — دەستکاریکردنی وێنە\n"
        "/new — گفتوگۆی نوێ\n"
        "/usage — بەکارهێنانی ئەمڕۆ\n"
        "/help — یارمەتی",
        reply_markup=main_menu(),
    )


@dp.message(Command("help"))
async def help_command(message: Message):
    await message.answer(HELP_TEXT)


@dp.message(Command("new"))
async def new_chat(message: Message):
    db.clear_history(message.from_user.id)
    db.set_state(message.from_user.id, mode="chat", pending_file_id=None)
    await message.answer("🆕 گفتوگۆی نوێ دەستی پێکرد. پرسیارێکی نوێ بنووسە.")


@dp.message(Command("usage"))
async def usage(message: Message):
    user_id = message.from_user.id
    used = db.daily_usage(user_id, date.today().isoformat())
    await message.answer(
        f"📊 بەکارهێنانی ئەمڕۆت: {used}/{state.daily_limit} داواکاری\n"
        f"🎨 وێنەی ئەمڕۆ: {db.feature_usage(user_id, date.today().isoformat(), 'image')}/{core.IMAGE_DAILY_LIMIT}\n"
        f"سنووری خێرایی: {core.MINUTE_LIMIT} داواکاری لە خولەکێکدا."
    )


@dp.callback_query(F.data == "new_chat")
async def callback_new_chat(callback: CallbackQuery):
    db.clear_history(callback.from_user.id)
    db.set_state(callback.from_user.id, mode="chat", pending_file_id=None)
    await callback.message.answer("🆕 گفتوگۆی نوێ دەستی پێکرد.")
    await callback.answer()


@dp.callback_query(F.data == "my_usage")
async def callback_usage(callback: CallbackQuery):
    used = db.daily_usage(callback.from_user.id, date.today().isoformat())
    await callback.message.answer(f"📊 بەکارهێنانی ئەمڕۆت: {used}/{state.daily_limit}")
    await callback.answer()


@dp.callback_query(F.data == "help")
async def callback_help(callback: CallbackQuery):
    await callback.message.answer(HELP_TEXT)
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
    if not admin_only(message):
        return
    if not command.args or not command.args.strip().isdigit():
        await message.answer("بەکارهێنان: /setlimit NUMBER")
        return
    value = int(command.args.strip())
    if value < 1 or value > 1000:
        await message.answer("سنوور دەبێت لە 1 تا 1000 بێت.")
        return
    state.daily_limit = value
    await message.answer(f"✅ سنووری ڕۆژانە بوو بە {state.daily_limit}.")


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
