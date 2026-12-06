import asyncio
import datetime
import sqlite3

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import SendMessage, SendPhoto, SendChatAction, GetMe, DeleteMessage
from aiogram.types import Update, Message, Chat, User, Message as TgMessage

from app import core, features, main
from app.core import db, state
from app.database import Database
from app.files import FORMATS, build_file, parse_plan
from app.services import AIServices, QuotaExhausted, _check_public_url, AIError, fallbackable
from app.providers import ProviderHTTPError, OpenAICompat

OWNER = 6450069400
USER = 111


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []

    async def close(self): pass
    async def stream_content(self, *a, **k): yield b""

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, (SendMessage,)):
            return Message(message_id=len(self.calls) + 1000, date=datetime.datetime.now(),
                           chat=Chat(id=method.chat_id, type="private"), text=method.text)
        if isinstance(method, SendPhoto):
            return Message(message_id=len(self.calls) + 1000, date=datetime.datetime.now(),
                           chat=Chat(id=method.chat_id, type="private"))
        return True

    def sent(self, kind):
        return [c for c in self.calls if isinstance(c, kind)]


@pytest.fixture
def env(monkeypatch):
    sess = FakeSession()
    b = Bot("123456:TESTTOKEN", session=sess)
    for mod in (core, features, main):
        monkeypatch.setattr(mod, "bot", b, raising=False)
    monkeypatch.setattr(core, "BOT_USERNAME", "openai_chats_bot")
    monkeypatch.setattr(core, "BOT_ID", 999)
    monkeypatch.setattr(features.services, "chat", lambda *a, **k: "answer")
    monkeypatch.setattr(features.services, "generate_image",
                        lambda p: (b"\x89PNG", "image/png", ""))
    main.dp.message.middleware  # noqa
    # fresh dedup state per test
    for mw in main.dp.message.outer_middleware:
        if hasattr(mw, "seen"):
            mw.seen.clear()
    features._busy.clear()
    db.conn.execute("DELETE FROM feature_usage"); db.conn.commit()
    db.minute_requests.clear()
    return b, sess


_mid = [0]


async def send(b, text=None, uid=USER, chat_id=None, chat_type="private", reply_to_bot=False, **extra):
    _mid[0] += 1
    chat_id = chat_id if chat_id is not None else (uid if chat_type == "private" else -100500)
    data = dict(message_id=_mid[0], date=datetime.datetime.now(),
                chat=Chat(id=chat_id, type=chat_type),
                from_user=User(id=uid, is_bot=False, first_name="U", username="someone"))
    if text is not None:
        data["text"] = text
        if text.startswith("/"):
            from aiogram.types import MessageEntity
            cmd = text.split()[0]
            data["entities"] = [MessageEntity(type="bot_command", offset=0, length=len(cmd))]
        if "@openai_chats_bot" in text and not text.startswith("/"):
            from aiogram.types import MessageEntity
            i = text.index("@openai_chats_bot")
            data["entities"] = [MessageEntity(type="mention", offset=i, length=len("@openai_chats_bot"))]
    if reply_to_bot:
        data["reply_to_message"] = Message(message_id=1, date=datetime.datetime.now(),
            chat=Chat(id=chat_id, type=chat_type), from_user=User(id=999, is_bot=True, first_name="bot"))
    data.update(extra)
    await main.dp.feed_update(b, Update(update_id=_mid[0], message=Message(**data)))


def texts(sess):
    return [c.text for c in sess.sent(SendMessage)]


def test_owner_config():
    assert OWNER in core.ADMIN_IDS and OWNER == core.OWNER_ID


def test_owner_vs_user_text_limit(env):
    b, sess = env
    async def go():
        for _ in range(5):
            await send(b, "hello", uid=OWNER)
        owner_answers = len([t for t in texts(sess) if "answer" in t])
        sess.calls.clear()
        for _ in range(5):
            await send(b, "hello", uid=USER)
        return owner_answers, len([t for t in texts(sess) if "answer" in t]), texts(sess)
    o, u, t = asyncio.run(go())
    assert o == 5            # owner unlimited
    assert u == 3            # regular user capped at DAILY_USER_LIMIT=3
    assert any("سنووری ڕۆژانە" in x for x in t)


