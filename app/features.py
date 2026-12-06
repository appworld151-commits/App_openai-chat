"""Menu, settings, and all AI handlers (private chats and groups)."""
import asyncio
import contextlib
import html
import io
import random
import re
import shutil
import time
from datetime import date

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from aiogram.utils.chat_action import ChatActionSender
from aiogram.utils.keyboard import InlineKeyboardBuilder

from . import core
from .core import bot, db, log, services, state
from .education import CODE, EDU, persona
from .files import BUILDERS, FORMATS, SCHEMA_HINT, build_file, parse_plan
from .services import (
    AIError, NoImageReturned, QuotaExhausted, RateLimited, classify_429, safe_error_text,
    SUPPORTED_DESC, UNTRUSTED_NOTE, URL_RE, extract_document, fetch_page,
)

router = Router()
_sem = asyncio.Semaphore(core.MAX_CONCURRENT_TASKS)
_busy: set[int] = set()

LANGS = [("auto", "🌍 Auto"), ("ckb", "سۆرانی"), ("kmr", "Kurmancî"),
         ("ar", "العربية"), ("en", "English"), ("ja", "日本語")]
GROUP_TYPES = ("group", "supergroup")


# ------------------------------------------------------- access helpers ----

def is_owner(user_id: int) -> bool:
    """Owner / administrator check. Always by numeric Telegram sender ID."""
    return user_id in core.ADMIN_IDS


def is_group(message: Message) -> bool:
    return message.chat.type in GROUP_TYPES


def ckey(message: Message) -> int:
    """Conversation key: the Telegram chat ID. In private chats it equals the
    user ID, so history saved before groups were supported is preserved."""
    return message.chat.id


def sender(message: Message, kind: str = ""):
    """Bound send method: replies to the user's message in groups."""
    return getattr(message, ("reply" if is_group(message) else "answer") + kind)


async def say(message: Message, text: str, **kw):
    return await sender(message)(text, **kw)


def addressed(message: Message) -> tuple[bool, str]:
    """Should the bot react to this (non-command) message? Always in private
    chats; in groups only when @mentioned or when replying to the bot.
    Returns (addressed, text_without_mention)."""
    text = message.text or message.caption or ""
    if not is_group(message):
        return True, text
    hit = False
    uname = core.BOT_USERNAME
    if uname:
        pattern = re.compile(r"@" + re.escape(uname) + r"\b", re.I)
        if pattern.search(text):
            hit = True
            text = pattern.sub("", text).strip()
    reply = message.reply_to_message
    if reply and reply.from_user and core.BOT_ID and reply.from_user.id == core.BOT_ID:
        hit = True
    return hit, text


# ------------------------------------------------------------------- UI ----

def main_menu():
    kb = InlineKeyboardBuilder()
    items = [
        ("💬 AI Chat", "mode_chat"), ("🎨 Generate Image", "mode_image"),
        ("🖼 Edit Image", "mode_edit"), ("🎙 Voice Assistant", "mode_voice"),
        ("📄 Read Documents", "mode_doc"), ("🌐 Read Website", "mode_web"),
        ("🔎 Web Search", "mode_search"), ("🎓 Education Assistant", "mode_edu"),
        ("💻 Programming Assistant", "mode_code"), ("📁 File Creation", "mode_file"),
        ("⚙️ Settings", "settings"), ("ℹ️ Help", "help"),
    ]
    for text, data in items:
        kb.button(text=text, callback_data=data)
    kb.adjust(2)
    return kb.as_markup()


def sub_menu(prefix: str, table: dict):
    kb = InlineKeyboardBuilder()
    for key, row in table.items():
        kb.button(text=row[0], callback_data=f"{prefix}:{key}")
    kb.button(text="⬅️ Menu", callback_data="menu")
    kb.adjust(2)
    return kb.as_markup()


def file_menu():
    kb = InlineKeyboardBuilder()
    for fmt in FORMATS:
        kb.button(text=fmt.upper(), callback_data=f"file:{fmt}")
    kb.button(text="⬅️ Menu", callback_data="menu")
    kb.adjust(3, 2, 1)
    return kb.as_markup()


def settings_menu(user_id: int):
    st = db.get_state(user_id)
    kb = InlineKeyboardBuilder()
    for code, label in LANGS:
        mark = "✅ " if st["lang"] == code else ""
        kb.button(text=f"{mark}{label}", callback_data=f"set_lang:{code}")
    kb.button(
        text=("🔊 Spoken replies: ON" if st["voice_replies"] else "🔇 Spoken replies: OFF"),
        callback_data="toggle_voice",
    )
    kb.button(text="💬 New conversation", callback_data="new_chat")
    kb.button(text="🧩 Available features", callback_data="features")
    kb.button(text="📊 My usage", callback_data="my_usage")
    kb.button(text="ℹ️ Help", callback_data="help")
    kb.button(text="⬅️ Menu", callback_data="menu")
    kb.adjust(3, 3, 1, 2, 2, 1)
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
    "📄 PDF/DOCX/PPTX/XLSX/TXT بنێرە و پرسیاری لێ بکە (/askdoc)\n"
    "🌐 /web لینک — پوختەی ماڵپەڕ · 🔎 /search پرسیار — گەڕان لەگەڵ سەرچاوە\n"
    "🎓 /math /physics /biology /chemistry /language /quiz /flashcards /study /steps\n"
    "💻 /gencode /explaincode /debug /error\n"
    "📁 /file pdf|docx|pptx|xlsx|txt وەسف — دروستکردنی فایل\n"
    "⚙️ /settings — زمان و وەڵامی دەنگی · /new · /usage · /menu\n\n"
    "👥 لە گرووپ: @ناوی_بۆت بنووسە، یان وەڵامی نامەی بۆت بدەرەوە، یان فەرمانەکان بەکاربێنە "
    "(/image، /edit لەگەڵ وێنە یان وەڵامدانەوەی وێنە، /search ...).\n"
    "If the bot does not see normal group messages, privacy mode is on: commands, replies "
    "to the bot and @mentions still work; to read every message disable it in "
    "@BotFather → /setprivacy → Disable (then remove and re-add the bot).\n\n"
    "AI هەڵە دەکات؛ زانیاری گرنگ پشتڕاست بکەرەوە."
)

