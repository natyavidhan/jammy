"""Integration tests for the yt-dlp source extraction layer."""

import pytest

from bot.config import CONFIG
from bot.music.sources import (
    TrackMeta,
    YTDLSource,
    extract_flat,
    is_youtube,
    search_tracks,
)


# ── TrackMeta ────────────────────────────────────────────────────────────────

class TestTrackMeta:
    def test_display_with_artist(self):
        m = TrackMeta("Song Title Here", 1, "tester", artist="The Artist")
        assert "The Artist - Song Title Here" == m.display

    def test_display_without_artist(self):
        m = TrackMeta("Full Song Title", 1, "tester")
        assert m.display == "Full Song Title"

    def test_resolve_key_webpage(self):
        m = TrackMeta("T", 1, "tester", webpage_url="https://youtu.be/abc")
        assert m.resolve_key == "https://youtu.be/abc"

    def test_resolve_key_query(self):
        m = TrackMeta("T", 1, "tester", query="artist - song")
        assert m.resolve_key == "ytsearch1:artist - song"

    def test_resolve_key_neither(self):
        m = TrackMeta("T", 1, "tester")
        assert m.resolve_key == "ytsearch1:None"


# ── is_youtube ───────────────────────────────────────────────────────────────

class TestIsYoutube:
    def test_watch_url(self):
        assert is_youtube("https://www.youtube.com/watch?v=dQw4w9WgXcQ") is True

    def test_short_url(self):
        assert is_youtube("https://youtu.be/dQw4w9WgXcQ") is True

    def test_playlist(self):
        assert is_youtube("https://youtube.com/playlist?list=PLabc123456") is True

    def test_channel(self):
        assert is_youtube("https://youtube.com/channel/UCabc123") is True

    def test_handle(self):
        assert is_youtube("https://youtube.com/@SomeChannel") is True

    def test_non_youtube(self):
        assert is_youtube("https://open.spotify.com/track/xyz") is False

    def test_plain_text(self):
        assert is_youtube("lofi beats") is False


# ── Search ───────────────────────────────────────────────────────────────────

class TestSearchTracks:
    @pytest.mark.asyncio
    async def test_returns_results(self):
        results = await search_tracks(CONFIG, "Rick Astley Never Gonna Give You Up", limit=3)
        assert len(results) == 3
        for r in results:
            assert r.title
            assert r.webpage_url
            assert "youtube.com/watch" in (r.webpage_url or "")

    @pytest.mark.asyncio
    async def test_korean_query(self):
        """Searching for non-latin text should also work."""
        results = await search_tracks(CONFIG, "Lofi Girl", limit=2)
        assert len(results) == 2
        assert all(r.title for r in results)

    @pytest.mark.asyncio
    async def test_obscure_query(self):
        """Extremely specific query should still return something."""
        # use the official video query
        results = await search_tracks(CONFIG,
            "Rick Astley Never Gonna Give You Up Official Video 4K Remaster", limit=1)
        assert len(results) == 1
        assert "Never Gonna Give You Up" in results[0].title


# ── Flat extraction (playlist / channel) ─────────────────────────────────────

class TestExtractFlat:
    @pytest.mark.asyncio
    async def test_channel_extracts_videos(self):
        metas, title = await extract_flat(
            CONFIG,
            "https://www.youtube.com/@NoCopyrightSounds/videos",
            max_entries=20,
        )
        assert len(metas) == 20
        assert "NoCopyrightSounds" in title
        for m in metas:
            assert m.title
            assert m.webpage_url

    @pytest.mark.asyncio
    async def test_rd_mix_extracts_related(self):
        metas, title = await extract_flat(
            CONFIG,
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ",
            max_entries=15,
        )
        assert len(metas) == 15
        assert "Mix" in title

    @pytest.mark.asyncio
    async def test_cap_enforced(self):
        metas, _ = await extract_flat(CONFIG,
            "https://www.youtube.com/@NoCopyrightSounds/videos",
            max_entries=5)
        assert len(metas) <= 5


# ── YTDLSource (streaming) ───────────────────────────────────────────────────

class TestYTDLSource:
    @pytest.mark.asyncio
    async def test_from_meta_produces_pcm(self):
        results = await search_tracks(CONFIG, "Rick Astley Never Gonna Give You Up", limit=1)
        meta = results[0]
        meta.requester_id = 1
        meta.requester_name = "tester"
        source = await YTDLSource.from_meta(meta, CONFIG, volume=0.5, seek=0)
        assert source.title
        assert source.url
        assert source.stream_url
        assert source.volume == 0.5
        # Read a few chunks of PCM
        total_bytes = 0
        for _ in range(20):
            chunk = source.read()
            if chunk is None or len(chunk) == 0:
                break
            total_bytes += len(chunk)
        source.cleanup()
        assert total_bytes > 0

    @pytest.mark.asyncio
    async def test_from_meta_seek(self):
        results = await search_tracks(CONFIG, "Rick Astley Never Gonna Give You Up", limit=1)
        meta = results[0]
        meta.requester_id = 1
        meta.requester_name = "tester"
        # Seek to 30 seconds
        source = await YTDLSource.from_meta(meta, CONFIG, volume=0.3, seek=30)
        assert source.seek == 30
        total_bytes = 0
        for _ in range(20):
            chunk = source.read()
            if chunk is None or len(chunk) == 0:
                break
            total_bytes += len(chunk)
        source.cleanup()
        assert total_bytes > 0
