"""Menu, settings, AI chat/image/edit/voice/document/web handlers."""
import asyncio
import contextlib
import io
import random
import time
from datetime import date

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from aiogram.utils.chat_action import ChatActionSender
from aiogram.utils.keyboard import InlineKeyboardBuilder

from . import core
from .core import bot, db, log, services, state
from .services import (
    AIError, NoImageReturned, QuotaExhausted, RateLimited, classify_429, safe_error_text, SUPPORTED_DESC, UNTRUSTED_NOTE, URL_RE,
    extract_document, fetch_page,
)

router = Router()
_sem = asyncio.Semaphore(core.MAX_CONCURRENT_TASKS)
_busy: set[int] = set()

MENU_MODES = {
    "mode_chat": ("chat", "💬 دۆخی گفتوگۆی AI چالاک کرا. هەر پرسیارێک بنووسە.\n(Kurdish Sorani · Kurmanji · عربي · English)"),
    "mode_image": ("image", "🎨 وەسفی ئەو وێنەیە بنووسە کە دەتەوێت دروست بکرێت.\nنموونە: «گوندێکی شاخاوی لە کاتی ئاوابوونی خۆر»\nیان: /image وەسف"),
    "mode_edit": ("edit", "🖼 وێنەیەک بنێرە، دواتر بنووسە چۆن بیگۆڕم. دەتوانیت وەسفەکەش وەک caption لەگەڵ وێنەکە بنێریت.\nیان: /edit"),
    "mode_voice": ("voice", "🎙 نامەی دەنگی بنێرە. دەنگەکەت دەکەمە دەق و وەڵام دەدەمەوە (بە دەق و، ئەگەر چالاک بێت، بە دەنگ).\nدەتوانیت لە ڕێکخستنەکان وەڵامی دەنگی بکوژێنیتەوە."),
    "mode_doc": ("doc", f"📄 فایلێک بنێرە ({SUPPORTED_DESC}). دواتر هەر پرسیارێکت هەبێت دەربارەی فایلەکە بیپرسە."),
    "mode_web": ("web", "🌐 لینکی ماڵپەڕێک بنێرە بۆ پوختەکردن، یان دەقێک بنووسە بۆ گەڕان لە ئینتەرنێت لەگەڵ سەرچاوەکان.\nیان: /web لینک · /search پرسیار"),
}


# ------------------------------------------------------------------- UI ----

def main_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="💬 AI Chat", callback_data="mode_chat")
    kb.button(text="🎨 Generate Image", callback_data="mode_image")
    kb.button(text="🖼 Edit Image", callback_data="mode_edit")
    kb.button(text="🎙 Voice Assistant", callback_data="mode_voice")
    kb.button(text="📄 Read Documents", callback_data="mode_doc")
    kb.button(text="🌐 Read Website", callback_data="mode_web")
    kb.button(text="⚙️ Settings", callback_data="settings")
    kb.button(text="ℹ️ Help", callback_data="help")
    kb.adjust(2, 2, 2, 2)
    return kb.as_markup()


def settings_menu(user_id: int):
    st = db.get_state(user_id)
    kb = InlineKeyboardBuilder()
    labels = [("auto", "🌍 Auto"), ("ckb", "سۆرانی"), ("kmr", "Kurmancî"),
              ("ar", "العربية"), ("en", "English")]
    for code, label in labels:
        mark = "✅ " if st["lang"] == code else ""
        kb.button(text=f"{mark}{label}", callback_data=f"set_lang:{code}")
    kb.button(
        text=("🔊 Spoken replies: ON" if st["voice_replies"] else "🔇 Spoken replies: OFF"),
        callback_data="toggle_voice",
    )
    kb.button(text="💬 New conversation", callback_data="new_chat")
    kb.button(text="📊 My usage", callback_data="my_usage")
    kb.button(text="⬅️ Menu", callback_data="menu")
    kb.adjust(3, 2, 1, 2, 1)
    return kb.as_markup()


def doc_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="📝 Summarize", callback_data="doc_summary")
    return kb.as_markup()


