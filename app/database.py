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

    def close(self):
        with self.lock:
            self.conn.close()
