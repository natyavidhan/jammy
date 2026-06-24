"""History commands: browse command log and recently played songs."""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from ..config import Config
from ..utils.embeds import error_embed, history_embed, success_embed


class HistoryCog(commands.Cog):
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
                str(ctx.author), command, args, success,
            )
        except Exception:
            pass

    @commands.hybrid_command(name="history", description="Browse recently executed commands or played songs")
    @app_commands.describe(kind="What to show", page="Page number (1-based)")
    @app_commands.choices(kind=[
        app_commands.Choice(name="Commands", value="commands"),
        app_commands.Choice(name="Songs", value="songs"),
    ])
    async def history(self, ctx: commands.Context, kind: app_commands.Choice[str] | None = None,
                      page: int = 1) -> None:
        await ctx.defer()
        if ctx.guild is None:
            await ctx.send(embed=error_embed("Only works in servers.", self.config))
            return
        k = kind.value if kind else "commands"
        page = max(1, page)
        size = self.config.history_page_size
        offset = (page - 1) * size
        if k == "commands":
            rows = await self.bot.db.get_command_history(str(ctx.guild.id), limit=size, offset=offset)
        else:
            rows = await self.bot.db.get_song_history(str(ctx.guild.id), limit=size, offset=offset)
        embed = history_embed(rows, self.config, kind=k)
        embed.set_footer(text=f"Page {page} · {k}")
        await ctx.send(embed=embed)
        await self._log(ctx, "history", k, success=bool(rows))

    @commands.hybrid_command(name="recent", description="Show recently played songs in this server")
    async def recent(self, ctx: commands.Context) -> None:
        await ctx.defer()
        if ctx.guild is None:
            await ctx.send(embed=error_embed("Only works in servers.", self.config))
            return
        rows = await self.bot.db.get_song_history(str(ctx.guild.id), limit=self.config.history_page_size)
        embed = history_embed(rows, self.config, kind="songs")
        await ctx.send(embed=embed)
        await self._log(ctx, "recent", success=bool(rows))

    @commands.hybrid_command(name="clearhistory", description="Clear this server's history (Manage Server)")
    @commands.has_guild_permissions(manage_guild=True)
    async def clearhistory(self, ctx: commands.Context) -> None:
        await ctx.defer()
        await self.bot.db.conn.execute(
            "DELETE FROM command_history WHERE guild_id = ?", (str(ctx.guild.id),)
        )
        await self.bot.db.conn.execute(
            "DELETE FROM song_history WHERE guild_id = ?", (str(ctx.guild.id),)
        )
        await self.bot.db.conn.commit()
        await ctx.send(embed=success_embed("Cleared this server's history.", self.config))
        await self._log(ctx, "clearhistory")

    async def cog_command_error(self, ctx: commands.Context, error: Exception) -> None:
        if isinstance(error, commands.MissingPermissions):
            await ctx.send(embed=error_embed("You need Manage Server permission for this.", self.config), ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(HistoryCog(bot))