GROUP_HINTS = {
    "mode_chat": "💬 @{u} + پرسیار، یان وەڵامی نامەی بۆت بدەرەوە.",
    "mode_image": "🎨 /image وەسف",
    "mode_edit": "🖼 وێنەیەک بنێرە بە caption: /edit وەسف — یان /edit وەسف وەک وەڵام بۆ وێنەیەک.",
    "mode_voice": "🎙 نامەی دەنگی بنێرە وەک وەڵام بۆ نامەیەکی بۆت.",
    "mode_doc": "📄 فایل بنێرە بە caption: @{u} ، دواتر /askdoc پرسیار",
    "mode_web": "🌐 /web لینک",
    "mode_search": "🔎 /search پرسیار",
    "mode_edu": "🎓 /math /physics /biology /chemistry /language /quiz /flashcards /study /steps + بابەت",
    "mode_code": "💻 /gencode /explaincode /debug /error + کۆد",
    "mode_file": "📁 /file pdf|docx|pptx|xlsx|txt وەسف",
}

MENU_MODES = {
    "mode_chat": ("chat", "💬 دۆخی گفتوگۆی AI چالاک کرا. هەر پرسیارێک بنووسە.\n(Kurdish Sorani · Kurmanji · عربي · English · 日本語)"),
    "mode_image": ("image", "🎨 وەسفی ئەو وێنەیە بنووسە کە دەتەوێت دروست بکرێت.\nنموونە: «گوندێکی شاخاوی لە کاتی ئاوابوونی خۆر»\nیان: /image وەسف"),
    "mode_edit": ("edit", "🖼 وێنەیەک بنێرە، دواتر بنووسە چۆن بیگۆڕم (باکگراوند، ستایل، ڕەنگ، باشترکردن...). دەتوانیت وەسفەکەش وەک caption لەگەڵ وێنەکە بنێریت.\nیان: /edit"),
    "mode_voice": ("voice", "🎙 نامەی دەنگی بنێرە. دەنگەکەت دەکەمە دەق و وەڵام دەدەمەوە (بە دەق و، ئەگەر چالاک بێت، بە دەنگ).\nدەتوانیت لە ڕێکخستنەکان وەڵامی دەنگی بکوژێنیتەوە."),
    "mode_doc": ("doc", f"📄 فایلێک بنێرە ({SUPPORTED_DESC}). دواتر هەر پرسیارێکت هەبێت دەربارەی فایلەکە بیپرسە."),
    "mode_web": ("web", "🌐 لینکی ماڵپەڕێک بنێرە بۆ پوختەکردن.\nیان: /web لینک"),
    "mode_search": ("search", "🔎 پرسیارێک بنووسە بۆ گەڕان لە ئینتەرنێت لەگەڵ سەرچاوەکان.\nیان: /search پرسیار"),
}


def chunk_text(text: str, limit: int = 3500) -> list[str]:
    """Split on line boundaries; a ``` code block cut by a split is closed and
    re-opened so every chunk renders correctly."""
    chunks, cur, fence = [], "", None
    for line in text.split("\n"):
        while len(line) > limit:  # very long single line
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) + 1 > limit and cur:
            chunks.append(cur + ("\n```" if fence is not None else ""))
            cur = f"```{fence}\n" if fence is not None else ""
        cur += ("\n" if cur else "") + line
        if line.strip().startswith("```"):
            fence = None if fence is not None else line.strip()[3:]
    if cur:
        chunks.append(cur)
    return chunks or [""]


def to_html(text: str) -> str:
    """Telegram-HTML from model text: code fences become <pre><code>, all
    other text is escaped (so model output can never inject markup)."""
    def inline(part):
        return re.sub(r"`([^`\n]+)`", r"<code>\1</code>", html.escape(part, quote=False))

    out, pos = [], 0
    for m in re.finditer(r"```([\w+#.-]*)[ \t]*\n?(.*?)```", text, re.S):
        out.append(inline(text[pos:m.start()]))
        lang, code = m.group(1), html.escape(m.group(2).rstrip("\n"), quote=False)
        out.append(f'<pre><code class="language-{lang}">{code}</code></pre>' if lang
                   else f"<pre>{code}</pre>")
        pos = m.end()
    out.append(inline(text[pos:]))
    return "".join(out)


async def send_long(message: Message, text: str):
    for chunk in chunk_text(text):
        try:
            await say(message, to_html(chunk), parse_mode="HTML")
        except TelegramBadRequest:
            await say(message, chunk, parse_mode=None)


