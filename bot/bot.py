"""Jammy bot core: player registry, voice state handling, command sync."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from .config import Config, CONFIG
from .db import Database
from .music.player import Player
from .music.resolver import Resolver
from .music.spotify import SpotifyClient

if TYPE_CHECKING:
    pass


class JammyBot(commands.Bot):
    def __init__(self, config: Config = CONFIG) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        intents.voice_states = True
        intents.guilds = True

        super().__init__(command_prefix=self._get_prefix, intents=intents, help_command=None)
        self.config = config
        self.log = logging.getLogger("jammy")

        self.db = Database(config)
        self.spotify = SpotifyClient(
            config.spotify_client_id, config.spotify_client_secret, config.spotify_refresh_token
        )
        self.resolver = Resolver(config, self.spotify)

        self.players: dict[int, Player] = {}
        self._prefix_cache: dict[int, str] = {}
        self._alone_tasks: dict[int, asyncio.Task] = {}
        self._synced = False

    async def _get_prefix(self, bot, message: discord.Message) -> list[str]:
        if message.guild is None:
            return [self.config.prefix]
        guild_id = message.guild.id
        prefix = self._prefix_cache.get(guild_id)
        if prefix is None:
            settings = await self.db.get_settings(str(guild_id))
            prefix = settings["prefix"]
            self._prefix_cache[guild_id] = prefix
        return commands.when_mentioned(bot, message) + [prefix]

    async def setup_hook(self) -> None:
        await self.db.connect()
        await self.load_extension("bot.cogs.music")
        await self.load_extension("bot.cogs.history")

    async def on_ready(self) -> None:
        self.log.info("Logged in as %s (id=%s) in %d guild(s)", self.user, self.user.id, len(self.guilds))
        if self._synced:
            return
        self._synced = True
        try:
            await self.tree.sync()
            for guild in self.guilds:
                self.tree.copy_global_to(guild=guild)
                await self.tree.sync(guild=guild)
            self.log.info("Synced application commands")
        except Exception as e:
            self.log.warning("Command sync failed: %s", e)

    def get_player(self, guild_id: int) -> Player | None:
        return self.players.get(guild_id)

    async def ensure_player(self, channel: discord.VoiceChannel | discord.StageChannel,
                            text_channel: discord.TextChannel) -> Player:
        guild_id = channel.guild.id
        player = self.players.get(guild_id)
        if player and player.voice and player.voice.is_connected():
            if player.voice.channel.id != channel.id:
                await player.voice.move_to(channel)
            return player

        if player:
            await player.destroy(leave=True)

        voice = await channel.connect(self_deaf=True)
        player = Player(self, guild_id, voice, self.config, self.db)
        await player.load_settings()
        player.set_text_channel(text_channel)
        self.players[guild_id] = player
        self._cancel_alone_leave(guild_id)
        return player

    async def remove_player(self, guild_id: int) -> None:
        player = self.players.pop(guild_id, None)
        if player:
            await player.destroy(leave=True)
        self._cancel_alone_leave(guild_id)

    def _schedule_alone_leave(self, guild_id: int) -> None:
        if guild_id in self._alone_tasks and not self._alone_tasks[guild_id].done():
            return

        async def _leave():
            await asyncio.sleep(self.config.alone_leave_seconds)
            player = self.players.get(guild_id)
            if player is None or player.voice is None or not player.voice.is_connected():
                return
            humans = [m for m in player.voice.channel.members if not m.bot] if player.voice.channel else []
            if humans:
                return
            self.log.info("Alone in guild %s; leaving", guild_id)
            await self.remove_player(guild_id)

        self._alone_tasks[guild_id] = asyncio.create_task(_leave())

    def _cancel_alone_leave(self, guild_id: int) -> None:
        task = self._alone_tasks.pop(guild_id, None)
        if task and not task.done():
            task.cancel()

    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState,
                                    after: discord.VoiceState) -> None:
        if member.id == self.user.id:
            if after.channel is None and before.channel is not None:
                guild_id = member.guild.id
                player = self.players.pop(guild_id, None)
                if player:
                    await player.destroy(leave=False)
                self._cancel_alone_leave(guild_id)
            return

        guild_id = member.guild.id
        player = self.players.get(guild_id)
        if player is None or player.voice is None or not player.voice.is_connected():
            return

        if player.voice.channel is None:
            return
        if player.listener_count() == 0:
            self._schedule_alone_leave(guild_id)
        else:
            self._cancel_alone_leave(guild_id)