def test_image_limit_separate_from_text(env):
    b, sess = env
    async def go():
        await send(b, "/image a cat", uid=USER)
        await send(b, "/image a dog", uid=USER)
        photos = len(sess.sent(SendPhoto))
        await send(b, "still chatting", uid=USER)
        return photos, any("answer" in t for t in texts(sess))
    photos, text_ok = asyncio.run(go())
    assert photos == 1 and text_ok
    assert db.feature_usage(USER, datetime.date.today().isoformat(), "image") == 1
    assert db.feature_usage(USER, datetime.date.today().isoformat(), "text") == 1


def test_owner_image_unlimited_in_group(env):
    b, sess = env
    async def go():
        for _ in range(3):
            await send(b, "/image a cat", uid=OWNER, chat_type="supergroup")
    asyncio.run(go())
    assert len(sess.sent(SendPhoto)) == 3


def test_admin_commands_hidden_from_users(env):
    b, sess = env
    async def go():
        for cmd in ("/admin", "/stats", "/users", "/ban 5", "/setlimit 99", "/userinfo 1", "/limits"):
            await send(b, cmd, uid=USER)
        assert texts(sess) == []
        before = state.daily["text"]
        await send(b, "/setlimit image 7", uid=OWNER)
        await send(b, "/ban 222", uid=OWNER)
        await send(b, "/ban %d" % OWNER, uid=OWNER)
        return before
    asyncio.run(go())
    assert state.daily["image"] == 7 and db.get_setting("limit_daily_image") == "7"
    assert db.is_banned(222) and not db.is_banned(OWNER)
    state.daily["image"] = 1


def test_banned_user_blocked(env):
    b, sess = env
    db.set_banned(333, True)
    asyncio.run(send(b, "hi", uid=333))
    assert not any("answer" in t for t in texts(sess))
    db.set_banned(333, False)


def test_group_only_when_addressed(env):
    b, sess = env
    async def go():
        await send(b, "random chatter", uid=USER, chat_type="supergroup")
        n0 = len(texts(sess))
        await send(b, "@openai_chats_bot hello", uid=USER, chat_type="supergroup")
        await send(b, "reply to bot", uid=USER, chat_type="supergroup", reply_to_bot=True)
        return n0
    n0 = asyncio.run(go())
    assert n0 == 0
    assert len([t for t in texts(sess) if "answer" in t]) == 2


def test_group_history_separate_and_duplicate_ignored(env):
    b, sess = env
    async def go():
        await send(b, "@openai_chats_bot one", uid=USER, chat_type="supergroup", chat_id=-1)
        await send(b, "@openai_chats_bot two", uid=OWNER, chat_type="supergroup", chat_id=-2)
        # same update id/message twice -> second dropped
        _mid[0] += 1
        mid = _mid[0]
        for _ in range(2):
            from aiogram.types import MessageEntity
            msg = Message(message_id=mid, date=datetime.datetime.now(), chat=Chat(id=-3, type="supergroup"),
                          from_user=User(id=OWNER, is_bot=False, first_name="O"), text="/image x",
                          entities=[MessageEntity(type="bot_command", offset=0, length=6)])
            await main.dp.feed_update(b, Update(update_id=mid, message=msg))
    asyncio.run(go())
    assert [r["content"] for r in db.get_history(-1, 10)][0].endswith("one")
    assert [r["content"] for r in db.get_history(-2, 10)][0].endswith("two")
    assert len(sess.sent(SendPhoto)) == 1


def test_privileged_unknown_private_message_gets_hint_but_group_silent(env):
    b, sess = env
    async def go():
        await send(b, None, uid=USER, chat_type="supergroup", sticker=None)
    asyncio.run(go())
    assert texts(sess) == []