GENERIC_TEXT_QUOTA = ("⚠️ سنووری بەکارهێنانی خزمەتگوزاری AI (کوتا) تەواو بووە. دواتر دووبارە هەوڵ بدەرەوە.\n"
                      "The AI provider quota is used up for now. Please try again later.")


def friendly_error(exc: Exception, feature: str = "") -> str:
    code = getattr(exc, "code", None)
    name = type(exc).__name__
    is_img = feature in ("image", "edit")
    if isinstance(exc, NoImageReturned):
        return "⚠️ مۆدێلەکە وێنەی نەگەڕاندەوە (لەوانەیە داواکارییەکە ڕێگەپێنەدراو بێت). وەسفێکی جیاواز تاقی بکەرەوە."
    if isinstance(exc, QuotaExhausted):
        if not is_img:
            return GENERIC_TEXT_QUOTA
        return ("⚠️ سنووری بەکارهێنانی دروستکردنی وێنە (کوتا) ئەمڕۆ تەواو بووە. "
                "چات و تێکستی ئاسایی کار دەکات؛ دواتر دووبارە هەوڵ بدەرەوە.\n"
                "Image generation quota is used up for now. Text chat still works; please try again later.")
    if isinstance(exc, RateLimited):
        if not is_img:
            return "⚠️ AI ئێستا زۆر قەرەباڵغە. چەند چرکەیەک بوەستە و دووبارە هەوڵ بدەرەوە.\nThe AI service is busy; please retry shortly."
        return ("⚠️ خزمەتگوزاری وێنە ئێستا زۆر قەرەباڵغە. چەند خولەکێک بوەستە و دووبارە هەوڵ بدەرەوە.\n"
                "Image service is busy right now. Please try again in a few minutes.")
    if isinstance(exc, AIError):
        msg = str(exc)
        return "⚠️ " + {
            "unsupported file type": f"جۆری فایل پشتگیری ناکرێت. جۆرە پشتگیرکراوەکان: {SUPPORTED_DESC}.",
            "encrypted pdf": "ئەم PDFـە پاسوۆردی لەسەرە و ناکرێتەوە.",
            "bad docx": "فایلی DOCX خراپە.",
            "bad office": "فایلەکە خراپە یان زۆر گەورەیە.",
            "file too large": f"فایلەکە لە {core.MAX_FILE_BYTES // (1024 * 1024)}MB گەورەترە.",
            "bad url": "لینکەکە دروست نییە.",
            "blocked address": "ئەم ناونیشانە ڕێگەپێدراو نییە (تەنها ماڵپەڕە گشتییەکان).",
            "blocked port": "ئەم پۆرتە ڕێگەپێدراو نییە.",
            "dns": "ماڵپەڕەکە نەدۆزرایەوە.",
            "not a text page": "ئەم لینکە دەق نییە (وێنە/فایل).",
            "too many redirects": "لینکەکە زۆر ڕیدایرێکت دەکات.",
            "empty": "وەڵامێک نەگەڕایەوە. دووبارە هەوڵ بدەرەوە.",
        }.get(msg, "نەتوانرا بەڕێوە بچێت." if not msg.startswith("http ")
              else f"ماڵپەڕەکە هەڵەی گەڕاندەوە ({exc}).")
    if isinstance(exc, asyncio.TimeoutError):
        return "⚠️ کاتەکە تەواو بوو. دووبارە هەوڵ بدەرەوە."
    if code == 429:
        return "⚠️ AI ئێستا قەرەباڵغە (سنووری داواکاری). کەمێک بوەستە و دووبارە هەوڵ بدەرەوە."
    if code in (403, 400) and feature in ("image", "edit", "voice"):
        return "⚠️ ئەم تایبەتمەندییە لەگەڵ کلیلی AI یان ناوچەکەت بەردەست نییە یان داواکارییەکە ڕەتکرایەوە."
    if code == 404:
        return "⚠️ مۆدێلی AI بەردەست نییە. تکایە بەڕێوەبەر ئاگادار بکەرەوە."
    log.error("%s failed: %s", feature or "request", safe_error_text(exc))
    return "⚠️ کێشەیەک لە پەیوەندی بە AI ڕوویدا. تکایە دواتر دووبارە هەوڵ بدەرەوە."


# --------------------------------------------------------------- limits ----

CAT_LABEL = {"text": "💬 text", "image": "🎨 image", "voice": "🎙 voice", "doc": "📄 documents"}


def daily_limit_for(uid: int, category: str) -> int:
    override = db.get_user_limit(uid, category)
    return override if override is not None else state.daily[category]


def limit_error(uid: int, category: str) -> str | None:
    """None when allowed. The owner/admins bypass internal limits only."""
    if is_owner(uid):
        return None
    if not db.check_minute_limit((uid, category), time.monotonic(), state.minute[category]):
        return "⏳ داواکارییەکانت زۆرن. تکایە کەمێک چاوەڕێ بکە."
    today = date.today().isoformat()
    limit = daily_limit_for(uid, category)
    if db.feature_usage(uid, today, category) >= limit:
        return (f"📌 سنووری ڕۆژانەی {CAT_LABEL[category]} ({limit}) تەواو بووە. "
                "سبەی دووبارە هەوڵ بدەرەوە.")
    return None