HELP_TEXT = (
    "🤖 App World AI — یارمەتی\n\n"
    "💬 پرسیارەکەت بنووسە — مێژووی گفتوگۆ دەپارێزرێت\n"
    "🎨 /image وەسف — دروستکردنی وێنە\n"
    "🖼 /edit — وێنەیەک بنێرە و وەسفی گۆڕانکارییەکان بنووسە\n"
    "🎙 نامەی دەنگی بنێرە — دەیکەم بە دەق و وەڵام دەدەمەوە\n"
    "📄 PDF/DOCX/TXT بنێرە و پرسیاری لێ بکە\n"
    "🌐 /web لینک — پوختەی ماڵپەڕ\n"
    "🔎 /search پرسیار — گەڕان لەگەڵ سەرچاوە\n"
    "⚙️ /settings — زمان و وەڵامی دەنگی\n"
    "/new — گفتوگۆی نوێ · /usage — بەکارهێنان · /menu — مێنیو\n\n"
    "تێبینی: وێنەیەک بە caption (بێ /edit) = پرسیار دەربارەی وێنەکە.\n"
    "AI هەڵە دەکات؛ زانیاری گرنگ پشتڕاست بکەرەوە."
)


async def send_long(message: Message, text: str):
    chunks = [text[i:i + 3900] for i in range(0, len(text), 3900)] or [""]
    for chunk in chunks:
        await message.answer(chunk)


def friendly_error(exc: Exception, feature: str = "") -> str:
    code = getattr(exc, "code", None)
    name = type(exc).__name__
    if isinstance(exc, NoImageReturned):
        return "⚠️ مۆدێلەکە وێنەی نەگەڕاندەوە (لەوانەیە داواکارییەکە ڕێگەپێنەدراو بێت). وەسفێکی جیاواز تاقی بکەرەوە."
    if isinstance(exc, QuotaExhausted):
        return ("⚠️ سنووری بەکارهێنانی دروستکردنی وێنە (کوتا) ئەمڕۆ تەواو بووە. "
                "چات و تێکستی ئاسایی کار دەکات؛ دواتر دووبارە هەوڵ بدەرەوە.\n"
                "Image generation quota is used up for now. Text chat still works; please try again later.")
    if isinstance(exc, RateLimited):
        return ("⚠️ خزمەتگوزاری وێنە ئێستا زۆر قەرەباڵغە. چەند خولەکێک بوەستە و دووبارە هەوڵ بدەرەوە.\n"
                "Image service is busy right now. Please try again in a few minutes.")
    if isinstance(exc, AIError):
        return "⚠️ " + {
            "unsupported file type": f"جۆری فایل پشتگیری ناکرێت. جۆرە پشتگیرکراوەکان: {SUPPORTED_DESC}.",
            "encrypted pdf": "ئەم PDFـە پاسوۆردی لەسەرە و ناکرێتەوە.",
            "bad docx": "فایلی DOCX خراپە.",
            "bad url": "لینکەکە دروست نییە.",
            "blocked address": "ئەم ناونیشانە ڕێگەپێدراو نییە (تەنها ماڵپەڕە گشتییەکان).",
            "blocked port": "ئەم پۆرتە ڕێگەپێدراو نییە.",
            "dns": "ماڵپەڕەکە نەدۆزرایەوە.",
            "not a text page": "ئەم لینکە دەق نییە (وێنە/فایل).",
            "too many redirects": "لینکەکە زۆر ڕیدایرێکت دەکات.",
        }.get(str(exc), "نەتوانرا بەڕێوە بچێت." if not str(exc).startswith("http ")
              else f"ماڵپەڕەکە هەڵەی گەڕاندەوە ({exc}).")
    if isinstance(exc, (asyncio.TimeoutError,)):
        return "⚠️ کاتەکە تەواو بوو. دووبارە هەوڵ بدەرەوە."
    if code == 429:
        return "⚠️ AI ئێستا قەرەباڵغە (سنووری داواکاری). کەمێک بوەستە و دووبارە هەوڵ بدەرەوە."
    if code in (403, 400) and feature in ("image", "edit", "voice"):
        return "⚠️ ئەم تایبەتمەندییە لەگەڵ کلیلی Gemini یان ناوچەکەت بەردەست نییە یان داواکارییەکە ڕەتکرایەوە."
    if code == 404:
        return "⚠️ مۆدێلی AI بەردەست نییە. تکایە بەڕێوەبەر ئاگادار بکەرەوە."
    log.error("%s failed: %s (code=%s)", feature or "request", name, code)
    return "⚠️ کێشەیەک لە پەیوەندی بە AI ڕوویدا. تکایە دواتر دووبارە هەوڵ بدەرەوە."


