"""Music commands (hybrid: slash + prefix)."""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from ..config import Config
from ..music.player import LoopMode, Player
from ..music.resolver import ResolveResult
from ..music.sources import TrackMeta, search_tracks
from ..utils.embeds import (
    QueueView,
    added_embed,
    error_embed,
    queue_embed,
    success_embed,
)
from ..utils.permissions import can_force_skip, has_control, in_same_voice


def _parse_time(text: str) -> float:
    text = text.strip()
    parts = text.split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        raise ValueError("Invalid time format. Use seconds or mm:ss or hh:mm:ss.")
    secs = 0.0
    for n in nums:
        secs = secs * 60 + n
    return secs


def _short_args(args: str, limit: int = 200) -> str:
    return args if len(args) <= limit else args[:limit] + "…"


class SearchView(discord.ui.View):
    def __init__(self, cog: "MusicCog", results: list[TrackMeta], author_id: int) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        self.author_id = author_id
        self.results = results
        self.add_item(self._build_select())

    def _build_select(self) -> discord.ui.Select:
        options = [
            discord.SelectOption(
                label=(m.display)[:100],
                value=str(i),
                description=(f"{m.uploader} · {m.duration}s" if m.uploader else "YouTube")[:100],
            )
            for i, m in enumerate(self.results[:25])
        ]
        select = discord.ui.Select(placeholder="Pick a track to queue…", options=options)
        select.callback = self._on_select
        return select

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=error_embed("Only the person who searched can choose.", self.cog.bot.config),
                ephemeral=True,
            )
            return
        idx = int(interaction.data["values"][0])
        meta = self.results[idx]
        meta.requester_id = interaction.user.id
        meta.requester_name = str(interaction.user)
        await interaction.response.edit_message(view=None)
        await self.cog._enqueue_from_metas(
            interaction, [meta], "YouTube search", kind="single", force_text_channel=interaction.channel
        )

    async def on_timeout(self) -> None:
        for child in self.children:
            child.disabled = True
        try:
            await self.message.edit(view=self)
        except Exception:
            pass


class MusicCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def config(self) -> Config:
        return self.bot.config

    async def _log(self, ctx: commands.Context, command: str, args: str = "", success: bool = True) -> None:
        if ctx.guild is None:
            return
        try:
            await self.bot.db.log_command(
                str(ctx.guild.id), str(ctx.channel.id), str(ctx.author.id),
                str(ctx.author), command, _short_args(args), success,
            )
        except Exception:
            pass

    async def _resolve_voice(self, ctx: commands.Context, *, connect: bool) -> Player | None:
        if ctx.guild is None:
            await ctx.send(embed=error_embed("This command only works in servers.", self.config), ephemeral=True)
            return None
        author_voice = ctx.author.voice
        player = self.bot.get_player(ctx.guild.id)
        if player and player.voice and player.voice.is_connected():
            if author_voice and author_voice.channel and author_voice.channel.id != player.voice.channel.id:
                await ctx.send(
                    embed=error_embed(
                        f"I'm already in {player.voice.channel.mention}. Join it to control me.", self.config
                    ),
                    ephemeral=True,
                )
                return None
            return player
        if not connect:
            await ctx.send(embed=error_embed("I'm not currently in a voice channel.", self.config), ephemeral=True)
            return None
        if author_voice is None or author_voice.channel is None:
            await ctx.send(embed=error_embed("Join a voice channel first.", self.config), ephemeral=True)
            return None
        try:
            player = await self.bot.ensure_player(author_voice.channel, ctx.channel)
        except discord.ClientException as e:
            await ctx.send(embed=error_embed(str(e), self.config), ephemeral=True)
            return None
        return player

    async def _require_player(self, ctx: commands.Context, *, must_be_playing: bool = False) -> Player | None:
        player = await self._resolve_voice(ctx, connect=False)
        if player is None:
            return None
        if must_be_playing and (player.current is None):
            await ctx.send(embed=error_embed("Nothing is playing right now.", self.config), ephemeral=True)
            return None
        if not in_same_voice(ctx.author, player.voice):
            await ctx.send(embed=error_embed("You need to be in my voice channel to use this.", self.config), ephemeral=True)
            return None
        return player

    async def _check_control(self, ctx: commands.Context, player: Player) -> bool:
        settings = await self.bot.db.get_settings(str(ctx.guild.id))
        if has_control(ctx.author, settings["dj_role_id"]):
            return True
        await ctx.send(
            embed=error_embed(
                "You need the DJ role (or Manage Server) to use this command. Others can vote with `/skip`.",
                self.config,
            ),
            ephemeral=True,
        )
        return False

    async def _enqueue_from_metas(self, ctx_or_interaction, metas: list[TrackMeta], label: str,
                                  kind: str, *, head: bool = False, force_text_channel=None) -> None:
        bot = self.bot
        config = self.config
        if not metas:
            await self._send(ctx_or_interaction, embed=error_embed("No playable tracks found.", config))
            return
        guild_id = (ctx_or_interaction.guild.id if hasattr(ctx_or_interaction, "guild") else None)
        player = bot.get_player(guild_id) if guild_id else None
        if player is None:
            await self._send(ctx_or_interaction, embed=error_embed("I'm not in a voice channel anymore.", config))
            return
        player.queue_add(metas, head=head)
        embed = added_embed(metas, label, config)
        await self._send(ctx_or_interaction, embed=embed)
        if player.current is None:
            await player.start_playback()

    async def _send(self, ctx_or_interaction, *, content=None, embed=None, ephemeral: bool = False) -> None:
        if isinstance(ctx_or_interaction, commands.Context):
            await ctx_or_interaction.send(content=content, embed=embed, ephemeral=ephemeral)
        else:
            try:
                if ctx_or_interaction.response.is_done():
                    await ctx_or_interaction.followup.send(content=content, embed=embed, ephemeral=ephemeral)
                else:
                    await ctx_or_interaction.response.send_message(content=content, embed=embed, ephemeral=ephemeral)
            except discord.HTTPException:
                pass

    @commands.hybrid_command(name="join", description="Make the bot join your voice channel")
    async def join(self, ctx: commands.Context) -> None:
        await ctx.defer()
        player = await self._resolve_voice(ctx, connect=True)
        await self._log(ctx, "join", success=player is not None)
        if player:
            await ctx.send(embed=success_embed(f"Joined {player.voice.channel.mention}", self.config))

    @commands.hybrid_command(name="leave", description="Stop playback and disconnect the bot")
    async def leave(self, ctx: commands.Context) -> None:
        await ctx.defer()
        player = await self._require_player(ctx)
        if player is None:
            await self._log(ctx, "leave", success=False)
            return
        if not await self._check_control(ctx, player):
            await self._log(ctx, "leave", success=False)
            return
        await self.bot.remove_player(ctx.guild.id)
        await self._log(ctx, "leave")
        await ctx.send(embed=success_embed("Left the voice channel.", self.config))

    @commands.hybrid_command(name="play", description="Play a song / playlist / artist (YouTube, Spotify, link, or name)")
    @app_commands.describe(query="Song name, YouTube or Spotify link/playlist/channel, or artist name")
    async def play(self, ctx: commands.Context, *, query: str) -> None:
        await ctx.defer()
        player = await self._resolve_voice(ctx, connect=True)
        if player is None:
            await self._log(ctx, "play", query, success=False)
            return
        try:
            result: ResolveResult = await self.bot.resolver.resolve(query, ctx.author.id, str(ctx.author))
        except Exception as e:
            await ctx.send(embed=error_embed(str(e), self.config))
            await self._log(ctx, "play", query, success=False)
            return
        await self._enqueue_from_metas(ctx, result.metas, result.label, result.kind)
        await self._log(ctx, "play", query)

    @commands.hybrid_command(name="playnext", description="Add a song/playlist to the FRONT of the queue")
    @app_commands.describe(query="Same inputs as /play — inserted next in the queue")
    async def playnext(self, ctx: commands.Context, *, query: str) -> None:
        await ctx.defer()
        player = await self._resolve_voice(ctx, connect=True)
        if player is None:
            await self._log(ctx, "playnext", query, success=False)
            return
        try:
            result = await self.bot.resolver.resolve(query, ctx.author.id, str(ctx.author))
        except Exception as e:
            await ctx.send(embed=error_embed(str(e), self.config))
            await self._log(ctx, "playnext", query, success=False)
            return
        await self._enqueue_from_metas(ctx, result.metas, result.label + " (next)", result.kind, head=True)
        await self._log(ctx, "playnext", query)

    @commands.hybrid_command(name="artist", description="Queue a Spotify artist's full discography by name")
    @app_commands.describe(name="Artist name (resolved on Spotify)")
    async def artist(self, ctx: commands.Context, *, name: str) -> None:
        await ctx.defer()
        player = await self._resolve_voice(ctx, connect=True)
        if player is None:
            await self._log(ctx, "artist", name, success=False)
            return
        try:
            result = await self.bot.resolver.resolve_artist(name, ctx.author.id, str(ctx.author))
        except Exception as e:
            await ctx.send(embed=error_embed(str(e), self.config))
            await self._log(ctx, "artist", name, success=False)
            return
        await self._enqueue_from_metas(ctx, result.metas, result.label, result.kind)
        await self._log(ctx, "artist", name)

    @commands.hybrid_command(name="search", description="Search YouTube and pick from results")
    @app_commands.describe(query="Search terms")
    async def search(self, ctx: commands.Context, *, query: str) -> None:
        await ctx.defer()
        player = await self._resolve_voice(ctx, connect=True)
        if player is None:
            await self._log(ctx, "search", query, success=False)
            return
        try:
            results = await search_tracks(self.config, query, limit=self.config.search_result_count)
        except Exception as e:
            await ctx.send(embed=error_embed(str(e), self.config))
            await self._log(ctx, "search", query, success=False)
            return
        if not results:
            await ctx.send(embed=error_embed("No results found.", self.config))
            await self._log(ctx, "search", query, success=False)
            return
        view = SearchView(self, results, ctx.author.id)
        msg = await ctx.send(
            content=f"🔎 Search results for **{query}** — pick a track:",
            view=view,
        )
        view.message = msg
        await self._log(ctx, "search", query)

    @commands.hybrid_command(name="pause", description="Pause the current track")
    async def pause(self, ctx: commands.Context) -> None:
        await ctx.defer()
        player = await self._require_player(ctx, must_be_playing=True)
        if player is None or not await self._check_control(ctx, player):
            await self._log(ctx, "pause", success=player is not None)
            return
        ok = await player.pause()
        await ctx.send(embed=success_embed("Paused." if ok else "Already paused.", self.config))
        await self._log(ctx, "pause", success=ok)

    @commands.hybrid_command(name="resume", description="Resume playback")
    async def resume(self, ctx: commands.Context) -> None:
        await ctx.defer()
        player = await self._require_player(ctx)
        if player is None or not await self._check_control(ctx, player):
            await self._log(ctx, "resume", success=player is not None)
            return
        ok = await player.resume()
        await ctx.send(embed=success_embed("Resumed." if ok else "Nothing is paused.", self.config))
        await self._log(ctx, "resume", success=ok)

    @commands.hybrid_command(name="skip", description="Skip the current track (vote, or force if DJ)")
    async def skip(self, ctx: commands.Context) -> None:
        await ctx.defer()
        player = await self._require_player(ctx, must_be_playing=True)
        if player is None:
            await self._log(ctx, "skip", success=False)
            return
        settings = await self.bot.db.get_settings(str(ctx.guild.id))
        if can_force_skip(ctx.author, settings["dj_role_id"]):
            await player.skip()
            await ctx.send(embed=success_embed("Skipped. ⏭", self.config))
            await self._log(ctx, "skip")
            return
        passed, votes, needed = player.vote_skip(ctx.author.id)
        if passed:
            await player.skip()
            await ctx.send(embed=success_embed(f"Vote skip passed ({votes}/{needed}). Skipped. ⏭", self.config))
        else:
            await ctx.send(embed=success_embed(f"Skip vote registered ({votes}/{needed} needed).", self.config))
        await self._log(ctx, "skip")

    @commands.hybrid_command(name="previous", description="Play the previous track")
    async def previous(self, ctx: commands.Context) -> None:
        await ctx.defer()
        player = await self._require_player(ctx)
        if player is None or not await self._check_control(ctx, player):
            await self._log(ctx, "previous", success=player is not None)
            return
        prev = await player.previous()
        if prev is None:
            await ctx.send(embed=error_embed("No previous track in history.", self.config))
            await self._log(ctx, "previous", success=False)
            return
        await ctx.send(embed=success_embed(f"⏮ Replaying previous: **{prev.display}**", self.config))
        await self._log(ctx, "previous")

    @commands.hybrid_command(name="stop", description="Stop playback and clear the queue (stays in channel)")
    async def stop(self, ctx: commands.Context) -> None:
        await ctx.defer()
        player = await self._require_player(ctx)
        if player is None or not await self._check_control(ctx, player):
            await self._log(ctx, "stop", success=player is not None)
            return
        await player.stop()
        await ctx.send(embed=success_embed("Stopped and cleared the queue.", self.config))
        await self._log(ctx, "stop")

    @commands.hybrid_command(name="queue", description="Show the current queue (paginated)")
    @app_commands.describe(page="Page number (1-based)")
    async def queue(self, ctx: commands.Context, page: int = 1) -> None:
        await ctx.defer()
        player = self.bot.get_player(ctx.guild.id) if ctx.guild else None
        if player is None or (player.current is None and not player.queue):
            await ctx.send(embed=error_embed("The queue is empty.", self.config))
            await self._log(ctx, "queue", str(page), success=False)
            return
        embed, p, total = queue_embed(player, self.config, page - 1)
        view = QueueView(player, self.config, page=p)
        view.children[0].disabled = p <= 0
        view.children[2].disabled = p >= total - 1
        await ctx.send(embed=embed, view=view)
        await self._log(ctx, "queue", str(page))

    @commands.hybrid_command(name="nowplaying", description="Show the current song and queue status")
    async def nowplaying(self, ctx: commands.Context) -> None:
        await ctx.defer()
        player = self.bot.get_player(ctx.guild.id) if ctx.guild else None
        if player is None:
            await ctx.send(embed=error_embed("Nothing is playing.", self.config))
            return
        player.set_text_channel(ctx.channel)
        from ..utils.embeds import now_playing_embed
        await ctx.send(embed=now_playing_embed(player, self.config))
        await self._log(ctx, "nowplaying")

    @commands.hybrid_command(name="np", description="Alias for /nowplaying")
    async def np(self, ctx: commands.Context) -> None:
        await self.nowplaying(ctx)

    @commands.hybrid_command(name="shuffle", description="Shuffle the queue")
    async def shuffle(self, ctx: commands.Context) -> None:
        await ctx.defer()
        player = await self._require_player(ctx)
        if player is None or not await self._check_control(ctx, player):
            await self._log(ctx, "shuffle", success=player is not None)
            return
        if not player.queue:
            await ctx.send(embed=error_embed("The queue is empty.", self.config))
            await self._log(ctx, "shuffle", success=False)
            return
        player.shuffle()
        await ctx.send(embed=success_embed(f"🔀 Shuffled {len(player.queue)} tracks.", self.config))
        await self._log(ctx, "shuffle")

    @commands.hybrid_command(name="volume", description="Set playback volume (0-150)")
    @app_commands.describe(level="Volume percentage 0-150")
    async def volume(self, ctx: commands.Context, level: int) -> None:
        await ctx.defer()
        player = await self._require_player(ctx)
        if player is None or not await self._check_control(ctx, player):
            await self._log(ctx, "volume", str(level), success=player is not None)
            return
        vol = await player.set_volume(level)
        await ctx.send(embed=success_embed(f"🔊 Volume set to {vol}%.", self.config))
        await self._log(ctx, "volume", str(level))

    @commands.hybrid_command(name="loop", description="Set loop mode (off / track / queue)")
    @app_commands.describe(mode="Loop mode")
    @app_commands.choices(mode=[
        app_commands.Choice(name="Off", value="off"),
        app_commands.Choice(name="Track", value="track"),
        app_commands.Choice(name="Queue", value="queue"),
    ])
    async def loop(self, ctx: commands.Context, mode: str | None = None) -> None:
        await ctx.defer()
        player = await self._require_player(ctx)
        if player is None or not await self._check_control(ctx, player):
            await self._log(ctx, "loop", success=player is not None)
            return
        order = [LoopMode.OFF, LoopMode.TRACK, LoopMode.QUEUE]
        if mode is None:
            new = order[(order.index(player.loop) + 1) % len(order)]
        else:
            try:
                new = LoopMode(mode)
            except ValueError:
                await ctx.send(embed=error_embed("Invalid loop mode. Use off, track, or queue.", self.config))
                await self._log(ctx, "loop", mode, success=False)
                return
        await player.set_loop(new)
        label = {"off": "off", "track": "track 🔂", "queue": "queue 🔁"}[new.value]
        await ctx.send(embed=success_embed(f"🔁 Loop mode: **{label}**.", self.config))
        await self._log(ctx, "loop", new.value)

    @commands.hybrid_command(name="autoplay", description="Toggle autoplay of related songs when the queue ends")
    @app_commands.describe(enabled="on or off (omit to toggle)")
    async def autoplay(self, ctx: commands.Context, enabled: bool | None = None) -> None:
        await ctx.defer()
        player = await self._require_player(ctx)
        if player is None or not await self._check_control(ctx, player):
            await self._log(ctx, "autoplay", success=player is not None)
            return
        state = await player.set_autoplay(not player.autoplay if enabled is None else enabled)
        await ctx.send(embed=success_embed(f"✨ Autoplay is now **{'on' if state else 'off'}**.", self.config))
        await self._log(ctx, "autoplay", str(state))

    @commands.hybrid_command(name="clear", description="Clear the queue (keeps the current song)")
    async def clear(self, ctx: commands.Context) -> None:
        await ctx.defer()
        player = await self._require_player(ctx)
        if player is None or not await self._check_control(ctx, player):
            await self._log(ctx, "clear", success=player is not None)
            return
        n = len(player.queue)
        await player.clear()
        await ctx.send(embed=success_embed(f"Cleared {n} track(s) from the queue.", self.config))
        await self._log(ctx, "clear")

    @commands.hybrid_command(name="remove", description="Remove a track from the queue by position")
    @app_commands.describe(index="Position in the queue (1-based)")
    async def remove(self, ctx: commands.Context, index: int) -> None:
        await ctx.defer()
        player = await self._require_player(ctx)
        if player is None or not await self._check_control(ctx, player):
            await self._log(ctx, "remove", str(index), success=player is not None)
            return
        meta = player.remove(index)
        if meta is None:
            await ctx.send(embed=error_embed(f"No track at position {index}.", self.config))
            await self._log(ctx, "remove", str(index), success=False)
            return
        await ctx.send(embed=success_embed(f"Removed **{meta.display}**.", self.config))
        await self._log(ctx, "remove", str(index))

    @commands.hybrid_command(name="seek", description="Seek to a position (seconds or mm:ss)")
    @app_commands.describe(position="Target position, e.g. 90 or 1:30")
    async def seek(self, ctx: commands.Context, position: str) -> None:
        await ctx.defer()
        player = await self._require_player(ctx, must_be_playing=True)
        if player is None or not await self._check_control(ctx, player):
            await self._log(ctx, "seek", position, success=player is not None)
            return
        try:
            seconds = _parse_time(position)
        except ValueError as e:
            await ctx.send(embed=error_embed(str(e), self.config))
            await self._log(ctx, "seek", position, success=False)
            return
        await player.seek(seconds)
        await ctx.send(embed=success_embed(f"⏩ Seeked to {position}.", self.config))
        await self._log(ctx, "seek", position)

    @commands.hybrid_command(name="forward", description="Skip forward by a number of seconds")
    @app_commands.describe(seconds="Seconds to forward")
    async def forward(self, ctx: commands.Context, seconds: int) -> None:
        await ctx.defer()
        player = await self._require_player(ctx, must_be_playing=True)
        if player is None or not await self._check_control(ctx, player):
            return
        await player.seek(player.position() + max(0, seconds))
        await ctx.send(embed=success_embed(f"⏩ Forwarded {seconds}s.", self.config))
        await self._log(ctx, "forward", str(seconds))

    @commands.hybrid_command(name="rewind", description="Rewind by a number of seconds")
    @app_commands.describe(seconds="Seconds to rewind")
    async def rewind(self, ctx: commands.Context, seconds: int) -> None:
        await ctx.defer()
        player = await self._require_player(ctx, must_be_playing=True)
        if player is None or not await self._check_control(ctx, player):
            return
        await player.seek(max(0.0, player.position() - max(0, seconds)))
        await ctx.send(embed=success_embed(f"⏪ Rewound {seconds}s.", self.config))
        await self._log(ctx, "rewind", str(seconds))

    @commands.hybrid_command(name="setdj", description="Set the DJ role that can control playback (Manage Server)")
    @app_commands.describe(role="Role to grant control permissions (leave empty to clear)")
    @commands.has_guild_permissions(manage_guild=True)
    async def setdj(self, ctx: commands.Context, role: discord.Role | None = None) -> None:
        await ctx.defer()
        await self.bot.db.upsert_setting(str(ctx.guild.id), dj_role_id=role.id if role else None)
        await ctx.send(
            embed=success_embed(
                f"DJ role set to **{role.name}**." if role else "DJ role cleared — everyone can control.",
                self.config,
            )
        )
        await self._log(ctx, "setdj", role.name if role else "clear")

    @commands.hybrid_command(name="prefix", description="Set the command prefix for this server (Manage Server)")
    @app_commands.describe(new_prefix="New prefix, e.g. ! or ?")
    @commands.has_guild_permissions(manage_guild=True)
    async def prefix(self, ctx: commands.Context, new_prefix: str) -> None:
        await ctx.defer()
        new_prefix = new_prefix.strip()[:8] or self.config.prefix
        await self.bot.db.upsert_setting(str(ctx.guild.id), prefix=new_prefix)
        self.bot._prefix_cache[ctx.guild.id] = new_prefix
        await ctx.send(embed=success_embed(f"Prefix set to `{new_prefix}`.", self.config))
        await self._log(ctx, "prefix", new_prefix)

    @commands.hybrid_command(name="save", description="Save the current song to your favorites")
    async def save(self, ctx: commands.Context) -> None:
        await ctx.defer()
        player = self.bot.get_player(ctx.guild.id) if ctx.guild else None
        if player is None or player.current is None:
            await ctx.send(embed=error_embed("Nothing is playing to save.", self.config))
            await self._log(ctx, "save", success=False)
            return
        cur = player.current
        ok = await self.bot.db.add_favorite(
            str(ctx.author.id), str(ctx.guild.id), cur.display, cur.webpage_url or cur.resolve_key
        )
        await ctx.send(
            embed=success_embed("⭐ Saved to favorites." if ok else "Already in your favorites.", self.config)
        )
        await self._log(ctx, "save", success=ok)

    @commands.hybrid_command(name="favorites", description="List your saved songs in this server")
    async def favorites(self, ctx: commands.Context) -> None:
        await ctx.defer()
        rows = await self.bot.db.get_favorites(str(ctx.author.id), str(ctx.guild.id))
        if not rows:
            await ctx.send(embed=error_embed("You have no favorites in this server yet.", self.config))
            return
        embed = discord.Embed(title=f"⭐ {ctx.author.display_name}'s favorites", color=self.config.embed_color)
        lines = [f"`{i}.` {r['title']}" for i, r in enumerate(rows, 1)]
        embed.description = "\n".join(lines)[:4096]
        await ctx.send(embed=embed)
        await self._log(ctx, "favorites")

    @commands.hybrid_command(name="stats", description="Show your top played songs in this server")
    async def stats(self, ctx: commands.Context) -> None:
        await ctx.defer()
        rows = await self.bot.db.get_top_songs(str(ctx.guild.id), limit=10)
        if not rows:
            await ctx.send(embed=error_embed("No song history yet.", self.config))
            return
        embed = discord.Embed(title="📊 Top songs in this server", color=self.config.embed_color)
        lines = [f"`{i}.` {r['title']} — {r['plays']} plays" for i, r in enumerate(rows, 1)]
        embed.description = "\n".join(lines)[:4096]
        await ctx.send(embed=embed)
        await self._log(ctx, "stats")

    @commands.hybrid_command(name="ping", description="Show the bot's latency")
    async def ping(self, ctx: commands.Context) -> None:
        await ctx.defer()
        await ctx.send(embed=success_embed(f"🏓 Pong! `{round(self.bot.latency * 1000)}ms`", self.config))
        await self._log(ctx, "ping")

    @commands.hybrid_command(name="help", description="Show all commands and what they do")
    async def help(self, ctx: commands.Context) -> None:
        prefix = self.bot._prefix_cache.get(ctx.guild.id, self.config.prefix) if ctx.guild else self.config.prefix
        embed = discord.Embed(
            title="🎵 Jammy — Commands",
            description=f"Use me via slash commands or prefix `{prefix}`. Example: `{prefix}play daft punk get lucky`",
            color=self.config.embed_color,
        )
        embed.add_field(
            name="Playback",
            value=(
                "`play` `playnext` `artist` `search` — add music (YouTube / Spotify / link / name)\n"
                "`pause` `resume` `skip` `previous` `stop` — control playback\n"
                "`seek` `forward` `rewind` — jump around the current track\n"
                "`loop` `autoplay` — loop track/queue and related-song autoplay"
            ),
            inline=False,
        )
        embed.add_field(
            name="Queue",
            value="`queue` `nowplaying` (`np`) `shuffle` `clear` `remove` `volume`",
            inline=False,
        )
        embed.add_field(
            name="Library & stats",
            value="`save` `favorites` `stats` `recent` `history`",
            inline=False,
        )
        embed.add_field(
            name="Admin (Manage Server)",
            value="`setdj` `prefix` `clearhistory` `join` `leave`",
            inline=False,
        )
        embed.set_footer(text="Tip: Spotify artist/playlist links and YouTube playlist/channel links are auto-expanded.")
        await ctx.send(embed=embed)
        await self._log(ctx, "help")

    async def cog_command_error(self, ctx: commands.Context, error: Exception) -> None:
        if isinstance(error, commands.MissingPermissions):
            await ctx.send(embed=error_embed("You need Manage Server permission for this.", self.config), ephemeral=True)
            return
        if isinstance(error, commands.BadArgument):
            await ctx.send(embed=error_embed(str(error), self.config), ephemeral=True)
            return
        self.bot.log.warning("error in music cog: %s", error)


async def setup(bot) -> None:
    await bot.add_cog(MusicCog(bot))
