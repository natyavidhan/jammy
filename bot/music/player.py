"""Per-guild music player: queue, voice playback, loop, autoplay, seeking, votes."""

from __future__ import annotations

import asyncio
import enum
import math
import random
import re
import time
from typing import TYPE_CHECKING

import discord

from ..config import Config
from ..db import Database
from .sources import TrackMeta, YTDLSource, extract_flat, search_tracks
from ..utils.embeds import error_embed, now_playing_embed

if TYPE_CHECKING:
    import discord
    from discord.abc import Connectable


class LoopMode(enum.Enum):
    OFF = "off"
    TRACK = "track"
    QUEUE = "queue"


_VIDEO_ID_RE = re.compile(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})")


class Player:
    def __init__(self, bot, guild_id: int, voice: discord.VoiceClient, config: Config, db: Database) -> None:
        self.bot = bot
        self.guild_id = guild_id
        self.voice = voice
        self.config = config
        self.db = db

        self.queue: list[TrackMeta] = []
        self.history: list[TrackMeta] = []
        self.current: TrackMeta | None = None
        self.source: YTDLSource | None = None

        self.volume: int = config.default_volume
        self.loop: LoopMode = LoopMode.OFF
        self.autoplay: bool = True

        self.skip_votes: set[int] = set()

        self.text_channel: discord.TextChannel | None = None
        self.np_message: discord.Message | None = None

        self._start_monotonic: float = 0.0
        self._pause_at: float | None = None
        self._seek_offset: float = 0.0

        self._pending: TrackMeta | None = None
        self._pending_seek: float = 0.0
        self._skipping: bool = False
        self._stopping: bool = False

        self._np_task: asyncio.Task | None = None
        self._stop_task = False

    async def load_settings(self) -> None:
        settings = await self.db.get_settings(str(self.guild_id))
        self.volume = int(settings["volume"])
        self.autoplay = bool(settings["autoplay"])

    def set_text_channel(self, channel: discord.TextChannel) -> None:
        self.text_channel = channel

    @property
    def loop_label(self) -> str:
        return {"off": "Loop: off", "track": "Loop: track", "queue": "Loop: queue"}[self.loop.value]

    @property
    def autoplay_label(self) -> str:
        return "Autoplay: on" if self.autoplay else "Autoplay: off"

    def is_paused(self) -> bool:
        if self.source is None:
            return False
        try:
            return self.voice.is_paused()
        except Exception:
            return self._pause_at is not None

    def position(self) -> float:
        if self.current is None:
            return 0.0
        if self._pause_at is not None:
            return self._seek_offset + max(0.0, self._pause_at - self._start_monotonic)
        return self._seek_offset + max(0.0, time.monotonic() - self._start_monotonic)

    def total(self) -> float | None:
        if self.source and self.source.duration:
            return float(self.source.duration)
        if self.current and self.current.duration:
            return float(self.current.duration)
        return None

    def listener_count(self) -> int:
        """Number of non-bot humans in the bot's voice channel (0 = alone).

        Uses ``guild.voice_states`` (populated by the non-privileged voice_states
        intent) so it works without the privileged SERVER MEMBERS intent.
        """
        if not self.voice or not self.voice.channel:
            return 0
        guild = self.voice.guild
        bot_id = self.bot.user.id if self.bot.user else 0
        count = 0
        for uid, state in getattr(guild, "voice_states", {}).items():
            if state.channel is None or state.channel.id != self.voice.channel.id:
                continue
            if uid == bot_id:
                continue
            member = guild.get_member(uid)
            if member is not None and member.bot:
                continue
            count += 1
        return count

    def queue_add(self, metas: list[TrackMeta], *, head: bool = False) -> None:
        if head:
            for m in reversed(metas):
                self.queue.insert(0, m)
        else:
            self.queue.extend(metas)

    async def start_playback(self) -> None:
        self._stopping = False
        if self.source is not None:
            return
        if not (self.voice and self.voice.is_connected()):
            return
        if self.queue:
            meta = self.queue.pop(0)
            await self._play_track(meta)

    async def _play_track(self, meta: TrackMeta, seek: float = 0.0) -> None:
        self.current = meta
        self._seek_offset = float(seek)
        self._start_monotonic = time.monotonic()
        self._pause_at = None
        self.skip_votes.clear()
        self.source = None

        try:
            source = await YTDLSource.from_meta(meta, self.config, volume=self.volume / 100.0, seek=seek)
        except Exception as e:
            await self._notify_error(f"Could not play **{meta.display}**: `{e}`")
            self._skipping = True
            await self._advance(None)
            return

        self.source = source
        if source.title:
            meta.title = source.title
        if source.uploader:
            meta.uploader = source.uploader
        if source.duration:
            meta.duration = source.duration
        if source.thumbnail:
            meta.thumbnail = source.thumbnail
        if source.url:
            meta.webpage_url = source.url

        try:
            if self.voice.encoder:
                self.voice.encoder.bitrate = 320
        except Exception:
            pass

        try:
            self.voice.play(source, after=self._after)
        except discord.ClientException:
            try:
                self.voice.stop()
            except Exception:
                pass
            self.voice.play(source, after=self._after)

        try:
            await self.db.log_song(
                str(self.guild_id), meta.title, meta.webpage_url, meta.source_label,
                meta.duration, str(meta.requester_id), meta.requester_name,
            )
        except Exception:
            pass

        self._ensure_np_task()
        await self._update_nowplaying()

    def _after(self, error: Exception | None) -> None:
        if error:
            try:
                self.bot.log.warning("voice after-error in guild %s: %s", self.guild_id, error)
            except Exception:
                pass
        asyncio.run_coroutine_threadsafe(self._advance(error), self.bot.loop)

    async def _advance(self, error: Exception | None) -> None:
        if self._stopping:
            return
        # If a new track is already playing (e.g. play was called right after a
        # stop/skip), a stale after-callback must not double-advance.
        if self.voice and self.voice.is_playing():
            return

        pending = self._pending
        self._pending = None
        pending_seek = self._pending_seek
        self._pending_seek = 0.0
        skipping = self._skipping
        self._skipping = False

        cur = self.current
        next_meta: TrackMeta | None = None

        if pending is not None:
            next_meta = pending
        elif self.loop == LoopMode.TRACK and not skipping and cur is not None:
            next_meta = cur
        else:
            if self.loop == LoopMode.QUEUE and not skipping and cur is not None:
                self.queue.append(cur)
            if self.queue:
                next_meta = self.queue.pop(0)
            elif self.autoplay and cur is not None:
                next_meta = await self._autoplay_pick(cur)

        if next_meta is not None:
            if cur is not None and next_meta is not cur:
                self.history.append(cur)
                self.history = self.history[-50:]
            if pending is not None:
                await self._play_track(next_meta, seek=pending_seek)
            else:
                await self._play_track(next_meta)
        else:
            if cur is not None:
                self.history.append(cur)
                self.history = self.history[-50:]
            self.current = None
            self.source = None
            await self._update_nowplaying()

    async def _autoplay_pick(self, cur: TrackMeta) -> TrackMeta | None:
        vid = self._video_id(cur)
        if vid:
            try:
                metas, _ = await extract_flat(
                    self.config,
                    f"https://www.youtube.com/watch?v={vid}&list=RD{vid}",
                    max_entries=25,
                )
            except Exception:
                metas = []
            for m in metas:
                if m.webpage_url and m.webpage_url != cur.webpage_url:
                    m.requester_id = self.bot.user.id if self.bot.user else 0
                    m.requester_name = "Autoplay"
                    m.source_label = "Autoplay"
                    return m
        try:
            results = await search_tracks(self.config, cur.display, limit=1)
        except Exception:
            results = []
        if results:
            m = results[0]
            m.requester_id = self.bot.user.id if self.bot.user else 0
            m.requester_name = "Autoplay"
            m.source_label = "Autoplay"
            return m
        return None

    @staticmethod
    def _video_id(meta: TrackMeta) -> str | None:
        if meta.webpage_url:
            m = _VIDEO_ID_RE.search(meta.webpage_url)
            if m:
                return m.group(1)
        return None

    async def skip(self) -> None:
        self.skip_votes.clear()
        self._skipping = True
        if self.source is not None:
            try:
                self.voice.stop()
            except Exception:
                pass
        else:
            await self._advance(None)

    async def play_next_track(self) -> None:
        self._skipping = True
        if self.source is not None:
            try:
                self.voice.stop()
            except Exception:
                pass
        else:
            await self._advance(None)

    async def previous(self) -> TrackMeta | None:
        if not self.history:
            return None
        prev = self.history.pop()
        self._pending = prev
        self._skipping = True
        if self.current is not None and self.current is not prev:
            self.queue.insert(0, self.current)
        if self.source is not None:
            try:
                self.voice.stop()
            except Exception:
                pass
        else:
            await self._advance(None)
        return prev

    async def seek(self, seconds: float) -> None:
        if self.current is None:
            raise RuntimeError("Nothing is playing")
        total = self.total()
        if total and seconds >= total:
            await self.skip()
            return
        seconds = max(0.0, seconds)
        self._pending = self.current
        self._pending_seek = seconds
        self._skipping = True
        if self.source is not None:
            try:
                self.voice.stop()
            except Exception:
                pass
        else:
            await self._advance(None)

    async def pause(self) -> bool:
        if self.source is None or self.is_paused():
            return False
        try:
            self.voice.pause()
        except Exception:
            return False
        self._pause_at = time.monotonic()
        await self._update_nowplaying()
        return True

    async def resume(self) -> bool:
        if self.source is None or not self.is_paused():
            return False
        try:
            self.voice.resume()
        except Exception:
            return False
        if self._pause_at is not None:
            self._start_monotonic += time.monotonic() - self._pause_at
            self._pause_at = None
        await self._update_nowplaying()
        return True

    async def set_volume(self, volume: int) -> int:
        self.volume = max(0, min(150, int(volume)))
        if self.source is not None:
            self.source.volume = self.volume / 100.0
        await self.db.upsert_setting(str(self.guild_id), volume=self.volume)
        await self._update_nowplaying()
        return self.volume

    async def set_loop(self, mode: LoopMode) -> None:
        self.loop = mode
        await self._update_nowplaying()

    async def set_autoplay(self, enabled: bool) -> bool:
        self.autoplay = bool(enabled)
        await self.db.upsert_setting(str(self.guild_id), autoplay=int(self.autoplay))
        await self._update_nowplaying()
        return self.autoplay

    def shuffle(self) -> None:
        random.shuffle(self.queue)

    async def clear(self) -> None:
        self.queue.clear()
        self.skip_votes.clear()
        await self._update_nowplaying()

    def remove(self, index: int) -> TrackMeta | None:
        if 1 <= index <= len(self.queue):
            return self.queue.pop(index - 1)
        return None

    def vote_skip(self, user_id: int) -> tuple[bool, int, int]:
        self.skip_votes.add(user_id)
        listeners = max(1, self.listener_count())
        needed = max(1, math.ceil(listeners * self.config.skip_vote_ratio))
        return len(self.skip_votes) >= needed, len(self.skip_votes), needed

    async def stop(self) -> None:
        self._stopping = True
        self.queue.clear()
        self.skip_votes.clear()
        self._pending = None
        try:
            if self.source is not None:
                self.voice.stop()
        except Exception:
            pass
        self.current = None
        self.source = None
        await self._update_nowplaying()

    def _ensure_np_task(self) -> None:
        if self._np_task is None or self._np_task.done():
            self._stop_task = False
            self._np_task = asyncio.create_task(self._np_loop())

    async def _np_loop(self) -> None:
        try:
            while not self._stop_task:
                await asyncio.sleep(10)
                if self.current and not self.is_paused() and self.voice and self.voice.is_connected():
                    await self._update_nowplaying()
        except asyncio.CancelledError:
            pass

    async def _update_nowplaying(self) -> None:
        if self.text_channel is None:
            return
        embed = now_playing_embed(self, self.config)
        try:
            if self.np_message and self.np_message.channel.id == self.text_channel.id:
                await self.np_message.edit(embed=embed)
            else:
                self.np_message = await self.text_channel.send(embed=embed)
        except (discord.HTTPException, discord.Forbidden):
            try:
                self.np_message = await self.text_channel.send(embed=embed)
            except Exception:
                pass

    async def _notify_error(self, message: str) -> None:
        if self.text_channel is None:
            return
        try:
            await self.text_channel.send(embed=error_embed(message, self.config), delete_after=15)
        except Exception:
            pass

    async def destroy(self, *, leave: bool = True) -> None:
        self._stop_task = True
        if self._np_task and not self._np_task.done():
            self._np_task.cancel()
        await self.stop()
        if leave and self.voice and self.voice.is_connected():
            try:
                await self.voice.disconnect(force=False)
            except Exception:
                pass