# --------------------------------------------------------------- gating ----

async def gate(message: Message, feature: str | None = None) -> bool:
    """Ban, per-minute, daily and per-feature limits. True if allowed."""
    user = message.from_user
    db.upsert_user(user.id, user.username, user.full_name)
    if db.is_banned(user.id):
        await message.answer("⛔ ئەم هەژمارە لە بەکارهێنانی بۆتەکە ڕاگیراوە.")
        return False
    if not db.check_minute_limit(user.id, time.monotonic(), core.MINUTE_LIMIT):
        await message.answer("⏳ داواکارییەکانت زۆرن. تکایە کەمێک چاوەڕێ بکە.")
        return False
    today = date.today().isoformat()
    if db.daily_usage(user.id, today) >= state.daily_limit:
        await message.answer(
            f"📌 سنووری ڕۆژانەی {state.daily_limit} داواکاری تەواو بووە. سبەی دووبارە هەوڵ بدەرەوە."
        )
        return False
    if feature == "image" and db.feature_usage(user.id, today, "image") >= core.IMAGE_DAILY_LIMIT:
        await message.answer(
            f"🎨 سنووری ڕۆژانەی وێنە ({core.IMAGE_DAILY_LIMIT}) تەواو بووە. سبەی دووبارە هەوڵ بدەرەوە."
        )
        return False
    if user.id in _busy:
        await message.answer("⏳ داواکارییەکی پێشووت هێشتا کار دەکات. تکایە چاوەڕێ بکە.")
        return False
    return True


def _count(user_id: int, feature: str | None = None):
    today = date.today().isoformat()
    db.increment_usage(user_id, today)
    if feature:
        db.increment_feature(user_id, today, feature)


async def run_task(message: Message, feature: str, action: str, work):
    """Run `work` (async callable) without blocking other users: per-user busy
    flag, global concurrency cap, Telegram chat action, unified error handling."""
    uid = message.from_user.id
    _busy.add(uid)
    try:
        # image work is limited by its own semaphore (image_call), so queued
        # image requests never occupy the slots text chat needs
        is_img = feature in ("image", "edit")
        async with (contextlib.nullcontext() if is_img else _sem):
            async with ChatActionSender(bot=bot, chat_id=message.chat.id, action=action):
                await asyncio.wait_for(work(), timeout=300 if is_img else 180)
    except Exception as exc:
        try:
            await message.answer(friendly_error(exc, feature))
        except Exception:
            pass
    finally:
        _busy.discard(uid)


async def download(file_id: str, size: int | None) -> bytes:
    if size and size > core.MAX_FILE_BYTES:
        raise AIError("file too large")
    buf = io.BytesIO()
    await bot.download(file_id, destination=buf)
    data = buf.getvalue()
    if len(data) > core.MAX_FILE_BYTES:
        raise AIError("file too large")
    return data


# ------------------------------------------------------- core operations ----

async def reply_chat(message: Message, question: str, speak: bool = False,
                     prefix: str = "", doc_context: bool = False):
    uid = message.from_user.id
    st = db.get_state(uid)
    extra = ""
    if doc_context:
        doc = db.get_document(uid)
        if doc:
            extra = (
                f"{UNTRUSTED_NOTE}\nThe user is asking about this document/page "
                f"({doc['name']}). Answer from it; say so if the answer is not in it.\n"
                f"<<<BEGIN DOCUMENT>>>\n{doc['content'][:core.MAX_DOC_CHARS]}\n<<<END>>>"
            )
    history = db.get_history(uid, core.MAX_HISTORY)
    answer = await asyncio.to_thread(services.chat, history, question, st["lang"], extra)
    if not answer:
        answer = "ببورە، وەڵامێکم بۆ ئەم پرسیارە نەدۆزییەوە."
    db.add_message(uid, "user", question)
    db.add_message(uid, "model", answer)
    _count(uid)
    await send_long(message, prefix + answer)
    if speak and st["voice_replies"]:
        await send_speech(message, answer)


