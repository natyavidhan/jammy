"""Tests for the per-guild Player: queue logic, loop, autoplay, seeking, pause/resume math, votes."""

import math
import random
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot.config import CONFIG
from bot.db import Database
from bot.music.player import LoopMode, Player
from bot.music.sources import TrackMeta
from tests.conftest import make_config


# ── Helpers ──────────────────────────────────────────────────────────────────

def make_bot_mock():
    bot = MagicMock()
    bot.user = MagicMock(id=9999)
    bot.loop = None  # will be set by asyncio.get_running_loop if needed
    return bot


def make_voice_mock(playing=False, paused=False, connected=True):
    vc = MagicMock()
    vc.is_playing.return_value = playing
    vc.is_paused.return_value = paused
    vc.is_connected.return_value = connected
    vc.encoder = MagicMock()
    vc.channel = MagicMock(id=1)
    vc.guild = MagicMock()
    vc.guild.voice_states = {}
    return vc


def make_player_mock(**overrides):
    bot = make_bot_mock()
    voice = make_voice_mock()
    config = make_config()
    db = MagicMock(spec=Database)

    with patch.object(Player, "load_settings", AsyncMock()):
        player = Player(bot, 1, voice, config, db)
        player.bot.loop = None

    for k, v in overrides.items():
        setattr(player, k, v)
    return player


def make_track(title="Test Song", **kw):
    defaults = {"title": title, "requester_id": 1, "requester_name": "tester",
                "webpage_url": "https://youtu.be/test", "duration": 200}
    defaults.update(kw)
    return TrackMeta(**defaults)


# ── Queue management ─────────────────────────────────────────────────────────

class TestQueueManagement:
    def test_queue_add_end(self):
        p = make_player_mock()
        tracks = [make_track(f"Song {i}") for i in range(5)]
        p.queue_add(tracks)
        assert len(p.queue) == 5

    def test_queue_add_head(self):
        p = make_player_mock()
        p.queue = [make_track("B")]
        new = [make_track("A")]
        p.queue_add(new, head=True)
        assert len(p.queue) == 2
        assert p.queue[0].title == "A"

    def test_queue_add_head_multiple(self):
        p = make_player_mock()
        p.queue = [make_track("X")]
        new = [make_track("C"), make_track("B"), make_track("A")]
        p.queue_add(new, head=True)
        assert p.queue[0].title == "C"
        assert p.queue[1].title == "B"
        assert p.queue[2].title == "A"
        assert p.queue[3].title == "X"

    def test_remove_valid(self):
        p = make_player_mock()
        p.queue = [make_track(f"S{i}") for i in range(5)]
        meta = p.remove(3)
        assert meta is not None
        assert meta.title == "S2"  # 0-indexed from position 3 (1-based)
        assert len(p.queue) == 4
        assert p.queue[2].title == "S3"

    def test_remove_invalid(self):
        p = make_player_mock()
        p.queue = [make_track("A"), make_track("B")]
        assert p.remove(0) is None
        assert p.remove(5) is None
        assert len(p.queue) == 2

    def test_shuffle(self):
        random.seed(42)
        p = make_player_mock()
        p.queue = [make_track(f"S{i}") for i in range(100)]
        original = [m.title for m in p.queue]
        p.shuffle()
        shuffled = [m.title for m in p.queue]
        assert set(original) == set(shuffled)
        # With 100 items, very unlikely to stay in order after shuffle
        assert original != shuffled


# ── Volume ───────────────────────────────────────────────────────────────────

