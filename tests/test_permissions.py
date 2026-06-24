"""Tests for the permissions module (DJ role, vote-skip, voice checks)."""

from unittest.mock import MagicMock

import pytest

from bot.utils.permissions import can_force_skip, has_control, in_same_voice


def make_member(*, manage_guild=False, role_ids=None):
    member = MagicMock()
    member.guild_permissions.manage_guild = manage_guild
    if role_ids:
        member.roles = [MagicMock(id=rid) for rid in role_ids]
    else:
        member.roles = []
    member.voice = None
    return member


def make_voice_client(channel_id=10, connected=True):
    vc = MagicMock()
    vc.is_connected.return_value = connected
    vc.channel = MagicMock(id=channel_id) if connected else None
    return vc


# ── has_control ──────────────────────────────────────────────────────────────

class TestHasControl:
    def test_admin_always_controls(self):
        member = make_member(manage_guild=True, role_ids=[])
        assert has_control(member, dj_role_id=999) is True
        assert has_control(member, dj_role_id=None) is True

    def test_has_dj_role(self):
        member = make_member(manage_guild=False, role_ids=[111, 222])
        assert has_control(member, dj_role_id=222) is True

    def test_missing_dj_role(self):
        member = make_member(manage_guild=False, role_ids=[111])
        assert has_control(member, dj_role_id=999) is False

    def test_no_dj_role_configured_open(self):
        member = make_member(manage_guild=False, role_ids=[])
        assert has_control(member, dj_role_id=None) is True

    def test_dj_role_is_int(self):
        member = make_member(role_ids=[12345])
        assert has_control(member, dj_role_id=12345) is True

    def test_dj_role_exact_match_only(self):
        member = make_member(role_ids=[1234])
        assert has_control(member, dj_role_id=12345) is False


# ── can_force_skip ───────────────────────────────────────────────────────────

class TestCanForceSkip:
    def test_same_as_has_control(self):
        member = make_member(manage_guild=False, role_ids=[42])
        assert can_force_skip(member, 42) is True
        assert can_force_skip(member, 99) is False


# ── in_same_voice ────────────────────────────────────────────────────────────

class TestInSameVoice:
    def test_voice_none(self):
        member = make_member()
        assert in_same_voice(member, None) is False

    def test_voice_not_connected(self):
        member = make_member()
        vc = make_voice_client(connected=False)
        assert in_same_voice(member, vc) is False

    def test_member_not_in_voice(self):
        member = make_member()
        member.voice = None
        vc = make_voice_client(channel_id=5)
        assert in_same_voice(member, vc) is False

    def test_member_in_different_channel(self):
        member = make_member()
        member.voice = MagicMock(channel=MagicMock(id=1))
        vc = make_voice_client(channel_id=2)
        assert in_same_voice(member, vc) is False

    def test_member_in_same_channel(self):
        member = make_member()
        member.voice = MagicMock(channel=MagicMock(id=42))
        vc = make_voice_client(channel_id=42)
        assert in_same_voice(member, vc) is True

    def test_member_voice_none_channel(self):
        member = make_member()
        member.voice = MagicMock(channel=None)
        vc = make_voice_client(channel_id=42)
        assert in_same_voice(member, vc) is False