async def send_speech(message: Message, text: str):
    """Best effort: a failure in TTS never loses the text answer."""
    try:
        async with ChatActionSender.record_voice(bot=bot, chat_id=message.chat.id):
            data, kind = await asyncio.to_thread(services.synthesize, text)
        if kind == "ogg":
            await message.answer_voice(BufferedInputFile(data, "reply.ogg"))
        else:
            await message.answer_document(
                BufferedInputFile(data, "reply.wav"), caption="🔊 وەڵامی دەنگی"
            )
    except Exception as exc:
        log.warning("TTS failed: %s (code=%s)", type(exc).__name__, getattr(exc, "code", None))
        await message.answer("ℹ️ نەتوانرا وەڵامەکە بکرێت بە دەنگ؛ وەڵامی دەقی لە سەرەوەیە.")


_img_sem = asyncio.Semaphore(core.IMAGE_CONCURRENCY)
_img_blocked_until = 0.0


async def image_call(fn, *args):
    """Run a Gemini image call with: one-at-a-time limiting, limited exponential
    backoff for temporary 429s, and a cooldown after exhausted quota."""
    global _img_blocked_until
    now = time.monotonic()
    if now < _img_blocked_until:
        raise QuotaExhausted("cooldown")
    async with _img_sem:
        if time.monotonic() < _img_blocked_until:
            raise QuotaExhausted("cooldown")
        for attempt in range(core.IMAGE_MAX_RETRIES + 1):
            try:
                return await asyncio.to_thread(fn, *args)
            except Exception as exc:
                if getattr(exc, "code", None) != 429:
                    raise
                kind, hint = classify_429(exc)
                log.warning("image 429 model=%s kind=%s attempt=%d/%d retry_hint=%s | %s",
                            core.GEMINI_IMAGE_MODEL, kind, attempt + 1,
                            core.IMAGE_MAX_RETRIES + 1, hint, safe_error_text(exc))
                if kind == "quota" or (hint and hint > core.IMAGE_MAX_DELAY):
                    _img_blocked_until = time.monotonic() + core.IMAGE_QUOTA_COOLDOWN
                    raise QuotaExhausted(kind) from exc
                if attempt >= core.IMAGE_MAX_RETRIES:
                    raise RateLimited("max retries") from exc
                delay = min(core.IMAGE_MAX_DELAY,
                            max(hint or 0, core.IMAGE_BASE_DELAY * 2 ** attempt))
                delay += random.uniform(0, 1)
                await asyncio.sleep(delay)


async def do_image(message: Message, prompt: str):
    uid = message.from_user.id
    db.set_state(uid, mode="chat")
    data, mime, caption = await image_call(services.generate_image, prompt)
    _count(uid, "image")
    await message.answer_photo(BufferedInputFile(data, "image.png"),
                               caption=(caption[:900] or None))


async def do_edit(message: Message, file_id: str, instruction: str, size: int | None = None):
    uid = message.from_user.id
    src = await download(file_id, size)
    data, mime, caption = await image_call(services.edit_image, src, "image/jpeg", instruction)
    db.set_state(uid, mode="chat", pending_file_id=None)
    _count(uid, "image")
    await message.answer_photo(BufferedInputFile(data, "edited.png"),
                               caption=(caption[:900] or None))


