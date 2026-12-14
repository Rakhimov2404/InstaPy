"""SQLite storage for AniSensei: anime cards by code, required channels, users."""

import sqlite3
import time
from contextlib import closing

FIELDS = ("code", "title", "photo", "genre", "episodes", "rating", "about", "trailer", "watch")


class DB:
    def __init__(self, path: str):
        self.path = path
        with closing(self._c()) as c, c:
            c.execute("PRAGMA journal_mode = WAL")
            c.executescript("""
                CREATE TABLE IF NOT EXISTS anime (
                    code TEXT PRIMARY KEY, title TEXT NOT NULL, photo TEXT, genre TEXT,
                    episodes TEXT, rating TEXT, about TEXT, trailer TEXT, watch TEXT,
                    views INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS channels (
                    chat TEXT PRIMARY KEY, title TEXT, link TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS clips (
                    code TEXT PRIMARY KEY, file_id TEXT NOT NULL, caption TEXT,
                    created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS vip (
                    id INTEGER PRIMARY KEY, until INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY, username TEXT, first_seen INTEGER NOT NULL);
            """)

    def _c(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        return c

    # users
    def touch(self, uid, username):
        with closing(self._c()) as c, c:
            c.execute("INSERT INTO users VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                      "username = excluded.username", (uid, username, int(time.time())))

    def user_ids(self):
        with closing(self._c()) as c:
            return [r[0] for r in c.execute("SELECT id FROM users")]

    def counts(self):
        with closing(self._c()) as c:
            day = int(time.time()) - 86400
            return {
                "users": c.execute("SELECT COUNT(*) FROM users").fetchone()[0],
                "new": c.execute("SELECT COUNT(*) FROM users WHERE first_seen > ?", (day,)).fetchone()[0],
                "anime": c.execute("SELECT COUNT(*) FROM anime").fetchone()[0],
                "views": c.execute("SELECT COALESCE(SUM(views), 0) FROM anime").fetchone()[0],
            }

    # anime
    def get(self, code):
        with closing(self._c()) as c:
            return c.execute("SELECT * FROM anime WHERE code = ?", (code,)).fetchone()

    def seen(self, code):
        with closing(self._c()) as c, c:
            c.execute("UPDATE anime SET views = views + 1 WHERE code = ?", (code,))

    def save(self, d: dict):
        with closing(self._c()) as c, c:
            c.execute("INSERT OR REPLACE INTO anime (code, title, photo, genre, episodes, rating, "
                      "about, trailer, watch, views, created_at) VALUES (?,?,?,?,?,?,?,?,?, "
                      "COALESCE((SELECT views FROM anime WHERE code = ?), 0), ?)",
                      (*[d.get(f) for f in FIELDS], d["code"], int(time.time())))

    def delete(self, code) -> bool:
        with closing(self._c()) as c, c:
            return c.execute("DELETE FROM anime WHERE code = ?", (code,)).rowcount > 0

    def all(self):
        with closing(self._c()) as c:
            return c.execute("SELECT code, title, views FROM anime ORDER BY "
                             "CAST(code AS INTEGER), code").fetchall()

    def latest(self, n=10):
        with closing(self._c()) as c:
            return c.execute("SELECT code, title FROM anime ORDER BY created_at DESC LIMIT ?",
                             (n,)).fetchall()

    def popular(self, n=10):
        with closing(self._c()) as c:
            return c.execute("SELECT code, title FROM anime ORDER BY views DESC LIMIT ?",
                             (n,)).fetchall()

    def page(self, page, size=10):
        with closing(self._c()) as c:
            total = c.execute("SELECT COUNT(*) FROM anime").fetchone()[0]
            rows = c.execute("SELECT code, title FROM anime ORDER BY title LIMIT ? OFFSET ?",
                             (size, page * size)).fetchall()
            return rows, total

    def genres(self):
        with closing(self._c()) as c:
            out = set()
            for (g,) in c.execute("SELECT genre FROM anime WHERE genre IS NOT NULL"):
                out.update(x.strip().capitalize() for x in g.split(",") if x.strip())
            return sorted(out)

    def by_genre(self, genre):
        with closing(self._c()) as c:
            return c.execute("SELECT code, title FROM anime WHERE genre LIKE ? ORDER BY title "
                             "LIMIT 30", (f"%{genre}%",)).fetchall()

    # the admin's own short videos (reviews, recommendations) shown with a card
    def clip(self, code):
        with closing(self._c()) as c:
            return c.execute("SELECT * FROM clips WHERE code = ?", (code,)).fetchone()

    def set_clip(self, code, file_id, caption):
        with closing(self._c()) as c, c:
            c.execute("INSERT OR REPLACE INTO clips VALUES (?, ?, ?, ?)",
                      (code, file_id, caption, int(time.time())))

    def del_clip(self, code) -> bool:
        with closing(self._c()) as c, c:
            return c.execute("DELETE FROM clips WHERE code = ?", (code,)).rowcount > 0

    # vip: no required channels, no promo line
    def vip_until(self, uid) -> int:
        with closing(self._c()) as c:
            r = c.execute("SELECT until FROM vip WHERE id = ?", (uid,)).fetchone()
            return r[0] if r else 0

    def set_vip(self, uid, days):
        until = int(time.time()) + days * 86400
        with closing(self._c()) as c, c:
            c.execute("INSERT OR REPLACE INTO vip VALUES (?, ?)", (uid, until))
        return until

    def search(self, text):
        with closing(self._c()) as c:
            return c.execute("SELECT code, title FROM anime WHERE title LIKE ? LIMIT 10",
                             (f"%{text}%",)).fetchall()

    # channels
    def channels(self):
        with closing(self._c()) as c:
            return c.execute("SELECT * FROM channels").fetchall()

    def add_channel(self, chat, title, link):
        with closing(self._c()) as c, c:
            c.execute("INSERT OR REPLACE INTO channels VALUES (?, ?, ?)", (chat, title, link))

    def del_channel(self, chat) -> bool:
        with closing(self._c()) as c, c:
            return c.execute("DELETE FROM channels WHERE chat = ?", (chat,)).rowcount > 0