def test_text_quota_message(env, monkeypatch):
    b, sess = env
    def boom(*a, **k): raise QuotaExhausted("quota")
    monkeypatch.setattr(features.services, "chat", boom)
    asyncio.run(send(b, "hi", uid=OWNER))
    assert any("کوتا" in t for t in texts(sess))


# ---------------- services / providers

class Alt(OpenAICompat):
    def __init__(self): super().__init__("k", "", text_model="m", image_model="i")
    def chat(self, *a): return "from-alt"
    def generate_image(self, p): return b"alt", "image/png", ""


class Err(Exception):
    def __init__(self, code): self.code = code


def make_services(prefs=None, alt=None):
    s = AIServices(None, "m", "i", "t", "v", "s", 100, alt=alt, prefs=prefs or {}, text_retries=0)
    return s


def test_fallback_only_when_configured():
    s = make_services()
    s._chat_gemini = lambda *a: (_ for _ in ()).throw(Err(429))
    with pytest.raises(Exception) as e:
        s.chat([], "q")
    assert getattr(e.value, "code", None) in (429, None)
    s2 = make_services(alt=Alt())
    s2._chat_gemini = lambda *a: (_ for _ in ()).throw(Err(503))
    assert s2.chat([], "q") == "from-alt"
    s2._gen_gemini = lambda p: (_ for _ in ()).throw(Err(429))
    assert s2.generate_image("x")[0] == b"alt"
    s3 = make_services(alt=Alt(), prefs={"text": "openai"})
    assert s3._order("text") == ["openai", "gemini"]
    assert s3._order("stt") == ["gemini"]          # no STT model configured


def test_quota_not_retried_forever():
    calls = []
    s = make_services()
    s.text_retries = 5
    def fn():
        calls.append(1)
        raise Err(429)
    from app.services import classify_429
    class Quota(Exception):
        code = 429
        def __str__(self): return "RESOURCE_EXHAUSTED limit: 0 PerDay"
    def q(): calls.append(1); raise Quota()
    with pytest.raises(QuotaExhausted):
        s._with_backoff(q, 5)
    assert len(calls) == 1


def test_ssrf_blocked():
    for url in ("http://127.0.0.1/", "http://localhost/", "http://10.0.0.1/", "http://169.254.169.254/",
                "http://[::1]/", "ftp://example.com/", "http://example.com:8080/"):
        with pytest.raises(AIError):
            _check_public_url(url)


def test_files_all_formats():
    for fmt in FORMATS:
        data, name = build_file(fmt, parse_plan(fmt, '```json\n{"title":"سڵاو","blocks":[{"t":"p","x":"ئەمە"}],'
                                '"slides":[{"title":"a","bullets":["b"]}],"sheets":[{"name":"s","columns":["a"],"rows":[["=1"]]}]}\n```'))
        assert data and name.endswith(fmt)
    assert build_file("pdf", parse_plan("pdf", "just text, not json"))[0][:4] == b"%PDF"


def test_code_formatting():
    h = features.to_html("a <b> ```python\nprint('<x>')\n``` `y`")
    assert "<pre><code" in h and "&lt;b&gt;" in h and "&lt;x&gt;" in h and "<code>y</code>" in h
    big = "```py\n" + "x = 1\n" * 2000 + "```"
    for c in features.chunk_text(big):
        assert c.count("```") % 2 == 0 and len(c) < 4000


def test_migration_preserves_old_db(tmp_path):
    p = str(tmp_path / "old.sqlite3")
    c = sqlite3.connect(p)
    c.executescript("CREATE TABLE users(user_id INTEGER PRIMARY KEY, username TEXT, name TEXT, first_seen TEXT, banned INTEGER DEFAULT 0);"
                    "CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER NOT NULL,role TEXT NOT NULL,content TEXT NOT NULL,created_at TEXT);"
                    "INSERT INTO users(user_id,name) VALUES (5,'old'); INSERT INTO messages(user_id,role,content) VALUES (5,'user','hi');")
    c.commit(); c.close()
    d = Database(p)
    assert d.get_history(5, 10)[0]["content"] == "hi" and d.get_user(5)["name"] == "old"