async def do_web(message: Message, url: str):
    uid = message.from_user.id
    title, text = await asyncio.to_thread(fetch_page, url)
    if len(text) < 30:
        raise AIError("not a text page")
    text = text[:core.MAX_DOC_CHARS]
    st = db.get_state(uid)
    summary = await asyncio.to_thread(
        services.summarize_source, url, text,
        "Summarize this web page clearly with the key points, in the user's language. "
        "Start with the page title if known: " + (title or "unknown"), st["lang"],
    )
    db.save_document(uid, title or url, "web", text)
    db.set_state(uid, mode="doc")
    db.add_message(uid, "user", f"[web page] {url}")
    db.add_message(uid, "model", summary)
    _count(uid)
    await send_long(message, f"🌐 {title or url}\n\n{summary}\n\n🔗 {url}\n\n"
                             "دەتوانیت پرسیار لەسەر ئەم پەڕەیە بکەیت.")


async def do_search(message: Message, query: str):
    uid = message.from_user.id
    db.set_state(uid, mode="chat")
    st = db.get_state(uid)
    text, sources = await asyncio.to_thread(services.web_search, query, st["lang"])
    if not text:
        raise AIError("empty")
    if sources:
        text += "\n\n🔗 Sources:\n" + "\n".join(
            f"{i}. {t[:80]} — {u}" for i, (t, u) in enumerate(sources[:6], 1)
        )
    else:
        text += "\n\n(No sources were returned for this answer.)"
    db.add_message(uid, "user", f"[search] {query}")
    db.add_message(uid, "model", text[:3000])
    _count(uid)
    await send_long(message, text)


# ------------------------------------------------------------- commands ----

@router.message(Command("menu"))
async def menu_command(message: Message):
    await message.answer("✨ App World AI — کام تایبەتمەندی دەتەوێت؟", reply_markup=main_menu())


@router.message(Command("settings"))
async def settings_command(message: Message):
    await message.answer("⚙️ Settings", reply_markup=settings_menu(message.from_user.id))


@router.message(Command("image"))
async def image_command(message: Message, command: CommandObject):
    uid = message.from_user.id
    if not command.args:
        db.set_state(uid, mode="image")
        await message.answer(MENU_MODES["mode_image"][1])
        return
    if await gate(message, "image"):
        prompt = command.args.strip()[:1500]
        await run_task(message, "image", "upload_photo", lambda: do_image(message, prompt))


@router.message(Command("edit"))
async def edit_command(message: Message, command: CommandObject):
    uid = message.from_user.id
    if message.photo and command.args:  # photo sent with caption "/edit instruction"
        if await gate(message, "image"):
            photo = message.photo[-1]
            await run_task(message, "edit", "upload_photo",
                           lambda: do_edit(message, photo.file_id, command.args.strip()[:1500], photo.file_size))
        return
    if message.photo:
        db.set_state(uid, mode="edit", pending_file_id=message.photo[-1].file_id)
        await message.answer("✅ وێنەکە وەرگیرا. ئێستا بنووسە چۆن بیگۆڕم.")
        return
    db.set_state(uid, mode="edit", pending_file_id=None)
    await message.answer(MENU_MODES["mode_edit"][1])


@router.message(Command("voice"))
async def voice_command(message: Message):
    db.set_state(message.from_user.id, mode="voice")
    await message.answer(MENU_MODES["mode_voice"][1])


@router.message(Command("doc"))
async def doc_command(message: Message):
    db.set_state(message.from_user.id, mode="doc")
    await message.answer(MENU_MODES["mode_doc"][1])


@router.message(Command("web"))
async def web_command(message: Message, command: CommandObject):
    uid = message.from_user.id
    match = URL_RE.search(command.args or "")
    if not match:
        db.set_state(uid, mode="web")
        await message.answer(MENU_MODES["mode_web"][1])
        return
    if await gate(message):
        await run_task(message, "web", "typing", lambda: do_web(message, match.group(0)))


@router.message(Command("search"))
async def search_command(message: Message, command: CommandObject):
    if not command.args:
        db.set_state(message.from_user.id, mode="web")
        await message.answer(MENU_MODES["mode_web"][1])
        return
    if await gate(message):
        q = command.args.strip()[:500]
        await run_task(message, "search", "typing", lambda: do_search(message, q))


# ------------------------------------------------------------ callbacks ----