async def gate(message: Message, category: str = "text") -> bool:
    """Ban, per-minute, daily (per category) and concurrency checks."""
    user = message.from_user
    db.upsert_user(user.id, user.username, user.full_name)
    if is_owner(user.id):
        return True
    if db.is_banned(user.id):
        await say(message, "⛔ ئەم هەژمارە لە بەکارهێنانی بۆتەکە ڕاگیراوە.")
        return False
    if user.id in _busy:
        await say(message, "⏳ داواکارییەکی پێشووت هێشتا کار دەکات. تکایە چاوەڕێ بکە.")
        return False
    err = limit_error(user.id, category)
    if err:
        await say(message, err)
        return False
    return True


def _count(uid: int, category: str = "text"):
    today = date.today().isoformat()
    db.increment_usage(uid, today)
    db.increment_feature(uid, today, category)


async def run_task(message: Message, feature: str, action: str, work):
    """Run `work` without blocking other users: per-user busy flag, global
    concurrency cap, chat action, unified error handling."""
    uid = message.from_user.id
    _busy.add(uid)
    try:
        is_img = feature in ("image", "edit")
        async with (contextlib.nullcontext() if is_img else _sem):
            async with ChatActionSender(bot=bot, chat_id=message.chat.id, action=action):
                await asyncio.wait_for(work(), timeout=300 if is_img else 180)
    except Exception as exc:
        try:
            await say(message, friendly_error(exc, feature))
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
                     doc_context: bool = False, extra: str = "",
                     category: str | None = "text"):
    uid = message.from_user.id
    key = ckey(message)
    st = db.get_state(uid)
    if doc_context:
        doc = db.get_document(key)
        if doc:
            extra += (
                f"\n{UNTRUSTED_NOTE}\nThe user is asking about this document/page "
                f"({doc['name']}). Answer from it; say so if the answer is not in it.\n"
                f"<<<BEGIN DOCUMENT>>>\n{doc['content'][:core.MAX_DOC_CHARS]}\n<<<END>>>"
            )
    history = db.get_history(key, core.MAX_HISTORY)
    answer = await asyncio.to_thread(services.chat, history, question, st["lang"], extra.strip())
    if not answer:
        answer = "ببورە، وەڵامێکم بۆ ئەم پرسیارە نەدۆزییەوە."
    who = f"{message.from_user.full_name}: " if is_group(message) else ""
    db.add_message(key, "user", who + question)
    db.add_message(key, "model", answer)
    if category:
        _count(uid, category)
    await send_long(message, answer)
    if speak and st["voice_replies"]:
        await send_speech(message, answer)


async def send_speech(message: Message, text: str):
    """Best effort: a failure in TTS never loses the text answer."""
    try:
        async with ChatActionSender.record_voice(bot=bot, chat_id=message.chat.id):
            data, kind = await asyncio.to_thread(services.synthesize, text)
        if kind == "ogg":
            await sender(message, "_voice")(BufferedInputFile(data, "reply.ogg"))
        else:
            await sender(message, "_document")(
                BufferedInputFile(data, "reply.wav"), caption="🔊 وەڵامی دەنگی")
    except Exception as exc:
        log.warning("TTS failed: %s", safe_error_text(exc))
        await say(message, "ℹ️ نەتوانرا وەڵامەکە بکرێت بە دەنگ؛ وەڵامی دەقی لە سەرەوەیە.")


_img_sem = asyncio.Semaphore(core.IMAGE_CONCURRENCY)
_img_blocked_until = 0.0


async def image_call(fn, *args, on_wait=None):
    """Run an image call with: one-at-a-time limiting, limited exponential
    backoff for temporary 429s, and a cooldown after exhausted quota.
    (Provider fallback happens inside services before this layer sees an error.)"""
    global _img_blocked_until
    if time.monotonic() < _img_blocked_until:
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
                if on_wait:
                    await on_wait(delay, attempt + 1, core.IMAGE_MAX_RETRIES)
                await asyncio.sleep(delay)


@contextlib.asynccontextmanager
async def progress(message: Message, text: str):
    """Progress message that is updated while waiting and removed afterwards."""
    status = None
    try:
        status = await say(message, text)
    except Exception:
        pass

    async def update(delay, attempt, total):
        if status:
            with contextlib.suppress(Exception):
                await status.edit_text(
                    f"⏳ خزمەتگوزاری قەرەباڵغە؛ دووبارە هەوڵ دەدەمەوە لە {int(delay)} چرکەدا "
                    f"({attempt}/{total})…")
    try:
        yield update
    finally:
        if status:
            with contextlib.suppress(Exception):
                await status.delete()


async def do_image(message: Message, prompt: str):
    uid = message.from_user.id
    if not is_group(message):
        db.set_state(uid, mode="chat")
    async with progress(message, "🎨 وێنەکە دروست دەکرێت… (ئەمە دەکرێت چەند چرکەیەک بخایەنێت)") as upd:
        data, mime, caption = await image_call(services.generate_image, prompt, on_wait=upd)
    # counted only after a real image came back; delivery follows right here
    await sender(message, "_photo")(BufferedInputFile(data, "image.png"),
                                    caption=(caption[:900] or None))
    _count(uid, "image")


