"""Permission helpers: DJ-role control gating and vote-skip logic."""

from __future__ import annotations

import discord


def has_control(member: discord.Member, dj_role_id: int | None) -> bool:
    """Can this member use controlling commands (skip/stop/volume/clear/...)?

    Guild admins always can. If no DJ role is configured, everyone can (open by
    default) so the bot is usable out of the box; /setdj locks it down.
    """
    if member.guild_permissions.manage_guild:
        return True
    if dj_role_id is None:
        return True
    return any(role.id == dj_role_id for role in member.roles)


def can_force_skip(member: discord.Member, dj_role_id: int | None) -> bool:
    return has_control(member, dj_role_id)


def in_same_voice(member: discord.Member, voice: discord.VoiceClient | None) -> bool:
    if voice is None or not voice.is_connected():
        return False
    if member.voice is None or member.voice.channel is None:
        return False
    return member.voice.channel.id == voice.channel.id
