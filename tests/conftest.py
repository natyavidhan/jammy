"""Shared pytest fixtures for the Jammy bot tests."""

from __future__ import annotations

import asyncio
import tempfile
import types
import warnings
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from discord import Embed

from bot.db import Database
from bot.music.player import LoopMode
from bot.music.sources import TrackMeta


# ── Config stub ──────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def config_overrides():
    return {
        "bot_token": "fake-token",
        "prefix": "!",
        "spotify_client_id": None,
        "spotify_client_secret": None,
        "spotify_refresh_token": None,
        "default_volume": 50,
        "default_prefix": "!",
        "ffmpeg_path": "ffmpeg",
        "ytdl_verbose": False,
        "embed_color": 0x1DB954,
        "embed_error_color": 0xE74C3C,
        "queue_page_size": 10,
        "history_page_size": 12,
        "skip_vote_ratio": 0.5,
        "alone_leave_seconds": 300,
        "search_result_count": 5,
    }


def make_config(**overrides) -> types.SimpleNamespace:
    """Build a lightweight config-like namespace (avoids frozen dataclass)."""
    from bot.config import Config as _RealConfig

    real = _RealConfig.__new__(_RealConfig)
    defaults = {
        "bot_token": "fake-token",
        "prefix": "!",
        "spotify_client_id": None,
        "spotify_client_secret": None,
        "spotify_refresh_token": None,
        "default_volume": 50,
        "default_prefix": "!",
        "data_dir": Path(tempfile.gettempdir()) / "jammy-test",
        "db_path": Path(tempfile.gettempdir()) / "jammy-test" / "jammy.db",
        "ffmpeg_path": "ffmpeg",
        "ytdl_verbose": False,
        "embed_color": 0x1DB954,
        "embed_error_color": 0xE74C3C,
        "queue_page_size": 10,
        "history_page_size": 12,
        "skip_vote_ratio": 0.5,
        "alone_leave_seconds": 300,
        "search_result_count": 5,
    }
    defaults.update(overrides)
    return types.SimpleNamespace(**defaults)


# ── Database ─────────────────────────────────────────────────────────────────

@pytest.fixture
async def temp_db(config_overrides):
    """An in-memory-capable Database connected to a temp file."""
    db_path = Path(tempfile.mkstemp(suffix=".db")[1])
    cfg = make_config(db_path=db_path, data_dir=db_path.parent)
    db = Database(cfg)
    await db.connect()
    try:
        yield db
    finally:
        await db.close()
        try:
            db_path.unlink(missing_ok=True)
        except Exception:
            pass


# ── TrackMeta builders ───────────────────────────────────────────────────────

@pytest.fixture
def sample_track():
    return TrackMeta(
        title="Never Gonna Give You Up",
        requester_id=123,
        requester_name="tester",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        uploader="Rick Astley",
        duration=213,
        thumbnail="https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
        source_label="YouTube",
    )


@pytest.fixture
def sample_tracks():
    return [
        TrackMeta(title=f"Track {i:02d}", requester_id=123, requester_name="tester",
                  duration=200 + i, webpage_url=f"https://youtu.be/id{i:02d}")
        for i in range(20)
    ]


# ── Stub Player for embed / UI tests ─────────────────────────────────────────

class StubVoice:
    def is_paused(self): return False
    def is_connected(self): return True

class StubSource:
    duration = 213

@pytest.fixture
def stub_player_data():
    """Return (player, channel_mock, voice_mock)."""
    player = types.SimpleNamespace(
        current=None,
        queue=[],
        volume=50,
        loop=LoopMode.OFF,
        autoplay=True,
        voice=StubVoice(),
        source=StubSource(),
        loop_label="Loop: off",
        autoplay_label="Autoplay: on",
        position=lambda: 45.0,
        total=lambda: 213.0,
        is_paused=lambda: False,
        listener_count=lambda: 1,
    )
    return player
