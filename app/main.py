import asyncio
import logging
from collections import OrderedDict
from datetime import date

from aiogram import BaseMiddleware, Dispatcher, F
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

from . import core
from .core import GEMINI_MODEL, bot, db, log, state
from .features import (CAT_LABEL, HELP_TEXT, daily_limit_for, main_menu, say,
                       router as features_router, usage_text)

dp = Dispatcher()
dp.include_router(features_router)  # registered last-resort handlers (chat, media)


def is_admin(user_id: int) -> bool:
    return user_id in core.ADMIN_IDS


@dp.message(Command("start"))
async def start(message: Message):
    user = message.from_user
    db.upsert_user(user.id, user.username, user.full_name)
    if message.chat.type != "private":
        await message.reply(
            "✨ App World AI ئامادەیە. @" + core.BOT_USERNAME + " + پرسیار بنووسە، یان وەڵامی نامەکانم بدەرەوە، "
            "یان فەرمانەکان بەکاربێنە: /image /edit /search /web /menu /help"
        )
        return
    await message.answer(
        "✨ سڵاو! بەخێربێیت بۆ App World AI\n\n"
        "من یاریدەدەری زیرەکی دەستکردتم. دەتوانیت پرسیار بکەیت، "
        "وەرگێڕان بکەیت، وانە فێرببیت، کۆد بنووسیت، وێنە دروست بکەیت و فایل دروست بکەیت.\n\n"
        "🌍 زمانەکان بە شێوەی خۆکار دەناسمەوە.\n"
        "🧠 مێژووی گفتوگۆکەت بۆ هەر چاتێک جیاوازە.\n\n"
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
    await say(message, HELP_TEXT)


async def can_reset_chat(message: Message, user_id: int) -> bool:
    """/new in a group resets the shared history: bot owner/admins and group
    administrators only (verified with Telegram, not claimed by the sender)."""
    if message.chat.type == "private" or is_admin(user_id):
        return True
    try:
        member = await bot.get_chat_member(message.chat.id, user_id)
        return member.status in ("creator", "administrator")
    except Exception:
        return False


@dp.message(Command("new"))
async def new_chat(message: Message):
    uid = message.from_user.id
    if not await can_reset_chat(message, uid):
        await message.reply("⛔ تەنها بەڕێوەبەری گرووپ دەتوانێت گفتوگۆی گرووپ نوێ بکاتەوە.")
        return
    db.clear_history(message.chat.id)
    if message.chat.type == "private":
        db.set_state(uid, mode="chat", pending_file_id=None)
    await say(message, "🆕 گفتوگۆی نوێ دەستی پێکرد. پرسیارێکی نوێ بنووسە.")


@dp.message(Command("usage"))
async def usage(message: Message):
    await say(message, usage_text(message.from_user.id))


@dp.callback_query(F.data == "new_chat")
async def callback_new_chat(callback: CallbackQuery):
    msg = callback.message
    if msg.chat.type != "private" and not await can_reset_chat(msg, callback.from_user.id):
        await callback.answer("⛔", show_alert=True)
        return
    db.clear_history(msg.chat.id)
    if msg.chat.type == "private":
        db.set_state(callback.from_user.id, mode="chat", pending_file_id=None)
    await msg.answer("🆕 گفتوگۆی نوێ دەستی پێکرد.")
    await callback.answer()


@dp.callback_query(F.data == "help")
async def callback_help(callback: CallbackQuery):
    await callback.message.answer(HELP_TEXT)
    await callback.answer()


# ------------------------------------------------------------- admin ------
# Every handler re-checks the numeric Telegram sender ID on the server side.
# Non-admins get no reply at all, so the controls stay hidden.

ADMIN_HELP = (
    "فەرمانەکانی بەڕێوەبەر:\n"
    "/stats — ئاماری گشتی (تەنها چاتی تایبەت)\n"
    "/users — دوا بەکارهێنەران (تەنها چاتی تایبەت)\n"
    "/userinfo USER_ID — زانیاری و بەکارهێنانی بەکارهێنەر\n"
    "/ban USER_ID · /unban USER_ID\n"
    "/limits — سنووری ئێستا\n"
    "/setlimit [text|image|voice|doc] N — سنووری ڕۆژانە (بێ جۆر = text)\n"
    "/setlimit minute [text|image|voice|doc] N — سنووری خولەکی\n"
    "/userlimit USER_ID CATEGORY N|reset — سنووری تایبەت بۆ یەک بەکارهێنەر\n"
    "/admin — ئەم پەڕەیە"
)


def admin_ok(message: Message) -> bool:
    return message.from_user is not None and is_admin(message.from_user.id)


async def admin_private_ok(message: Message) -> bool:
    if not admin_ok(message):
        return False
    if message.chat.type != "private":
        await message.reply("🔒 ئەم فەرمانە تەنها لە چاتی تایبەتدا کار دەکات.")
        return False
    return True


def stats_text() -> str:
    s = db.stats()
    today = db.feature_totals(date.today().isoformat())
    total = db.feature_totals()
    rows = ["📊 ئاماری بۆت", "",
            f"👥 بەکارهێنەری تۆمارکراو: {s['users']}",
            f"💬 کۆی نامەکانی AI: {s['messages']}",
            f"📅 بەکارهێنەری ئەمڕۆ: {s['today_users']}",
            f"🚫 بلۆککراو: {s['banned']}", "", "ئەمڕۆ / کۆی گشتی:"]
    for cat in core.CATEGORIES:
        rows.append(f"{CAT_LABEL[cat]}: {today.get(cat, 0)} / {total.get(cat, 0)}")
    return "\n".join(rows)


def admin_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="📊 Statistics", callback_data="admin_stats")
    kb.button(text="👥 Recent users", callback_data="admin_users")
    kb.button(text="📣 Admin commands", callback_data="admin_commands")
    kb.adjust(1)
    return kb.as_markup()


