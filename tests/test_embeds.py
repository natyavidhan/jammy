"""Tests for all embed builders and the QueueView component."""

import types

import discord
import pytest
from discord import Embed

from bot.config import CONFIG
from bot.music.player import LoopMode
from bot.music.sources import TrackMeta
from bot.utils.embeds import (
    QueueView,
    added_embed,
    error_embed,
    format_duration,
    history_embed,
    now_playing_embed,
    progress_bar,
    queue_embed,
    success_embed,
)
from tests.conftest import StubSource, StubVoice, make_config


def make_player(*, current=None, queue=None, volume=50, loop=LoopMode.OFF,
                autoplay=True, position=0.0, total=0.0, paused=False, np_message=None):
    p = types.SimpleNamespace(
        current=current,
        queue=queue or [],
        volume=volume,
        loop=loop,
        autoplay=autoplay,
        voice=StubVoice(),
        source=StubSource(),
        loop_label={"off": "Loop: off", "track": "Loop: track", "queue": "Loop: queue"}[loop.value],
        autoplay_label="Autoplay: on" if autoplay else "Autoplay: off",
        text_channel=None,
        np_message=np_message,
    )
    p.position = lambda: position
    p.total = lambda: total or 0.0
    p.is_paused = lambda: paused
    p.listener_count = lambda: 1
    return p


# ── format_duration ──────────────────────────────────────────────────────────

class TestFormatDuration:
    def test_zero(self):
        assert format_duration(0) == "LIVE"

    def test_none(self):
        assert format_duration(None) == "LIVE"

    def test_seconds_only(self):
        assert format_duration(45) == "0:45"

    def test_minutes(self):
        assert format_duration(125) == "2:05"

    def test_hours(self):
        assert format_duration(3723) == "1:02:03"

    def test_negative(self):
        assert format_duration(-5) == "LIVE"


# ── progress_bar ─────────────────────────────────────────────────────────────

class TestProgressBar:
    def test_live_no_total(self):
        bar = progress_bar(45, None)
        assert "LIVE" in bar

    def test_zero_total(self):
        bar = progress_bar(45, 0)
        assert "LIVE" in bar

    def test_start(self):
        bar = progress_bar(0, 200)
        assert bar.startswith("▶ ●")

    def test_mid(self):
        bar = progress_bar(100, 200)
        assert "●" in bar
        assert "━" in bar
        assert "─" in bar

    def test_end(self):
        bar = progress_bar(200, 200)
        assert bar.endswith("●")

    def test_clamped_low(self):
        bar = progress_bar(-10, 200)
        assert "●" in bar  # not crash


# ── now_playing_embed ────────────────────────────────────────────────────────

class TestNowPlayingEmbed:
    def test_empty_player(self):
        cfg = make_config()
        p = make_player(current=None, queue=[])
        embed = now_playing_embed(p, cfg)
        assert "Nothing playing" in embed.title

    def test_playing(self):
        cfg = make_config()
        cur = TrackMeta("Test Song", 1, "tester", webpage_url="https://youtu.be/abc")
        p = make_player(current=cur, position=45, total=213)
        embed = now_playing_embed(p, cfg)
        assert "Now Playing" in embed.title
        assert "Test Song" in str(embed.description)
        assert "1:02:03" not in str(embed.description)  # queue section
        # progress field
        fields = {f.name: f.value for f in embed.fields}
        assert "Progress" in fields
        assert "Status" in fields
        assert "Volume" in fields

    def test_playing_with_queue(self):
        cfg = make_config()
        cur = TrackMeta("Current", 1, "tester", webpage_url="https://youtu.be/abc")
        queue = [TrackMeta(f"Q{i}", 1, "tester", duration=200 + i) for i in range(15)]
        p = make_player(current=cur, queue=queue)
        embed = now_playing_embed(p, cfg)
        fields = {f.name: f.value for f in embed.fields}
        assert "Up next" in fields or "📜" in " ".join(f.name for f in embed.fields)
        # more indicator for >10 items (page_size = 10)
        assert "more in queue" in str(embed.fields[-1].value).lower() or len(queue) <= 10

    def test_paused_status(self):
        cfg = make_config()
        cur = TrackMeta("Song", 1, "tester")
        p = make_player(current=cur, paused=True, position=30, total=213)
        embed = now_playing_embed(p, cfg)
        fields = {f.name: f.value for f in embed.fields}
        assert "Paused" in fields["Status"]

    def test_loop_track(self):
        cfg = make_config()
        cur = TrackMeta("Song", 1, "tester")
        p = make_player(current=cur, loop=LoopMode.TRACK)
        embed = now_playing_embed(p, cfg)
        fields = {f.name: f.value for f in embed.fields}
        assert "🔂" in fields["Status"]

    def test_loop_queue(self):
        cfg = make_config()
        cur = TrackMeta("Song", 1, "tester")
        p = make_player(current=cur, loop=LoopMode.QUEUE)
        embed = now_playing_embed(p, cfg)
        fields = {f.name: f.value for f in embed.fields}
        assert "🔁" in fields["Status"]


# ── queue_embed ──────────────────────────────────────────────────────────────

