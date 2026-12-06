import sqlite3
import threading
from pathlib import Path
from datetime import date


class Database:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    name TEXT,
                    first_seen TEXT DEFAULT CURRENT_TIMESTAMP,
                    banned INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_messages_user
                    ON messages(user_id, id DESC);
                CREATE TABLE IF NOT EXISTS usage (
                    user_id INTEGER NOT NULL,
                    day TEXT NOT NULL,
                    requests INTEGER DEFAULT 0,
                    PRIMARY KEY(user_id, day)
                );
                CREATE TABLE IF NOT EXISTS user_state (
                    user_id INTEGER PRIMARY KEY,
                    mode TEXT DEFAULT 'chat',
                    pending_file_id TEXT,
                    lang TEXT DEFAULT 'auto',
                    voice_replies INTEGER DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS documents (
                    user_id INTEGER PRIMARY KEY,
                    name TEXT,
                    kind TEXT,
                    content TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS feature_usage (
                    user_id INTEGER NOT NULL,
                    day TEXT NOT NULL,
                    feature TEXT NOT NULL,
                    count INTEGER DEFAULT 0,
                    PRIMARY KEY(user_id, day, feature)
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS user_limits (
                    user_id INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    daily INTEGER NOT NULL,
                    PRIMARY KEY(user_id, category)
                );
            """)
            self.conn.commit()
        self.minute_requests = {}

    def upsert_user(self, user_id, username, name):
        with self.lock:
            self.conn.execute("""
                INSERT INTO users(user_id, username, name)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username=excluded.username, name=excluded.name
            """, (user_id, username, name))
            self.conn.commit()

    def is_banned(self, user_id):
        with self.lock:
            row = self.conn.execute(
                "SELECT banned FROM users WHERE user_id=?", (user_id,)
            ).fetchone()
            return bool(row and row["banned"])

    def set_banned(self, user_id, banned):
        with self.lock:
            self.conn.execute(
                "INSERT INTO users(user_id, banned) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET banned=excluded.banned",
                (user_id, int(banned)),
            )
            self.conn.commit()

    def check_minute_limit(self, user_id, now, limit):
        with self.lock:
            q = self.minute_requests.setdefault(user_id, [])
            q[:] = [stamp for stamp in q if now - stamp < 60]
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def daily_usage(self, user_id, day):
        with self.lock:
            row = self.conn.execute(
                "SELECT requests FROM usage WHERE user_id=? AND day=?",
                (user_id, day),
            ).fetchone()
            return row["requests"] if row else 0

    def increment_usage(self, user_id, day):
        with self.lock:
            self.conn.execute("""
                INSERT INTO usage(user_id, day, requests) VALUES (?, ?, 1)
                ON CONFLICT(user_id, day)
                DO UPDATE SET requests=requests+1
            """, (user_id, day))
            self.conn.commit()

    def add_message(self, user_id, role, content):
        with self.lock:
            self.conn.execute(
                "INSERT INTO messages(user_id, role, content) VALUES (?, ?, ?)",
                (user_id, role, content),
            )
            self.conn.commit()

    def get_history(self, user_id, limit):
        with self.lock:
            rows = self.conn.execute(
                "SELECT role, content FROM messages WHERE user_id=? "
                "ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return list(reversed(rows))

    def clear_history(self, user_id):
        with self.lock:
            self.conn.execute("DELETE FROM messages WHERE user_id=?", (user_id,))
            self.conn.commit()

    def stats(self):
        today = date.today().isoformat()
        with self.lock:
            users = self.conn.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
            messages = self.conn.execute(
                "SELECT COUNT(*) n FROM messages WHERE role='user'"
            ).fetchone()["n"]
            today_users = self.conn.execute(
                "SELECT COUNT(DISTINCT user_id) n FROM usage WHERE day=? AND requests>0",
                (today,),
            ).fetchone()["n"]
            banned = self.conn.execute(
                "SELECT COUNT(*) n FROM users WHERE banned=1"
            ).fetchone()["n"]
            return {
                "users": users, "messages": messages,
                "today_users": today_users, "banned": banned
            }

    def recent_users(self, limit=15):
        with self.lock:
            return self.conn.execute(
                "SELECT user_id, username, name FROM users "
                "ORDER BY first_seen DESC LIMIT ?", (limit,)
            ).fetchall()

    # ---- per-user state / settings (new tables; existing data untouched)
    def get_state(self, user_id):
        with self.lock:
            row = self.conn.execute(
                "SELECT mode, pending_file_id, lang, voice_replies "
                "FROM user_state WHERE user_id=?", (user_id,)
            ).fetchone()
            if row:
                return dict(row)
            return {"mode": "chat", "pending_file_id": None,
                    "lang": "auto", "voice_replies": 1}

    def set_state(self, user_id, **fields):
        allowed = {"mode", "pending_file_id", "lang", "voice_replies"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        with self.lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO user_state(user_id) VALUES (?)", (user_id,)
            )
            cols = ", ".join(f"{k}=?" for k in fields)
            self.conn.execute(
                f"UPDATE user_state SET {cols} WHERE user_id=?",
                (*fields.values(), user_id),
            )
            self.conn.commit()

    def save_document(self, user_id, name, kind, content):
        with self.lock:
            self.conn.execute(
                "INSERT INTO documents(user_id, name, kind, content) VALUES (?,?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET name=excluded.name, "
                "kind=excluded.kind, content=excluded.content, "
                "created_at=CURRENT_TIMESTAMP",
                (user_id, name, kind, content),
            )
            self.conn.commit()

    def get_document(self, user_id):
        with self.lock:
            row = self.conn.execute(
                "SELECT name, kind, content FROM documents WHERE user_id=?", (user_id,)
            ).fetchone()
            return dict(row) if row else None

    def feature_usage(self, user_id, day, feature):
        with self.lock:
            row = self.conn.execute(
                "SELECT count FROM feature_usage WHERE user_id=? AND day=? AND feature=?",
                (user_id, day, feature),
            ).fetchone()
            return row["count"] if row else 0

    def increment_feature(self, user_id, day, feature):
        with self.lock:
            self.conn.execute(
                "INSERT INTO feature_usage(user_id, day, feature, count) VALUES (?,?,?,1) "
                "ON CONFLICT(user_id, day, feature) DO UPDATE SET count=count+1",
                (user_id, day, feature),
            )
            self.conn.commit()

    # ---- runtime settings (limits changed by admins survive restarts)
    def get_setting(self, key, default=None):
        with self.lock:
            row = self.conn.execute(
                "SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key, value):
        with self.lock:
            self.conn.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)))
            self.conn.commit()

    # ---- per-user limit overrides
    def get_user_limit(self, user_id, category):
        with self.lock:
            row = self.conn.execute(
                "SELECT daily FROM user_limits WHERE user_id=? AND category=?",
                (user_id, category)).fetchone()
            return row["daily"] if row else None

    def set_user_limit(self, user_id, category, daily):
        with self.lock:
            if daily is None:
                self.conn.execute(
                    "DELETE FROM user_limits WHERE user_id=? AND category=?",
                    (user_id, category))
            else:
                self.conn.execute(
                    "INSERT INTO user_limits(user_id, category, daily) VALUES (?,?,?) "
                    "ON CONFLICT(user_id, category) DO UPDATE SET daily=excluded.daily",
                    (user_id, category, int(daily)))
            self.conn.commit()

    def user_limits(self, user_id):
        with self.lock:
            rows = self.conn.execute(
                "SELECT category, daily FROM user_limits WHERE user_id=?",
                (user_id,)).fetchall()
            return {r["category"]: r["daily"] for r in rows}

    # ---- statistics
    def feature_totals(self, day=None):
        """Usage per feature: for one day, or all time when day is None."""
        with self.lock:
            if day:
                rows = self.conn.execute(
                    "SELECT feature, SUM(count) n FROM feature_usage WHERE day=? "
                    "GROUP BY feature", (day,)).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT feature, SUM(count) n FROM feature_usage "
                    "GROUP BY feature").fetchall()
            return {r["feature"]: r["n"] or 0 for r in rows}

    def user_features_today(self, user_id, day):
        with self.lock:
            rows = self.conn.execute(
                "SELECT feature, count FROM feature_usage WHERE user_id=? AND day=?",
                (user_id, day)).fetchall()
            return {r["feature"]: r["count"] for r in rows}

    def get_user(self, user_id):
        with self.lock:
            row = self.conn.execute(
                "SELECT user_id, username, name, first_seen, banned FROM users "
                "WHERE user_id=?", (user_id,)).fetchone()
            return dict(row) if row else None

    def close(self):
        with self.lock:
            self.conn.close()