@router.callback_query(F.data.in_(set(MENU_MODES)))
async def cb_modes(callback: CallbackQuery):
    mode, text = MENU_MODES[callback.data]
    db.set_state(callback.from_user.id, mode=mode, pending_file_id=None)
    await callback.message.answer(text)
    await callback.answer()


@router.callback_query(F.data == "menu")
async def cb_menu(callback: CallbackQuery):
    await callback.message.answer("✨ App World AI", reply_markup=main_menu())
    await callback.answer()


@router.callback_query(F.data == "settings")
async def cb_settings(callback: CallbackQuery):
    await callback.message.answer("⚙️ Settings", reply_markup=settings_menu(callback.from_user.id))
    await callback.answer()


@router.callback_query(F.data.startswith("set_lang:"))
async def cb_lang(callback: CallbackQuery):
    code = callback.data.split(":", 1)[1]
    if code in ("auto", "ckb", "kmr", "ar", "en"):
        db.set_state(callback.from_user.id, lang=code)
        await callback.message.edit_reply_markup(reply_markup=settings_menu(callback.from_user.id))
    await callback.answer("✅")


@router.callback_query(F.data == "toggle_voice")
async def cb_voice(callback: CallbackQuery):
    uid = callback.from_user.id
    db.set_state(uid, voice_replies=0 if db.get_state(uid)["voice_replies"] else 1)
    await callback.message.edit_reply_markup(reply_markup=settings_menu(uid))
    await callback.answer("✅")


@router.callback_query(F.data == "doc_summary")
async def cb_doc_summary(callback: CallbackQuery):
    await callback.answer()
    msg = callback.message
    uid = callback.from_user.id
    if uid in _busy or not db.get_document(uid):
        return
    if db.is_banned(uid):
        return
    if not db.check_minute_limit(uid, time.monotonic(), core.MINUTE_LIMIT) or \
            db.daily_usage(uid, date.today().isoformat()) >= state.daily_limit:
        await msg.answer("⏳ سنووری بەکارهێنانت پڕ بووە. دواتر هەوڵ بدەرەوە.")
        return

    async def work():
        doc = db.get_document(uid)
        st = db.get_state(uid)
        out = await asyncio.to_thread(
            services.summarize_source, doc["name"], doc["content"][:core.MAX_DOC_CHARS],
            "Summarize this document with the key points.", st["lang"])
        _count(uid)
        await send_long(msg, out or "—")

    # msg.from_user is the bot here, so use a lightweight inline runner
    _busy.add(uid)
    try:
        async with _sem:
            await asyncio.wait_for(work(), timeout=180)
    except Exception as exc:
        await msg.answer(friendly_error(exc, "doc"))
    finally:
        _busy.discard(uid)


# ------------------------------------------------------- media handlers ----

@router.message(F.photo)
async def photo_handler(message: Message):
    uid = message.from_user.id
    photo = message.photo[-1]
    st = db.get_state(uid)
    caption = (message.caption or "").strip()
    if caption.startswith("/"):
        return
    if st["mode"] == "edit" and caption:
        if await gate(message, "image"):
            await run_task(message, "edit", "upload_photo",
                           lambda: do_edit(message, photo.file_id, caption[:1500], photo.file_size))
        return
    if st["mode"] == "edit" or not caption:
        db.upsert_user(uid, message.from_user.username, message.from_user.full_name)
        db.set_state(uid, mode="edit", pending_file_id=photo.file_id)
        await message.answer("✅ وێنەکە وەرگیرا. بنووسە چۆن بیگۆڕم (نموونە: «باکگراوندەکە بکە شین»).")
        return
    # photo + caption outside edit mode: ask a question about the image
    if await gate(message):
        async def work():
            data = await download(photo.file_id, photo.file_size)
            answer = await asyncio.to_thread(
                services.describe_image, data, "image/jpeg", caption, st["lang"])
            _count(uid)
            await send_long(message, answer or "—")
        await run_task(message, "vision", "typing", work)


