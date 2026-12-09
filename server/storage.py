"""SQLite persistence for users, login tokens, groups and messages.

Every write runs in autocommit mode with ``synchronous=FULL``, so once a call
returns the row is on disk. The server only acknowledges a message after
``store_message`` returns, which is what makes an ACK a delivery promise.
"""

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username    TEXT PRIMARY KEY,
    pw_salt     BLOB NOT NULL,
    pw_hash     BLOB NOT NULL,
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS tokens (
    token       TEXT PRIMARY KEY,
    username    TEXT NOT NULL REFERENCES users(username),
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS groups (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    created_by  TEXT NOT NULL REFERENCES users(username),
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS group_members (
    group_id    INTEGER NOT NULL REFERENCES groups(id),
    username    TEXT NOT NULL REFERENCES users(username),
    PRIMARY KEY (group_id, username)
);

CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    cid         TEXT NOT NULL,
    sender      TEXT NOT NULL REFERENCES users(username),
    to_user     TEXT REFERENCES users(username),
    to_group    INTEGER REFERENCES groups(id),
    body        TEXT NOT NULL,
    ts          INTEGER NOT NULL,
    UNIQUE (sender, cid)
);

CREATE INDEX IF NOT EXISTS messages_by_recipient ON messages(to_user, id);
CREATE INDEX IF NOT EXISTS messages_by_group ON messages(to_group, id);
CREATE INDEX IF NOT EXISTS messages_by_sender ON messages(sender, id);
"""


@dataclass(frozen=True)
class Message:
    id: int
    cid: str
    sender: str
    to: str  # "u:<username>" for a direct message, "g:<group id>" for a group
    body: str
    ts: int  # server receive time, milliseconds since the epoch

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "cid": self.cid,
            "from": self.sender,
            "to": self.to,
            "ts": self.ts,
            "body": self.body,
        }


@dataclass(frozen=True)
class Group:
    id: int
    name: str
    created_by: str
    members: tuple[str, ...]

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "created_by": self.created_by,
            "members": list(self.members),
        }


class Storage:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # Users and tokens

    def create_user(self, username: str, salt: bytes, pw_hash: bytes) -> bool:
        try:
            self.db.execute(
                "INSERT INTO users (username, pw_salt, pw_hash, created_at) VALUES (?, ?, ?, ?)",
                (username, salt, pw_hash, time.time()),
            )
        except sqlite3.IntegrityError:
            return False
        return True

    def credentials(self, username: str) -> tuple[bytes, bytes] | None:
        row = self.db.execute(
            "SELECT pw_salt, pw_hash FROM users WHERE username = ?", (username,)
        ).fetchone()
        return (row["pw_salt"], row["pw_hash"]) if row else None

    def user_exists(self, username: str) -> bool:
        return self.db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone() is not None

    def usernames(self) -> list[str]:
        return [r["username"] for r in self.db.execute("SELECT username FROM users ORDER BY username")]

    def save_token(self, token: str, username: str) -> None:
        self.db.execute(
            "INSERT INTO tokens (token, username, created_at) VALUES (?, ?, ?)",
            (token, username, time.time()),
        )

    def user_for_token(self, token: str) -> str | None:
        row = self.db.execute("SELECT username FROM tokens WHERE token = ?", (token,)).fetchone()
        return row["username"] if row else None

    def delete_token(self, token: str) -> None:
        self.db.execute("DELETE FROM tokens WHERE token = ?", (token,))

    # Groups

    def create_group(self, name: str, creator: str, members: list[str]) -> Group:
        everyone = sorted(set(members) | {creator})
        with self.db:
            self.db.execute("BEGIN")
            cur = self.db.execute(
                "INSERT INTO groups (name, created_by, created_at) VALUES (?, ?, ?)",
                (name, creator, time.time()),
            )
            group_id = cur.lastrowid
            self.db.executemany(
                "INSERT INTO group_members (group_id, username) VALUES (?, ?)",
                [(group_id, user) for user in everyone],
            )
        return Group(group_id, name, creator, tuple(everyone))

    def group(self, group_id: int) -> Group | None:
        row = self.db.execute("SELECT * FROM groups WHERE id = ?", (group_id,)).fetchone()
        if row is None:
            return None
        return Group(row["id"], row["name"], row["created_by"], tuple(self.group_members(group_id)))

    def group_members(self, group_id: int) -> list[str]:
        rows = self.db.execute(
            "SELECT username FROM group_members WHERE group_id = ? ORDER BY username", (group_id,)
        )
        return [r["username"] for r in rows]

    def groups_of(self, username: str) -> list[Group]:
        rows = self.db.execute(
            """SELECT g.* FROM groups g
               JOIN group_members m ON m.group_id = g.id
               WHERE m.username = ? ORDER BY g.id""",
            (username,),
        ).fetchall()
        return [Group(r["id"], r["name"], r["created_by"], tuple(self.group_members(r["id"]))) for r in rows]

    # Messages

    def store_message(self, cid: str, sender: str, to: str, body: str) -> tuple[Message, bool]:
        """Insert a message once per (sender, cid).

        Returns the stored message and whether it is new. A retransmission of a
        message the server already has returns the original row unchanged.
        """
        to_user, to_group = _split_target(to)
        ts = int(time.time() * 1000)
        cur = self.db.execute(
            """INSERT OR IGNORE INTO messages (cid, sender, to_user, to_group, body, ts)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (cid, sender, to_user, to_group, body, ts),
        )
        if cur.rowcount == 1:
            return Message(cur.lastrowid, cid, sender, to, body, ts), True
        row = self.db.execute(
            "SELECT * FROM messages WHERE sender = ? AND cid = ?", (sender, cid)
        ).fetchone()
        return _to_message(row), False

    def messages_since(self, username: str, since: int, limit: int | None = None) -> list[Message]:
        """Every message `username` may see with an id greater than `since`, oldest first."""
        sql = """SELECT * FROM messages
                 WHERE id > :since AND (
                     sender = :user
                     OR to_user = :user
                     OR to_group IN (SELECT group_id FROM group_members WHERE username = :user)
                 )
                 ORDER BY id"""
        params = {"since": since, "user": username}
        if limit is not None:
            sql += " LIMIT :limit"
            params["limit"] = limit
        return [_to_message(r) for r in self.db.execute(sql, params)]

    def count(self, table: str) -> int:
        if table not in {"users", "messages", "groups"}:
            raise ValueError(table)
        return self.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _split_target(to: str) -> tuple[str | None, int | None]:
    kind, _, ref = to.partition(":")
    if kind == "u":
        return ref, None
    if kind == "g":
        return None, int(ref)
    raise ValueError(f"bad target {to!r}")


def _to_message(row: sqlite3.Row) -> Message:
    to = f"u:{row['to_user']}" if row["to_user"] is not None else f"g:{row['to_group']}"
    return Message(row["id"], row["cid"], row["sender"], to, row["body"], row["ts"])
