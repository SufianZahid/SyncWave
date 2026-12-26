"""SQLite storage: users, groups, message history and offline queues."""

import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    name TEXT PRIMARY KEY,
    salt TEXT NOT NULL,
    key  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS groups (
    name TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS members (
    group_name TEXT REFERENCES groups(name),
    user_name  TEXT REFERENCES users(name),
    PRIMARY KEY (group_name, user_name)
);
CREATE TABLE IF NOT EXISTS messages (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    msg_id TEXT UNIQUE NOT NULL,
    sender TEXT NOT NULL,
    target TEXT NOT NULL,          -- user name or #group
    body   TEXT NOT NULL,
    ts     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS message_queue (   -- not yet acknowledged
    msg_id    TEXT REFERENCES messages(msg_id),
    recipient TEXT NOT NULL,
    PRIMARY KEY (msg_id, recipient)
);
CREATE TABLE IF NOT EXISTS files (
    xfer_id      TEXT PRIMARY KEY,
    sender       TEXT NOT NULL,
    target       TEXT NOT NULL,
    name         TEXT NOT NULL,
    size         INTEGER NOT NULL,
    sha256       TEXT NOT NULL,
    upload_token TEXT NOT NULL,
    uploaded     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS file_queue (      -- not yet downloaded
    xfer_id   TEXT REFERENCES files(xfer_id),
    recipient TEXT NOT NULL,
    token     TEXT NOT NULL,
    PRIMARY KEY (xfer_id, recipient)
);
"""


class Database:
    """One shared connection. The lock lets only one thread use it at a time."""

    def __init__(self, path):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)

    def close(self):
        with self._lock:
            self._db.close()

    def _read(self, sql, *values):
        with self._lock:
            return [dict(row) for row in self._db.execute(sql, values)]

    def _write(self, sql, *values):
        """Run one change and return how many rows it affected."""
        with self._lock, self._db:
            return self._db.execute(sql, values).rowcount

    # Users

    def add_user(self, name, salt, key):
        """Return False if the name is already taken."""
        return self._write("INSERT OR IGNORE INTO users VALUES (?,?,?)", name, salt, key) == 1

    def get_user(self, name):
        rows = self._read("SELECT * FROM users WHERE name=?", name)
        return rows[0] if rows else None

    # Groups

    def create_group(self, group, user):
        """Return False if the group already exists."""
        if self._write("INSERT OR IGNORE INTO groups VALUES (?)", group) == 0:
            return False
        self.join_group(group, user)
        return True

    def group_exists(self, group):
        return bool(self._read("SELECT 1 FROM groups WHERE name=?", group))

    def join_group(self, group, user):
        self._write("INSERT OR IGNORE INTO members VALUES (?,?)", group, user)

    def leave_group(self, group, user):
        return self._write(
            "DELETE FROM members WHERE group_name=? AND user_name=?", group, user
        ) == 1

    def group_members(self, group):
        rows = self._read(
            "SELECT user_name FROM members WHERE group_name=? ORDER BY user_name", group
        )
        return [row["user_name"] for row in rows]

    # Messages

    def get_message(self, msg_id):
        rows = self._read("SELECT * FROM messages WHERE msg_id=?", msg_id)
        return rows[0] if rows else None

    def store_message(self, msg_id, sender, target, body, recipients):
        """Save a message and queue it for every recipient in one transaction."""
        ts = time.time()
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO messages (msg_id, sender, target, body, ts) VALUES (?,?,?,?,?)",
                (msg_id, sender, target, body, ts),
            )
            self._db.executemany(
                "INSERT INTO message_queue VALUES (?,?)",
                [(msg_id, user) for user in recipients],
            )
        return ts

    def queued_messages(self, user):
        return self._read(
            "SELECT m.* FROM messages m JOIN message_queue q ON q.msg_id = m.msg_id "
            "WHERE q.recipient=? ORDER BY m.id", user
        )

    def mark_delivered(self, msg_id, user):
        """Return False if this message was not waiting for this user."""
        return self._write(
            "DELETE FROM message_queue WHERE msg_id=? AND recipient=?", msg_id, user
        ) == 1

    def private_history(self, user, peer, before_id, limit):
        rows = self._read(
            "SELECT * FROM messages WHERE id < ? AND "
            "((sender=? AND target=?) OR (sender=? AND target=?)) "
            "ORDER BY id DESC LIMIT ?", before_id, user, peer, peer, user, limit
        )
        return rows[::-1]

    def group_history(self, target, before_id, limit):
        rows = self._read(
            "SELECT * FROM messages WHERE id < ? AND target=? ORDER BY id DESC LIMIT ?",
            before_id, target, limit
        )
        return rows[::-1]

    # Files

    def add_file(self, xfer_id, sender, target, name, size, sha256, upload_token):
        self._write(
            "INSERT INTO files VALUES (?,?,?,?,?,?,?,0)",
            xfer_id, sender, target, name, size, sha256, upload_token
        )

    def get_file(self, xfer_id):
        rows = self._read("SELECT * FROM files WHERE xfer_id=?", xfer_id)
        return rows[0] if rows else None

    def mark_uploaded(self, xfer_id, recipient_tokens):
        """Save the finished upload; recipient_tokens maps user to download token."""
        with self._lock, self._db:
            self._db.execute("UPDATE files SET uploaded=1 WHERE xfer_id=?", (xfer_id,))
            self._db.executemany(
                "INSERT INTO file_queue VALUES (?,?,?)",
                [(xfer_id, user, token) for user, token in recipient_tokens.items()],
            )

    def queued_files(self, user):
        return self._read(
            "SELECT f.*, q.token FROM files f JOIN file_queue q ON q.xfer_id = f.xfer_id "
            "WHERE q.recipient=? ORDER BY f.rowid", user
        )

    def find_download(self, xfer_id, token):
        rows = self._read(
            "SELECT f.*, q.recipient FROM files f JOIN file_queue q ON q.xfer_id = f.xfer_id "
            "WHERE f.xfer_id=? AND q.token=?", xfer_id, token
        )
        return rows[0] if rows else None

    def mark_downloaded(self, xfer_id, user):
        """Return how many recipients still have to download the file."""
        with self._lock, self._db:
            self._db.execute(
                "DELETE FROM file_queue WHERE xfer_id=? AND recipient=?", (xfer_id, user)
            )
            row = self._db.execute(
                "SELECT COUNT(*) FROM file_queue WHERE xfer_id=?", (xfer_id,)
            ).fetchone()
            return row[0]