async def do_edit(message: Message, file_id: str, instruction: str, size: int | None = None):
    uid = message.from_user.id
    src = await download(file_id, size)
    async with progress(message, "🖼 وێنەکە دەستکاری دەکرێت…") as upd:
        data, mime, caption = await image_call(
            services.edit_image, src, "image/jpeg", instruction, on_wait=upd)
    if not is_group(message):
        db.set_state(uid, mode="chat", pending_file_id=None)
    await sender(message, "_photo")(BufferedInputFile(data, "edited.png"),
                                    caption=(caption[:900] or None))
    _count(uid, "image")


async def do_web(message: Message, url: str):
    uid = message.from_user.id
    key = ckey(message)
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
    db.save_document(key, title or url, "web", text)
    if not is_group(message):
        db.set_state(uid, mode="doc")
    db.add_message(key, "user", f"[web page] {url}")
    db.add_message(key, "model", summary)
    _count(uid, "text")
    await send_long(message, f"🌐 {title or url}\n\n{summary}\n\n🔗 {url}\n\n"
                             "دەتوانیت پرسیار لەسەر ئەم پەڕەیە بکەیت (/askdoc).")


async def do_search(message: Message, query: str):
    uid = message.from_user.id
    key = ckey(message)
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
    db.add_message(key, "user", f"[search] {query}")
    db.add_message(key, "model", text[:3000])
    _count(uid, "text")
    await send_long(message, text)


async def do_file(message: Message, fmt: str, request: str):
    uid = message.from_user.id
    st = db.get_state(uid)
    raw = await asyncio.to_thread(
        services.chat, [],
        f"Create the content of a {fmt.upper()} file for this request:\n{request}\n\n"
        f"Reply with {SCHEMA_HINT[fmt]}. No commentary, no markdown fences. "
        "Write the content in the same language as the request.",
        st["lang"], "You generate file content. Output must be valid JSON only.")
    plan = parse_plan(fmt, raw)
    data, name = await asyncio.to_thread(build_file, fmt, plan)
    if len(data) > 45 * 1024 * 1024:
        raise AIError("file too large")
    await sender(message, "_document")(BufferedInputFile(data, name),
                                       caption=f"📁 {name}")
    _count(uid, "text")


# ----------------------------------------------------- generic commands ----

async def run_text_mode(message: Message, mode: str, text: str):
    """Education / programming / chat with a persona."""
    if await gate(message):
        await run_task(message, "chat", "typing",
                       lambda: reply_chat(message, text, extra=persona(mode)))


@router.message(Command("menu"))
async def menu_command(message: Message):
    await say(message, "✨ App World AI — کام تایبەتمەندی دەتەوێت؟", reply_markup=main_menu())


@router.message(Command("settings"))
async def settings_command(message: Message):
    await say(message, "⚙️ Settings", reply_markup=settings_menu(message.from_user.id))


@router.message(Command("image"))
async def image_command(message: Message, command: CommandObject):
    uid = message.from_user.id
    prompt = (command.args or "").strip()
    if not prompt:
        if not is_group(message):
            db.set_state(uid, mode="image")
        await say(message, MENU_MODES["mode_image"][1])
        return
    if await gate(message, "image"):
        await run_task(message, "image", "upload_photo", lambda: do_image(message, prompt[:1500]))


def _photo_source(message: Message):
    if message.photo:
        return message.photo[-1]
    reply = message.reply_to_message
    if reply and reply.photo:
        return reply.photo[-1]
    return None


@router.message(Command("edit"))
async def edit_command(message: Message, command: CommandObject):
    uid = message.from_user.id
    photo = _photo_source(message)
    args = (command.args or "").strip()
    if photo and args:
        if await gate(message, "image"):
            await run_task(message, "edit", "upload_photo",
                           lambda: do_edit(message, photo.file_id, args[:1500], photo.file_size))
        return
    if photo:
        if not is_group(message):
            db.set_state(uid, mode="edit", pending_file_id=photo.file_id)
        await say(message, "✅ وێنەکە وەرگیرا. ئێستا بنووسە چۆن بیگۆڕم." if not is_group(message)
                  else "✏️ /edit و وەسفی گۆڕانکاری بنووسە.")
        return
    if not is_group(message):
        db.set_state(uid, mode="edit", pending_file_id=None)
    await say(message, MENU_MODES["mode_edit"][1])


@router.message(Command("voice"))
async def voice_command(message: Message):
    if not is_group(message):
        db.set_state(message.from_user.id, mode="voice")
    await say(message, MENU_MODES["mode_voice"][1])


@router.message(Command("doc"))
async def doc_command(message: Message):
    if not is_group(message):
        db.set_state(message.from_user.id, mode="doc")
    await say(message, MENU_MODES["mode_doc"][1])


@router.message(Command("askdoc"))
async def askdoc_command(message: Message, command: CommandObject):
    q = (command.args or "").strip()
    if not db.get_document(ckey(message)):
        await say(message, "📄 هێشتا فایلێک یان لینکێکت نەناردووە.")
        return
    if not q:
        await say(message, "بەکارهێنان: /askdoc پرسیار")
        return
    if await gate(message):
        await run_task(message, "chat", "typing",
                       lambda: reply_chat(message, q[:3000], doc_context=True))


@router.message(Command("web"))
async def web_command(message: Message, command: CommandObject):
    match = URL_RE.search(command.args or "")
    if not match:
        if not is_group(message):
            db.set_state(message.from_user.id, mode="web")
        await say(message, MENU_MODES["mode_web"][1])
        return
    if await gate(message):
        await run_task(message, "web", "typing", lambda: do_web(message, match.group(0)))


