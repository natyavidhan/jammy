"""Input resolution: turn any user input into a list of queue TrackMeta."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..config import Config
from .sources import (
    TrackMeta,
    _entry_to_meta,
    extract_flat,
    is_youtube,
    search_tracks,
)
from .spotify import SpotifyClient, SpotifyError


YOUTUBE_PLAYLIST_RE = re.compile(r"[?&]list=([A-Za-z0-9_-]+)", re.IGNORECASE)
YOUTUBE_CHANNEL_RE = re.compile(
    r"youtube\.com/(?:channel/|c/|user/|@[\w.\-]+)(?:/videos|/featured)?/?$",
    re.IGNORECASE,
)
YOUTUBE_VIDEO_RE = re.compile(r"(?:watch\?v=|youtu\.be/)([A-Za-z0-9_-]{11})", re.IGNORECASE)
URL_RE = re.compile(r"https?://\S+")


@dataclass
class ResolveResult:
    metas: list[TrackMeta]
    label: str
    kind: str  # "single" | "playlist" | "album" | "artist" | "channel" | "search" | "discography"
    cover_url: str | None = None

    @property
    def is_multi(self) -> bool:
        return len(self.metas) > 1


class Resolver:
    def __init__(self, config: Config, spotify: SpotifyClient) -> None:
        self.config = config
        self.spotify = spotify

    def _spotify_refs_to_metas(self, refs, requester_id: int, requester_name: str) -> list[TrackMeta]:
        return [
            TrackMeta(
                title=ref.title,
                artist=ref.artist,
                duration=ref.duration,
                query=ref.query,
                spotify_url=ref.spotify_url,
                source_label="Spotify",
                requester_id=requester_id,
                requester_name=requester_name,
            )
            for ref in refs
        ]

    async def resolve(self, query: str, requester_id: int, requester_name: int) -> ResolveResult:
        query = query.strip()
        if not query:
            raise ValueError("Empty query")

        # Spotify link
        if self.spotify.available and self.spotify.parse_url(query):
            try:
                refs, label = self.spotify.resolve_to_queries(query, max_discography=150)
            except SpotifyError as e:
                raise RuntimeError(f"Spotify error: {e}") from e
            if not refs:
                raise RuntimeError("Spotify source had no playable tracks")
            metas = self._spotify_refs_to_metas(refs, requester_id, requester_name)
            kind = "discography" if label.startswith("Spotify artist") else (
                "single" if len(metas) == 1 else "playlist"
            )
            if label.startswith("Spotify track"):
                kind = "single"
            elif label.startswith("Spotify album"):
                kind = "album"
            return ResolveResult(metas=metas, label=label, kind=kind)

        if self.spotify.parse_url(query) and not self.spotify.available:
            raise RuntimeError("Spotify link detected but Spotify credentials are not configured")

        # YouTube
        if is_youtube(query) or "youtu.be" in query.lower():
            return await self._resolve_youtube(query, requester_id, requester_name)

        # YouTube channel handle without full URL (e.g. "@name")
        if query.startswith("@") and is_youtube(f"https://youtube.com/{query}"):
            return await self._resolve_youtube(f"https://youtube.com/{query}/videos", requester_id, requester_name)

        # Plain text -> search, pick top result
        results = await search_tracks(self.config, query, limit=1)
        if not results:
            raise RuntimeError(f"No results found for: {query}")
        meta = results[0]
        meta.requester_id = requester_id
        meta.requester_name = requester_name
        meta.query = query
        return ResolveResult(metas=[meta], label="YouTube search", kind="search")

    async def _resolve_youtube(self, url: str, requester_id: int, requester_name: str) -> ResolveResult:
        if YOUTUBE_PLAYLIST_RE.search(url) and not YOUTUBE_VIDEO_RE.search(url):
            metas, title = await extract_flat(self.config, url, max_entries=300)
            for m in metas:
                m.requester_id = requester_id
                m.requester_name = requester_name
            return ResolveResult(metas=metas, label=f"YouTube playlist: {title}", kind="playlist")

        if YOUTUBE_CHANNEL_RE.search(url) or ("/@" in url and "watch" not in url and "list" not in url):
            metas, title = await extract_flat(self.config, url, max_entries=200)
            for m in metas:
                m.requester_id = requester_id
                m.requester_name = requester_name
            return ResolveResult(metas=metas, label=f"YouTube channel: {title}", kind="channel")

        # Single video (possibly with &list= param) -> quick metadata
        opts = {
            "extract_flat": "in_playlist",
            "quiet": not self.config.ytdl_verbose,
            "no_warnings": not self.config.ytdl_verbose,
            "skip_download": True,
            "geo_bypass": True,
            "socket_timeout": 30,
            "noplaylist": True,
        }
        import asyncio
        import yt_dlp
        def _do():
            with yt_dlp.YoutubeDL(dict(opts)) as y:
                return y.extract_info(url, download=False)
        data = await asyncio.to_thread(_do)
        if not data:
            raise RuntimeError("Could not fetch video info")
        meta = _entry_to_meta(data, requester_id, requester_name, "YouTube")
        return ResolveResult(metas=[meta], label="YouTube", kind="single", cover_url=meta.thumbnail)

    async def resolve_artist(self, name: str, requester_id: int, requester_name: str) -> ResolveResult:
        if not self.spotify.available:
            raise RuntimeError("Spotify credentials are not configured (needed for artist discography)")
        result = self.spotify.resolve_artist_by_name(name, max_discography=150)
        if not result:
            raise RuntimeError(f"No Spotify artist found for: {name}")
        refs, label = result
        metas = self._spotify_refs_to_metas(refs, requester_id, requester_name)
        return ResolveResult(metas=metas, label=label, kind="discography")