@dp.message(Command("admin"))
async def admin_panel(message: Message):
    if not await admin_private_ok(message):
        return
    await message.answer("🛠 App World AI — Admin Panel", reply_markup=admin_menu())


@dp.callback_query(F.data.startswith("admin_"))
async def admin_callbacks(callback: CallbackQuery):
    if not is_admin(callback.from_user.id) or callback.message.chat.type != "private":
        await callback.answer("Access denied", show_alert=True)
        return
    if callback.data == "admin_stats":
        await callback.message.answer(stats_text())
    elif callback.data == "admin_users":
        await callback.message.answer(users_text(15))
    elif callback.data == "admin_commands":
        await callback.message.answer(ADMIN_HELP)
    await callback.answer()


def users_text(n: int) -> str:
    users = db.recent_users(n)
    if not users:
        return "هێشتا بەکارهێنەرێک تۆمار نەکراوە."
    lines = ["👥 دوا بەکارهێنەران:"]
    for u in users:
        lines.append(f"• {u['name'] or 'No name'} | @{u['username'] or '-'} | ID: {u['user_id']}")
    return "\n".join(lines)


@dp.message(Command("stats"))
async def admin_stats_command(message: Message):
    if await admin_private_ok(message):
        await message.answer(stats_text())


@dp.message(Command("users"))
async def admin_users_command(message: Message):
    if await admin_private_ok(message):
        await message.answer(users_text(20))


def _target(command: CommandObject) -> int | None:
    parts = (command.args or "").split()
    return int(parts[0]) if parts and parts[0].isdigit() else None


@dp.message(Command("ban"))
async def ban_user(message: Message, command: CommandObject):
    if not admin_ok(message):
        return
    target = _target(command)
    if target is None:
        await message.reply("بەکارهێنان: /ban USER_ID")
    elif is_admin(target):
        await message.reply("⛔ ناتوانرێت بەڕێوەبەر بلۆک بکرێت.")
    else:
        db.set_banned(target, True)
        await message.reply(f"🚫 User {target} blocked.")


@dp.message(Command("unban"))
async def unban_user(message: Message, command: CommandObject):
    if not admin_ok(message):
        return
    target = _target(command)
    if target is None:
        await message.reply("بەکارهێنان: /unban USER_ID")
    else:
        db.set_banned(target, False)
        await message.reply(f"✅ User {target} unblocked.")