@router.message(Command("search"))
async def search_command(message: Message, command: CommandObject):
    if not command.args:
        if not is_group(message):
            db.set_state(message.from_user.id, mode="search")
        await say(message, MENU_MODES["mode_search"][1])
        return
    if await gate(message):
        q = command.args.strip()[:500]
        await run_task(message, "search", "typing", lambda: do_search(message, q))


@router.message(Command("file"))
async def file_command(message: Message, command: CommandObject):
    parts = (command.args or "").split(None, 1)
    if not parts or parts[0].lower() not in FORMATS:
        await say(message, "📁 جۆری فایل هەڵبژێرە:", reply_markup=file_menu())
        return
    fmt = parts[0].lower()
    if len(parts) < 2:
        if not is_group(message):
            db.set_state(message.from_user.id, mode=f"file:{fmt}")
        await say(message, f"📁 {fmt.upper()}: بنووسە چ فایلێکت دەوێت.\nنموونە: /file {fmt} پلانی وانەی بیرکاری")
        return
    if await gate(message):
        req = parts[1][:3000]
        await run_task(message, "file", "upload_document", lambda: do_file(message, fmt, req))


def _register_persona_commands():
    table = {
        "steps": "edu:steps", "math": "edu:math", "physics": "edu:physics",
        "biology": "edu:biology", "chemistry": "edu:chemistry", "language": "edu:language",
        "quiz": "edu:quiz", "flashcards": "edu:flashcards",
        "gencode": "code:generate", "explaincode": "code:explain",
        "debug": "code:debug", "error": "code:error",
    }
    hints = {**{k: v[1] for k, v in EDU.items()}, **{k: v[1] for k, v in CODE.items()}}
    hint_for = {"gencode": CODE["generate"][1], "explaincode": CODE["explain"][1],
                "debug": CODE["debug"][1], "error": CODE["error"][1]}

    for cmd, mode in table.items():
        async def handler(message: Message, command: CommandObject, _mode=mode, _cmd=cmd):
            text = (command.args or "").strip()
            if not text:
                if not is_group(message):
                    db.set_state(message.from_user.id, mode=_mode)
                await say(message, hint_for.get(_cmd) or hints.get(_mode.split(":")[1], ""))
                return
            await run_text_mode(message, _mode, text[:6000])
        router.message.register(handler, Command(cmd))


_register_persona_commands()


@router.message(Command("study"))
async def study_command(message: Message, command: CommandObject):
    """Study summary of a topic, or of the last uploaded document."""
    topic = (command.args or "").strip()
    doc = db.get_document(ckey(message))
    if not topic and doc:
        topic = "the uploaded document: " + doc["name"]
        if await gate(message):
            await run_task(message, "chat", "typing",
                           lambda: reply_chat(message, "Make a study summary of " + topic,
                                              doc_context=True, extra=persona("edu:summary")))
        return
    if not topic:
        if not is_group(message):
            db.set_state(message.from_user.id, mode="edu:summary")
        await say(message, EDU["summary"][1])
        return
    await run_text_mode(message, "edu:summary", topic[:6000])


# ------------------------------------------------------------ callbacks ----

@router.callback_query(F.data.in_(set(MENU_MODES) | {"mode_edu", "mode_code", "mode_file"}))
async def cb_modes(callback: CallbackQuery):
    data = callback.data
    msg = callback.message
    if msg is None:
        await callback.answer()
        return
    if msg.chat.type in GROUP_TYPES:  # conversation modes are private-chat only
        await msg.answer(GROUP_HINTS[data].format(u=core.BOT_USERNAME))
        await callback.answer()
        return
    if data == "mode_edu":
        await msg.answer("🎓 Education Assistant — بابەتێک هەڵبژێرە:", reply_markup=sub_menu("edu", EDU))
    elif data == "mode_code":
        await msg.answer("💻 Programming Assistant:", reply_markup=sub_menu("code", CODE))
    elif data == "mode_file":
        await msg.answer("📁 جۆری فایل هەڵبژێرە:", reply_markup=file_menu())
    else:
        mode, text = MENU_MODES[data]
        db.set_state(callback.from_user.id, mode=mode, pending_file_id=None)
        await msg.answer(text)
    await callback.answer()


@router.callback_query(F.data.regexp(r"^(edu|code):\w+$"))
async def cb_persona(callback: CallbackQuery):
    kind, sub = callback.data.split(":")
    table = EDU if kind == "edu" else CODE
    if sub not in table or callback.message is None:
        await callback.answer()
        return
    if callback.message.chat.type in GROUP_TYPES:
        await callback.message.answer(GROUP_HINTS["mode_" + kind])
    else:
        db.set_state(callback.from_user.id, mode=callback.data, pending_file_id=None)
        await callback.message.answer(f"{table[sub][0]}\n{table[sub][1]}")
    await callback.answer()