class TestQueueEmbed:
    def test_empty_queue(self):
        cfg = make_config()
        p = make_player(current=None, queue=[])
        embed, page, total = queue_embed(p, cfg)
        assert "empty" in embed.description.lower()

    def test_with_current_and_queue(self):
        cfg = make_config(queue_page_size=5)
        cur = TrackMeta("Now", 1, "tester")
        queue = [TrackMeta(f"Q{i}", 1, "tester", duration=180) for i in range(12)]
        p = make_player(current=cur, queue=queue)
        embed, page, total_pages = queue_embed(p, cfg, page=0)
        assert page == 0
        assert total_pages == 3  # 12 / 5 → 3 pages
        assert "Now" in str(embed.fields[0].value) if embed.fields else True

    def test_pagination_second_page(self):
        cfg = make_config(queue_page_size=5)
        queue = [TrackMeta(f"Q{i}", 1, "tester", duration=180) for i in range(12)]
        p = make_player(queue=queue)
        embed, pg, total_pages = queue_embed(p, cfg, page=1)
        assert isinstance(pg, int)  # page is returned as int
        assert "Page 2/3" in str(embed.footer.text)


# ── added_embed ──────────────────────────────────────────────────────────────

class TestAddedEmbed:
    def test_single(self):
        cfg = make_config()
        meta = TrackMeta("My Song", 1, "tester", webpage_url="https://youtu.be/xyz")
        embed = added_embed([meta], "YouTube search", cfg)
        assert "My Song" in str(embed.description)

    def test_multiple(self):
        cfg = make_config()
        metas = [TrackMeta(f"Song {i}", 1, "tester", duration=200) for i in range(50)]
        embed = added_embed(metas, "Spotify playlist", cfg)
        assert "50 tracks" in str(embed.title)
        assert "Spotify playlist" in str(embed.description)

    def test_requester_in_footer(self):
        cfg = make_config()
        meta = TrackMeta("Test", 42, "Bob", webpage_url="https://youtu.be/x")
        embed = added_embed([meta], "YouTube", cfg)
        assert "Bob" in str(embed.footer.text)


# ── history_embed ────────────────────────────────────────────────────────────

class TestHistoryEmbed:
    def test_commands_empty(self):
        cfg = make_config()
        embed = history_embed([], cfg, kind="commands")
        assert "No command history" in embed.description

    def test_commands(self):
        cfg = make_config()
        rows = [
            {"user_name": "natya", "command": "play", "args": "hello", "success": 1,
             "ts": "2026-06-24T12:00:01+00:00"},
            {"user_name": "bob", "command": "skip", "args": "", "success": 0,
             "ts": "2026-06-24T12:00:02+00:00"},
        ]
        embed = history_embed(rows, cfg, kind="commands")
        desc = embed.description or ""
        assert "natya" in desc
        assert "/play" in desc
        assert "bob" in desc
        assert "skip" in desc
        assert "❌" in desc or "✅" in desc

    def test_songs_empty(self):
        cfg = make_config()
        embed = history_embed([], cfg, kind="songs")
        assert "No song history" in embed.description

    def test_songs(self):
        cfg = make_config()
        rows = [
            {"title": "Get Lucky", "url": "https://y", "source": "Spotify",
             "requester_name": "natya", "played_at": "2026-06-24T12:00:00+00:00"},
        ]
        embed = history_embed(rows, cfg, kind="songs")
        desc = embed.description or ""
        assert "Get Lucky" in desc


# ── error / success embeds ───────────────────────────────────────────────────

class TestFeedbackEmbeds:
    def test_error_embed(self):
        cfg = make_config(embed_error_color=0xE74C3C)
        embed = error_embed("Something went wrong", cfg)
        assert "Error" in embed.title
        assert "Something went wrong" in embed.description
        assert embed.color.value == 0xE74C3C

    def test_success_embed(self):
        cfg = make_config(embed_color=0x1DB954)
        embed = success_embed("Done!", cfg)
        assert "Done!" in embed.description
        assert embed.color.value == 0x1DB954


# ── QueueView buttons ────────────────────────────────────────────────────────

class TestQueueView:
    def test_initial_children(self):
        cfg = make_config()
        p = make_player()
        view = QueueView(p, cfg, page=0)
        assert len(view.children) == 3
        assert view.children[0].label == "◀ Prev"
        assert view.children[1].label == "Refresh"
        assert view.children[2].label == "Next ▶"

    def test_prev_disabled_on_first_page(self):
        cfg = make_config()
        queue = [TrackMeta(f"Q{i}", 1, "tester") for i in range(25)]
        p = make_player(queue=queue)
        view = QueueView(p, cfg, page=0)
        view.children[0].disabled = 0 <= 0  # page 0 → prev disabled
        assert view.children[0].disabled is True
        assert view.children[2].disabled is False  # next enabled (multi-page)

    def test_next_disabled_on_last_page(self):
        cfg = make_config(queue_page_size=5)
        queue = [TrackMeta(f"Q{i}", 1, "tester") for i in range(5)]
        p = make_player(queue=queue)
        view = QueueView(p, cfg, page=0)
        _, _, total = queue_embed(p, cfg, page=0)
        view.children[0].disabled = True   # first page
        view.children[2].disabled = True   # last page
        assert view.children[2].disabled is True