class TestVolume:
    @pytest.mark.asyncio
    async def test_set_volume_updates(self):
        p = make_player_mock()
        p.db.upsert_setting = AsyncMock()
        p._update_nowplaying = AsyncMock()
        vol = await p.set_volume(75)
        assert vol == 75
        assert p.volume == 75
        p.db.upsert_setting.assert_called_with("1", volume=75)

    @pytest.mark.asyncio
    async def test_set_volume_clamped_low(self):
        p = make_player_mock()
        p.db.upsert_setting = AsyncMock()
        p._update_nowplaying = AsyncMock()
        vol = await p.set_volume(-10)
        assert vol == 0

    @pytest.mark.asyncio
    async def test_set_volume_clamped_high(self):
        p = make_player_mock()
        p.db.upsert_setting = AsyncMock()
        p._update_nowplaying = AsyncMock()
        vol = await p.set_volume(200)
        assert vol == 150


# ── Loop mode ────────────────────────────────────────────────────────────────

class TestLoop:
    def test_loop_enum_values(self):
        assert LoopMode.OFF.value == "off"
        assert LoopMode.TRACK.value == "track"
        assert LoopMode.QUEUE.value == "queue"

    @pytest.mark.asyncio
    async def test_set_loop(self):
        p = make_player_mock(loop=LoopMode.OFF)
        p._update_nowplaying = AsyncMock()
        await p.set_loop(LoopMode.TRACK)
        assert p.loop == LoopMode.TRACK

        await p.set_loop(LoopMode.QUEUE)
        assert p.loop == LoopMode.QUEUE


# ── Autoplay ─────────────────────────────────────────────────────────────────

class TestAutoplay:
    @pytest.mark.asyncio
    async def test_set_autoplay(self):
        p = make_player_mock(autoplay=True)
        p.db.upsert_setting = AsyncMock()
        p._update_nowplaying = AsyncMock()
        state = await p.set_autoplay(False)
        assert state is False
        assert p.autoplay is False

    @pytest.mark.asyncio
    async def test_set_autoplay_toggle(self):
        p = make_player_mock(autoplay=True)
        p.db.upsert_setting = AsyncMock()
        p._update_nowplaying = AsyncMock()
        state = await p.set_autoplay(True)
        assert state is True


# ── Vote skip ────────────────────────────────────────────────────────────────

class TestVoteSkip:
    def test_single_voter(self):
        p = make_player_mock()
        # listener_count returns 1 (single listener)
        with patch.object(p, "listener_count", return_value=1):
            passed, votes, needed = p.vote_skip(42)
            assert passed is True  # one listener, one vote → passes
            assert votes == 1
            assert needed <= 1

    def test_multiple_listeners_not_enough(self):
        p = make_player_mock()
        with patch.object(p, "listener_count", return_value=5):
            passed, votes, needed = p.vote_skip(1)
            # needed = ceil(5 * 0.5) = 3, 1 vote → not passed
            assert passed is False
            assert votes == 1
            assert needed == 3

    def test_multiple_listeners_enough(self):
        p = make_player_mock()
        p.skip_votes = {1, 2}  # pre-existing votes
        with patch.object(p, "listener_count", return_value=5):
            passed, votes, needed = p.vote_skip(3)  # 3rd vote
            assert passed is True
            assert votes == 3
            assert needed == 3

    def test_duplicate_votes(self):
        p = make_player_mock()
        with patch.object(p, "listener_count", return_value=3):
            p.vote_skip(1)
            passed, votes, needed = p.vote_skip(1)  # duplicate
            assert votes == 1  # set, so still 1
            assert passed is False  # needed = ceil(3*0.5) = 2, have 1

    def test_listener_count_zero(self):
        p = make_player_mock()
        with patch.object(p, "listener_count", return_value=0):
            passed, votes, needed = p.vote_skip(1)
            assert passed is True  # max(1, 0) → needed=1, voted → passes


# ── Position / pause math ────────────────────────────────────────────────────

