"""Async SQLite persistence: command history, song history, per-guild settings."""

from __future__ import annotations

import aiosqlite
from datetime import datetime, timezone

from .config import Config


SCHEMA = """
CREATE TABLE IF NOT EXISTS command_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id    TEXT NOT NULL,
    channel_id  TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    user_name   TEXT NOT NULL,
    command     TEXT NOT NULL,
    args        TEXT,
    success     INTEGER NOT NULL DEFAULT 1,
    ts          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cmd_guild_ts ON command_history(guild_id, ts DESC);

CREATE TABLE IF NOT EXISTS song_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id        TEXT NOT NULL,
    title           TEXT NOT NULL,
    url             TEXT,
    source          TEXT,
    duration        INTEGER,
    requester_id    TEXT,
    requester_name  TEXT,
    played_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_song_guild_ts ON song_history(guild_id, played_at DESC);

CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id      TEXT PRIMARY KEY,
    dj_role_id    TEXT,
    volume        INTEGER NOT NULL DEFAULT 50,
    autoplay      INTEGER NOT NULL DEFAULT 1,
    prefix        TEXT
);

CREATE TABLE IF NOT EXISTS favorites (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT NOT NULL,
    guild_id    TEXT NOT NULL,
    title       TEXT NOT NULL,
    url         TEXT NOT NULL,
    added_at    TEXT NOT NULL,
    UNIQUE(user_id, guild_id, url)
);
"""


class Database:
    def __init__(self, config: Config) -> None:
        self.config = config
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self._conn = await aiosqlite.connect(self.config.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database not connected")
        return self._conn

    _now_seq = 0

    @staticmethod
    def _now() -> str:
        Database._now_seq += 1
        ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        return f"{ts}#{Database._now_seq:06d}"

    async def log_command(
        self,
        guild_id: str,
        channel_id: str,
        user_id: str,
        user_name: str,
        command: str,
        args: str | None,
        success: bool = True,
    ) -> None:
        await self.conn.execute(
            "INSERT INTO command_history "
            "(guild_id, channel_id, user_id, user_name, command, args, success, ts) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, channel_id, user_id, user_name, command, args, int(success), self._now()),
        )
        await self.conn.commit()

    async def log_song(
        self,
        guild_id: str,
        title: str,
        url: str | None,
        source: str,
        duration: int | None,
        requester_id: str | None,
        requester_name: str | None,
    ) -> None:
        await self.conn.execute(
            "INSERT INTO song_history "
            "(guild_id, title, url, source, duration, requester_id, requester_name, played_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, title, url, source, duration, requester_id, requester_name, self._now()),
        )
        await self.conn.commit()

    async def get_command_history(self, guild_id: str, limit: int = 25, offset: int = 0):
        async with self.conn.execute(
            "SELECT user_name, command, args, success, ts FROM command_history "
            "WHERE guild_id = ? ORDER BY ts DESC LIMIT ? OFFSET ?",
            (guild_id, limit, offset),
        ) as cur:
            return await cur.fetchall()

    async def get_song_history(self, guild_id: str, limit: int = 25, offset: int = 0):
        async with self.conn.execute(
            "SELECT title, url, source, duration, requester_name, played_at FROM song_history "
            "WHERE guild_id = ? ORDER BY played_at DESC LIMIT ? OFFSET ?",
            (guild_id, limit, offset),
        ) as cur:
            return await cur.fetchall()

    async def get_top_songs(self, guild_id: str, limit: int = 10):
        async with self.conn.execute(
            "SELECT title, COUNT(*) as plays FROM song_history "
            "WHERE guild_id = ? GROUP BY title ORDER BY plays DESC, title LIMIT ?",
            (guild_id, limit),
        ) as cur:
            return await cur.fetchall()

    async def get_settings(self, guild_id: str) -> dict:
        async with self.conn.execute(
            "SELECT dj_role_id, volume, autoplay, prefix FROM guild_settings WHERE guild_id = ?",
            (guild_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return {
                "dj_role_id": None,
                "volume": self.config.default_volume,
                "autoplay": True,
                "prefix": self.config.prefix,
            }
        dj = row["dj_role_id"]
        return {
            "dj_role_id": int(dj) if dj is not None else None,
            "volume": int(row["volume"]),
            "autoplay": bool(row["autoplay"]),
            "prefix": row["prefix"] or self.config.prefix,
        }

    async def upsert_setting(self, guild_id: str, **fields) -> None:
        allowed = {"dj_role_id", "volume", "autoplay", "prefix"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        row = {
            "guild_id": guild_id,
            "dj_role_id": None,
            "volume": self.config.default_volume,
            "autoplay": 1,
            "prefix": None,
        }
        for k, v in updates.items():
            row[k] = v
        cols = ["guild_id", "dj_role_id", "volume", "autoplay", "prefix"]
        placeholders = ",".join("?" for _ in cols)
        assignments = ", ".join(f"{c}=excluded.{c}" for c in updates.keys())
        sql = (
            f"INSERT INTO guild_settings ({','.join(cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT(guild_id) DO UPDATE SET {assignments}"
        )
        await self.conn.execute(sql, tuple(row[c] for c in cols))
        await self.conn.commit()

    async def add_favorite(self, user_id: str, guild_id: str, title: str, url: str) -> bool:
        try:
            await self.conn.execute(
                "INSERT INTO favorites (user_id, guild_id, title, url, added_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, guild_id, title, url, self._now()),
            )
            await self.conn.commit()
            return True
        except aiosqlite.IntegrityError:
            return False

    async def get_favorites(self, user_id: str, guild_id: str, limit: int = 25):
        async with self.conn.execute(
            "SELECT title, url, added_at FROM favorites WHERE user_id = ? AND guild_id = ? "
            "ORDER BY added_at DESC LIMIT ?",
            (user_id, guild_id, limit),
        ) as cur:
            return await cur.fetchall()