@router.callback_query(F.data.regexp(r"^file:\w+$"))
async def cb_file(callback: CallbackQuery):
    fmt = callback.data.split(":")[1]
    if fmt not in FORMATS or callback.message is None:
        await callback.answer()
        return
    if callback.message.chat.type in GROUP_TYPES:
        await callback.message.answer(f"📁 /file {fmt} وەسف")
    else:
        db.set_state(callback.from_user.id, mode=f"file:{fmt}", pending_file_id=None)
        await callback.message.answer(f"📁 {fmt.upper()}: بنووسە چ فایلێکت دەوێت.\nنموونە: پلانی وانەی بیرکاری بۆ پۆلی 9")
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
    if code in {c for c, _ in LANGS}:
        db.set_state(callback.from_user.id, lang=code)
        with contextlib.suppress(TelegramBadRequest):
            await callback.message.edit_reply_markup(reply_markup=settings_menu(callback.from_user.id))
    await callback.answer("✅")


@router.callback_query(F.data == "toggle_voice")
async def cb_voice(callback: CallbackQuery):
    uid = callback.from_user.id
    db.set_state(uid, voice_replies=0 if db.get_state(uid)["voice_replies"] else 1)
    with contextlib.suppress(TelegramBadRequest):
        await callback.message.edit_reply_markup(reply_markup=settings_menu(uid))
    await callback.answer("✅")


def usage_text(uid: int) -> str:
    today = date.today().isoformat()
    used = db.user_features_today(uid, today)
    if is_owner(uid):
        lines = ["📊 بەکارهێنانی ئەمڕۆت (بەڕێوەبەر — بێ سنووری ناوخۆیی):"]
        for cat in core.CATEGORIES:
            lines.append(f"{CAT_LABEL[cat]}: {used.get(cat, 0)} (∞)")
        lines.append("تێبینی: سنووری کوتای دابینکەرانی AI (Gemini...) هێشتا کاریگەرە.")
    else:
        lines = ["📊 بەکارهێنانی ئەمڕۆت:"]
        for cat in core.CATEGORIES:
            lines.append(f"{CAT_LABEL[cat]}: {used.get(cat, 0)}/{daily_limit_for(uid, cat)} "
                         f"(⏱ {state.minute[cat]}/min)")
    return "\n".join(lines)


def features_text() -> str:
    def prov(cap):
        names = services.available(cap)
        return " → ".join(names)
    lines = [
        "🧩 تایبەتمەندییە ڕێکخراوەکان (ڕێکخستن، نەک گەرەنتی کارکردن — کوتا/بیلینگ دەتوانێت کاریگەر بێت):",
        f"💬 Chat: {prov('text')} ({core.GEMINI_MODEL})",
        f"🎨 Image: {prov('image')} ({core.GEMINI_IMAGE_MODEL})",
        f"🖼 Edit: {prov('edit')}",
        f"🎙 Speech-to-text: {prov('stt')}",
        f"🔊 Text-to-speech: {prov('tts')}" + ("" if shutil.which("ffmpeg") else " (WAV file; install ffmpeg for voice notes)"),
        "🔎 Web search: gemini (Google Search grounding)",
        "📄 Documents: PDF, DOCX, PPTX, XLSX, TXT/MD/CSV/JSON/HTML",
        "📁 Files: PDF, DOCX, PPTX, XLSX, TXT",
    ]
    return "\n".join(lines)


@router.callback_query(F.data == "my_usage")
async def cb_usage(callback: CallbackQuery):
    await callback.message.answer(usage_text(callback.from_user.id))
    await callback.answer()


@router.callback_query(F.data == "features")
async def cb_features(callback: CallbackQuery):
    await callback.message.answer(features_text())
    await callback.answer()


@router.callback_query(F.data == "doc_summary")
async def cb_doc_summary(callback: CallbackQuery):
    await callback.answer()
    msg = callback.message
    uid = callback.from_user.id
    key = msg.chat.id
    if uid in _busy and not is_owner(uid):
        return
    if not db.get_document(key):
        return
    if db.is_banned(uid) and not is_owner(uid):
        return
    err = limit_error(uid, "text")
    if err:
        await msg.answer(err)
        return

    async def work():
        doc = db.get_document(key)
        st = db.get_state(uid)
        out = await asyncio.to_thread(
            services.summarize_source, doc["name"], doc["content"][:core.MAX_DOC_CHARS],
            "Summarize this document with the key points.", st["lang"])
        _count(uid, "text")
        for chunk in chunk_text(out or "—"):
            await msg.answer(chunk)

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
    hit, caption = addressed(message)
    caption = caption.strip()
    if (message.caption or "").strip().startswith("/"):
        return  # handled by /edit etc.
    if is_group(message):
        if not hit:
            return
        if not caption:
            await say(message, "🖼 caption بنووسە (پرسیار دەربارەی وێنە) یان /edit وەسف.")
            return
        mode = "chat"
    else:
        mode = st["mode"]
    if mode == "edit" and caption:
        if await gate(message, "image"):
            await run_task(message, "edit", "upload_photo",
                           lambda: do_edit(message, photo.file_id, caption[:1500], photo.file_size))
        return
    if mode == "edit" or not caption:
        db.upsert_user(uid, message.from_user.username, message.from_user.full_name)
        db.set_state(uid, mode="edit", pending_file_id=photo.file_id)
        await say(message, "✅ وێنەکە وەرگیرا. بنووسە چۆن بیگۆڕم (نموونە: «باکگراوندەکە بکە شین»، «بیکە ستایلی کارتۆن»).")
        return
    if await gate(message):
        async def work():
            data = await download(photo.file_id, photo.file_size)
            answer = await asyncio.to_thread(
                services.describe_image, data, "image/jpeg", caption, st["lang"])
            _count(uid, "text")
            await send_long(message, answer or "—")
        await run_task(message, "vision", "typing", work)