@dp.message(Command("userinfo"))
async def userinfo(message: Message, command: CommandObject):
    if not await admin_private_ok(message):
        return
    target = _target(command)
    if target is None:
        await message.answer("بەکارهێنان: /userinfo USER_ID")
        return
    u = db.get_user(target)
    if not u:
        await message.answer("بەکارهێنەر نەدۆزرایەوە.")
        return
    used = db.user_features_today(target, date.today().isoformat())
    over = db.user_limits(target)
    lines = [f"👤 {u['name'] or '-'} | @{u['username'] or '-'} | ID {u['user_id']}",
             f"first seen: {u['first_seen']} | banned: {bool(u['banned'])} | admin: {is_admin(target)}"]
    for cat in core.CATEGORIES:
        lines.append(f"{CAT_LABEL[cat]}: {used.get(cat, 0)}/{daily_limit_for(target, cat)}"
                     + (" (custom)" if cat in over else ""))
    await message.answer("\n".join(lines))


@dp.message(Command("limits"))
async def limits_command(message: Message):
    if not await admin_private_ok(message):
        return
    lines = ["⚙️ سنووری بەکارهێنەرانی ئاسایی (بەڕێوەبەر بێ سنوورە):"]
    for cat in core.CATEGORIES:
        lines.append(f"{CAT_LABEL[cat]}: {state.daily[cat]}/day · {state.minute[cat]}/min")
    await message.answer("\n".join(lines))


@dp.message(Command("setlimit"))
async def set_limit(message: Message, command: CommandObject):
    if not admin_ok(message):
        return
    parts = (command.args or "").lower().split()
    kind = "daily"
    if parts and parts[0] == "minute":
        kind, parts = "minute", parts[1:]
    cat = "text"
    if len(parts) == 2 and parts[0] in core.CATEGORIES:
        cat, parts = parts[0], parts[1:]
    if len(parts) != 1 or not parts[0].isdigit():
        await message.reply("بەکارهێنان: /setlimit [minute] [text|image|voice|doc] NUMBER")
        return
    value = int(parts[0])
    if not 1 <= value <= 100000:
        await message.reply("سنوور دەبێت لە 1 تا 100000 بێت.")
        return
    (state.daily if kind == "daily" else state.minute)[cat] = value
    db.set_setting(f"limit_{kind}_{cat}", value)
    await message.reply(f"✅ {CAT_LABEL[cat]} {kind} limit = {value}")


@dp.message(Command("userlimit"))
async def user_limit(message: Message, command: CommandObject):
    if not admin_ok(message):
        return
    parts = (command.args or "").lower().split()
    if len(parts) != 3 or not parts[0].isdigit() or parts[1] not in core.CATEGORIES \
            or not (parts[2].isdigit() or parts[2] == "reset"):
        await message.reply("بەکارهێنان: /userlimit USER_ID text|image|voice|doc NUMBER|reset")
        return
    uid = int(parts[0])
    db.set_user_limit(uid, parts[1], None if parts[2] == "reset" else int(parts[2]))
    await message.reply(f"✅ {uid} {parts[1]} daily = {parts[2]}")


# -------------------------------------------------------- middleware -------

class DedupMiddleware(BaseMiddleware):
    """Drops bots' messages and any message seen twice (same chat+message id)."""

    def __init__(self, size: int = 4096):
        self.seen: OrderedDict = OrderedDict()
        self.size = size

    async def __call__(self, handler, event: Message, data):
        if event.from_user is None or event.from_user.is_bot:
            return None
        key = (event.chat.id, event.message_id)
        if key in self.seen:
            return None
        self.seen[key] = True
        if len(self.seen) > self.size:
            self.seen.popitem(last=False)
        return await handler(event, data)


dp.message.outer_middleware(DedupMiddleware())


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
        me = await bot.get_me()
        core.BOT_USERNAME, core.BOT_ID = me.username or "", me.id
        log.info("Bot @%s started; owner IDs configured: %d", core.BOT_USERNAME, len(core.ADMIN_IDS))
        await dp.start_polling(bot, handle_signals=True)
    finally:
        db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