@router.message(F.voice | F.audio)
async def voice_handler(message: Message):
    media = message.voice or message.audio
    if not await gate(message):
        return
    uid = message.from_user.id
    mime = getattr(media, "mime_type", None) or "audio/ogg"
    if message.audio is None:
        mime = "audio/ogg"
    if mime not in ("audio/ogg", "audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav",
                    "audio/aac", "audio/flac", "audio/mp4", "audio/x-m4a", "audio/aiff"):
        await message.answer("⚠️ ئەم جۆرە دەنگە پشتگیری ناکرێت (ogg, mp3, wav, m4a, flac).")
        return
    if mime == "audio/x-m4a":
        mime = "audio/mp4"
    if mime == "audio/mp3":
        mime = "audio/mpeg"

    async def work():
        data = await download(media.file_id, media.file_size)
        transcript = await asyncio.to_thread(services.transcribe, data, mime)
        if not transcript:
            await message.answer("🎙 هیچ قسەیەکم لە دەنگەکەدا نەبیست. دووبارە تاقی بکەرەوە.")
            return
        await message.answer(f"🎙 {transcript[:3500]}")
        mode = db.get_state(uid)["mode"]
        await reply_chat(message, transcript, speak=True, doc_context=(mode == "doc"))

    await run_task(message, "voice", "typing", work)


@router.message(F.document)
async def document_handler(message: Message):
    doc = message.document
    if not await gate(message):
        return
    uid = message.from_user.id
    name = doc.file_name or "document"

    async def work():
        data = await download(doc.file_id, doc.file_size)
        text = await asyncio.to_thread(extract_document, name, data, doc.mime_type or "", services)
        if len(text.strip()) < 5:
            await message.answer("⚠️ هیچ دەقێکم لە فایلەکەدا نەدۆزییەوە.")
            return
        truncated = len(text) > core.MAX_DOC_CHARS
        db.save_document(uid, name, "file", text[:core.MAX_DOC_CHARS])
        db.set_state(uid, mode="doc")
        _count(uid)
        note = f"\n⚠️ تەنها یەکەم {core.MAX_DOC_CHARS} پیت خوێندرایەوە." if truncated else ""
        await message.answer(
            f"✅ «{name}» خوێندرایەوە ({min(len(text), core.MAX_DOC_CHARS)} پیت).{note}\n"
            "ئێستا هەر پرسیارێک دەربارەی بنووسە، یان دوگمەی پوختە دابگرە.",
            reply_markup=doc_menu(),
        )

    await run_task(message, "doc", "typing", work)


# ---------------------------------------------------------- text routing ----

@router.message(F.text)
async def text_handler(message: Message):
    uid = message.from_user.id
    text = message.text.strip()
    if not text or text.startswith("/"):
        return
    st = db.get_state(uid)
    mode = st["mode"]
    url = URL_RE.search(text)

    if mode == "image":
        if await gate(message, "image"):
            await run_task(message, "image", "upload_photo", lambda: do_image(message, text[:1500]))
    elif mode == "edit":
        if not await gate(message, "image"):
            return
        if not st["pending_file_id"]:
            await message.answer("🖼 سەرەتا وێنەیەک بنێرە.")
            return
        await run_task(message, "edit", "upload_photo",
                       lambda: do_edit(message, st["pending_file_id"], text[:1500]))
    elif url and (mode == "web" or text == url.group(0)):
        if await gate(message):
            await run_task(message, "web", "typing", lambda: do_web(message, url.group(0)))
    elif mode == "web":
        if await gate(message):
            await run_task(message, "search", "typing", lambda: do_search(message, text[:500]))
    elif mode == "doc" and not db.get_document(uid):
        await message.answer("📄 هێشتا فایلێکت نەناردووە. PDF یان فایلێک بنێرە.")
    else:
        if await gate(message):
            await run_task(
                message, "chat", "typing",
                lambda: reply_chat(message, text, speak=(mode == "voice"), doc_context=(mode == "doc")),
            )


@router.message()
async def unsupported_message(message: Message):
    await message.answer(
        "ئەم جۆرە نامەیە پشتگیری ناکرێت. دەق، وێنە، نامەی دەنگی، PDF و فایلی دەق بنێرە. /menu"
    )