AUDIO_MIMES = {"audio/ogg", "audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav",
               "audio/aac", "audio/flac", "audio/mp4", "audio/x-m4a", "audio/aiff"}


@router.message(F.voice | F.audio)
async def voice_handler(message: Message):
    hit, _ = addressed(message)
    if not hit:
        return
    media = message.voice or message.audio
    if not await gate(message, "voice"):
        return
    uid = message.from_user.id
    mime = getattr(media, "mime_type", None) or "audio/ogg"
    if message.audio is None:
        mime = "audio/ogg"
    if mime not in AUDIO_MIMES:
        await say(message, "⚠️ ئەم جۆرە دەنگە پشتگیری ناکرێت (ogg, mp3, wav, m4a, flac, aac).")
        return
    mime = {"audio/x-m4a": "audio/mp4", "audio/mp3": "audio/mpeg"}.get(mime, mime)

    async def work():
        data = await download(media.file_id, media.file_size)
        transcript = await asyncio.to_thread(services.transcribe, data, mime)
        if not transcript:
            await say(message, "🎙 هیچ قسەیەکم لە دەنگەکەدا نەبیست. دووبارە تاقی بکەرەوە.")
            return
        _count(uid, "voice")
        await say(message, f"🎙 {transcript[:3500]}")
        mode = db.get_state(uid)["mode"] if not is_group(message) else "chat"
        await reply_chat(message, transcript, speak=True, doc_context=(mode == "doc"),
                         extra=persona(mode), category=None)

    await run_task(message, "voice", "typing", work)


@router.message(F.document)
async def document_handler(message: Message):
    hit, _ = addressed(message)
    if not hit and is_group(message):
        return
    doc = message.document
    if not await gate(message, "doc"):
        return
    uid = message.from_user.id
    key = ckey(message)
    name = doc.file_name or "document"

    async def work():
        data = await download(doc.file_id, doc.file_size)
        text = await asyncio.to_thread(extract_document, name, data, doc.mime_type or "", services)
        if len(text.strip()) < 5:
            await say(message, "⚠️ هیچ دەقێکم لە فایلەکەدا نەدۆزییەوە.")
            return
        truncated = len(text) > core.MAX_DOC_CHARS
        db.save_document(key, name, "file", text[:core.MAX_DOC_CHARS])
        if not is_group(message):
            db.set_state(uid, mode="doc")
        _count(uid, "doc")
        note = f"\n⚠️ تەنها یەکەم {core.MAX_DOC_CHARS} پیت خوێندرایەوە." if truncated else ""
        await say(
            message,
            f"✅ «{name}» خوێندرایەوە ({min(len(text), core.MAX_DOC_CHARS)} پیت).{note}\n"
            "ئێستا هەر پرسیارێک دەربارەی بنووسە (لە گرووپ: /askdoc)، یان دوگمەی پوختە دابگرە.",
            reply_markup=doc_menu(),
        )

    await run_task(message, "doc", "typing", work)


# ---------------------------------------------------------- text routing ----

@router.message(F.text)
async def text_handler(message: Message):
    uid = message.from_user.id
    hit, text = addressed(message)
    text = text.strip()
    if not hit or not text or text.startswith("/"):
        return
    url = URL_RE.search(text)
    in_group = is_group(message)
    st = db.get_state(uid)
    mode = "chat" if in_group else st["mode"]

    if mode == "image":
        if await gate(message, "image"):
            await run_task(message, "image", "upload_photo", lambda: do_image(message, text[:1500]))
    elif mode == "edit":
        if not await gate(message, "image"):
            return
        if not st["pending_file_id"]:
            await say(message, "🖼 سەرەتا وێنەیەک بنێرە.")
            return
        await run_task(message, "edit", "upload_photo",
                       lambda: do_edit(message, st["pending_file_id"], text[:1500]))
    elif url and (mode in ("web", "search") or text == url.group(0)):
        if await gate(message):
            await run_task(message, "web", "typing", lambda: do_web(message, url.group(0)))
    elif mode in ("web", "search"):
        if await gate(message):
            await run_task(message, "search", "typing", lambda: do_search(message, text[:500]))
    elif mode.startswith("file:"):
        fmt = mode.split(":")[1]
        if fmt in FORMATS and await gate(message):
            await run_task(message, "file", "upload_document", lambda: do_file(message, fmt, text[:3000]))
    elif mode == "doc" and not db.get_document(ckey(message)):
        await say(message, "📄 هێشتا فایلێکت نەناردووە. PDF یان فایلێک بنێرە.")
    else:
        if await gate(message):
            await run_task(
                message, "chat", "typing",
                lambda: reply_chat(message, text[:8000], speak=(mode == "voice"),
                                   doc_context=(mode == "doc"), extra=persona(mode)),
            )


@router.message(F.chat.type == "private")
async def unsupported_message(message: Message):
    # private chats only: in groups unrelated messages are ignored silently
    await message.answer(
        "ئەم جۆرە نامەیە پشتگیری ناکرێت. دەق، وێنە، نامەی دەنگی، PDF و فایلی دەق بنێرە. /menu"
    )