class TestPositionPause:
    def test_position_idle(self):
        p = make_player_mock(current=None)
        assert p.position() == 0.0

    def test_total_from_source(self):
        p = make_player_mock()
        p.source = MagicMock(duration=213)
        assert p.total() == 213.0

    def test_total_from_meta(self):
        p = make_player_mock()
        p.source = None
        p.current = make_track(duration=180)
        assert p.total() == 180.0

    def test_total_none(self):
        p = make_player_mock(current=None)
        assert p.total() is None

    def test_is_paused_no_source(self):
        p = make_player_mock(source=None)
        assert p.is_paused() is False

    def test_is_paused_true(self):
        p = make_player_mock()
        p.source = MagicMock()  # source must be non-None for is_paused to check voice
        p.voice.is_paused.return_value = True
        assert p.is_paused() is True


# ── Loop label / autoplay label ──────────────────────────────────────────────

class TestLabels:
    def test_loop_off(self):
        p = make_player_mock(loop=LoopMode.OFF)
        assert p.loop_label == "Loop: off"

    def test_loop_track(self):
        p = make_player_mock(loop=LoopMode.TRACK)
        assert p.loop_label == "Loop: track"

    def test_loop_queue(self):
        p = make_player_mock(loop=LoopMode.QUEUE)
        assert p.loop_label == "Loop: queue"

    def test_autoplay_on(self):
        p = make_player_mock(autoplay=True)
        assert p.autoplay_label == "Autoplay: on"

    def test_autoplay_off(self):
        p = make_player_mock(autoplay=False)
        assert p.autoplay_label == "Autoplay: off"


# ── Listener count ───────────────────────────────────────────────────────────

class TestListenerCount:
    def test_no_voice(self):
        p = make_player_mock()
        p.voice = None
        assert p.listener_count() == 0

    def test_voice_not_connected(self):
        p = make_player_mock()
        p.voice.is_connected.return_value = False
        assert p.listener_count() == 0

    def test_bot_only(self):
        p = make_player_mock()
        p.voice.guild.get_member = MagicMock(return_value=None)
        p.voice.guild.voice_states = {
            9999: MagicMock(channel=MagicMock(id=1)),  # bot itself
        }
        p.voice.channel.id = 1
        assert p.listener_count() == 0  # bot excluded

    def test_one_human(self):
        p = make_player_mock()
        p.voice.guild.get_member = MagicMock(return_value=None)  # uncached humans
        p.voice.guild.voice_states = {
            9999: MagicMock(channel=MagicMock(id=1)),   # bot
            1111: MagicMock(channel=MagicMock(id=1)),   # human (uncached)
        }
        p.voice.channel.id = 1
        assert p.listener_count() == 1

    def test_excludes_other_bots(self):
        p = make_player_mock()
        other_bot_member = MagicMock(bot=True)
        p.voice.guild.get_member = MagicMock(return_value=other_bot_member)
        p.voice.guild.voice_states = {
            9999: MagicMock(channel=MagicMock(id=1)),  # self bot
            2222: MagicMock(channel=MagicMock(id=1)),  # other bot (will be known as bot)
            3333: MagicMock(channel=MagicMock(id=1)),  # human (unknown in cache → treated as human)
        }
        p.voice.channel.id = 1
        # get_member returns bot=True for 2222, None for 3333 (human)
        def get_member(uid):
            if uid == 2222: return MagicMock(bot=True)
            if uid == 3333: return None
            return None
        p.voice.guild.get_member = get_member
        assert p.listener_count() == 1  # only 3333 counted (treated as human when uncached)


# ── Video ID extraction ──────────────────────────────────────────────────────

class TestVideoId:
    def test_from_watch_url(self):
        meta = make_track(webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        p = make_player_mock()
        vid = p._video_id(meta)
        assert vid == "dQw4w9WgXcQ"

    def test_from_short_url(self):
        meta = make_track(webpage_url="https://youtu.be/dQw4w9WgXcQ")
        p = make_player_mock()
        vid = p._video_id(meta)
        assert vid == "dQw4w9WgXcQ"

    def test_no_url(self):
        meta = make_track(webpage_url=None)
        p = make_player_mock()
        vid = p._video_id(meta)
        assert vid is None
