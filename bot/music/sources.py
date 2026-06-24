"""yt-dlp audio source extraction and streaming FFmpeg sources.

Quality strategy: extract `bestaudio/best`, decode to signed 16-bit 48 kHz
stereo PCM via ffmpeg, and let discord.py's opus encoder transmit. The encoder
bitrate is raised to 320 kbps by the player for near-transparent quality while
keeping PCMVolumeTransformer-based volume control and seeking support.
"""

from __future__ import annotations

import asyncio
import re
import shlex
from dataclasses import dataclass, field
from typing import Any

import yt_dlp
from discord import FFmpegPCMAudio, PCMVolumeTransformer

from ..config import Config


YOUTUBE_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?(?:youtube\.com/(?:watch\?v=|playlist\?list=|channel/|c/|@[\w.\-]+"
    r"|user/[\w.\-]+)|youtu\.be/)",
    re.IGNORECASE,
)


@dataclass
class TrackMeta:
    """Lightweight queue entry. Either a direct webpage_url or a search query."""
    title: str
    requester_id: int
    requester_name: str
    webpage_url: str | None = None
    query: str | None = None
    artist: str | None = None
    uploader: str | None = None
    duration: int | None = None
    thumbnail: str | None = None
    source_label: str = "YouTube"
    spotify_url: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def display(self) -> str:
        if self.artist and self.artist.lower() not in self.title.lower():
            return f"{self.artist} - {self.title}"
        return self.title

    @property
    def resolve_key(self) -> str:
        return self.webpage_url or f"ytsearch1:{self.query}"


def stream_ytdl_opts(config: Config) -> dict:
    return {
        "format": "bestaudio/best",
        "noplaylist": True,
        "default_search": "auto",
        "quiet": not config.ytdl_verbose,
        "no_warnings": not config.ytdl_verbose,
        "source_address": "0.0.0.0",
        "extractaudio": True,
        "socket_timeout": 30,
        "retries": 2,
        "geo_bypass": True,
    }


def flat_ytdl_opts(config: Config) -> dict:
    return {
        "extract_flat": "in_playlist",
        "quiet": not config.ytdl_verbose,
        "no_warnings": not config.ytdl_verbose,
        "skip_download": True,
        "geo_bypass": True,
        "socket_timeout": 30,
    }


def _sync_extract(config: Config, opts: dict, query: str, *, download: bool = False) -> dict:
    with yt_dlp.YoutubeDL({**opts}) as ytdl:
        return ytdl.extract_info(query, download=download)


class YTDLSource(PCMVolumeTransformer):
    """A playable PCM audio source with attached metadata."""

    def __init__(self, source: FFmpegPCMAudio, *, data: dict, volume: float, seek: float, meta: TrackMeta) -> None:
        super().__init__(source, volume)
        self.data = data
        self.meta = meta
        self.title: str = data.get("title") or meta.title
        self.uploader: str = data.get("uploader") or data.get("channel") or meta.uploader or ""
        self.url: str = data.get("webpage_url") or data.get("original_url") or meta.webpage_url or ""
        self.duration: int | None = data.get("duration")
        self.thumbnail: str | None = data.get("thumbnail")
        self.stream_url: str | None = data.get("url")
        self.seek: float = seek

    @classmethod
    def _build(cls, config: Config, data: dict, meta: TrackMeta, *, volume: float, seek: float = 0.0) -> "YTDLSource":
        stream_url = data.get("url")
        if not stream_url:
            raise RuntimeError("yt-dlp returned no stream URL")

        before = [
            "-reconnect", "1",
            "-reconnect_streamed", "1",
            "-reconnect_delay_max", "5",
            "-nostdin",
        ]
        headers = data.get("http_headers") or {}
        header_lines = []
        ua = headers.get("User-Agent")
        if ua:
            header_lines.append(f"User-Agent: {ua}")
        referer = headers.get("Referer")
        if referer:
            header_lines.append(f"Referer: {referer}")
        if header_lines:
            before += ["-headers", "\r\n".join(header_lines) + "\r\n"]
        if seek > 0:
            before += ["-ss", f"{seek:.2f}"]

        options = "-vn"

        ffmpeg_source = FFmpegPCMAudio(
            stream_url,
            before_options=shlex.join(before),
            options=options,
            executable=config.ffmpeg_path,
        )
        return cls(ffmpeg_source, data=data, volume=volume, seek=seek, meta=meta)

    @classmethod
    async def from_meta(cls, meta: TrackMeta, config: Config, *, volume: float, seek: float = 0.0) -> "YTDLSource":
        opts = stream_ytdl_opts(config)
        key = meta.resolve_key
        data = await asyncio.to_thread(_sync_extract, config, opts, key, download=False)
        if data and "entries" in data:
            entries = [e for e in data["entries"] if e]
            if not entries:
                raise RuntimeError("No results found")
            data = entries[0]
        if not data:
            raise RuntimeError("yt-dlp returned no data")
        if meta.title and not data.get("title"):
            data["title"] = meta.title
        return cls._build(config, data, meta, volume=volume, seek=seek)


def _entry_to_meta(entry: dict, requester_id: int, requester_name: str, label: str) -> TrackMeta:
    webpage = entry.get("url") or entry.get("webpage_url")
    title = entry.get("title") or entry.get("fulltitle") or "Unknown title"
    if not webpage and entry.get("id") and label == "YouTube":
        webpage = f"https://www.youtube.com/watch?v={entry['id']}"
    return TrackMeta(
        title=title,
        requester_id=requester_id,
        requester_name=requester_name,
        webpage_url=webpage,
        uploader=entry.get("uploader") or entry.get("channel") or entry.get("uploader_id"),
        duration=entry.get("duration"),
        thumbnail=entry.get("thumbnails", [{}])[-1].get("url") if entry.get("thumbnails") else entry.get("thumbnail"),
        source_label=label,
    )


async def extract_flat(config: Config, query: str, *, max_entries: int = 200) -> tuple[list[TrackMeta], str]:
    """Extract a YouTube playlist / channel / mix as a list of TrackMeta (lazy)."""
    opts = flat_ytdl_opts(config)
    data = await asyncio.to_thread(_sync_extract, config, opts, query, download=False)
    if not data:
        return [], "Unknown"
    label = data.get("extractor_key", "YouTube")
    entries = data.get("entries") or []
    metas: list[TrackMeta] = []
    for entry in entries:
        if entry is None:
            continue
        if entry.get("_type") in {"playlist", "url"} and "entries" in entry:
            for sub in entry["entries"] or []:
                if sub is not None:
                    metas.append(_entry_to_meta(sub, 0, "", label))
        else:
            metas.append(_entry_to_meta(entry, 0, "", label))
        if len(metas) >= max_entries:
            break
    title = data.get("title") or label
    return metas, title


async def search_tracks(config: Config, query: str, *, limit: int = 5) -> list[TrackMeta]:
    """Return up to `limit` search results as TrackMeta (lazy, webpage_url set)."""
    opts = flat_ytdl_opts(config)
    opts["noplaylist"] = True
    data = await asyncio.to_thread(_sync_extract, config, opts, f"ytsearch{limit}:{query}", download=False)
    entries = (data or {}).get("entries") or []
    return [
        _entry_to_meta(e, 0, "", "YouTube")
        for e in entries
        if e
    ]


def is_youtube(text: str) -> bool:
    return bool(YOUTUBE_RE.search(text))
