"""Embed builders: now-playing, queue, history, feedback."""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

import discord
from discord import Embed, Interaction
from discord.ui import View, button

from ..config import Config

if TYPE_CHECKING:
    from ..music.player import Player
    from ..music.sources import TrackMeta


def format_duration(seconds: float | int | None) -> str:
    if seconds is None or seconds <= 0:
        return "LIVE"
    s = int(seconds)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def progress_bar(position: float, total: float | int | None, width: int = 18) -> str:
    if total is None or total <= 0:
        return "▶ " + "─" * width + " (LIVE)"
    pos = max(0.0, min(position, total))
    ratio = pos / total
    head = max(0, min(width - 1, int(ratio * (width - 1))))
    bar = "━" * head + "●" + "─" * (width - head - 1)
    return f"▶ {bar}"


def _truncate(text: str, limit: int = 60) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def now_playing_embed(player: "Player", config: Config) -> Embed:
    p = player
    cur = p.current
    if cur is None:
        embed = Embed(
            title="Nothing playing",
            description="The queue is empty. Use `/play` or `!play` to add a song.",
            color=config.embed_color,
        )
        embed.set_footer(text="Jammy")
        return embed

    pos = p.position()
    total = p.total()
    bar = progress_bar(pos, total)
    time_str = f"`{format_duration(pos)}` / `{format_duration(total)}`"

    state = "⏸ Paused" if p.is_paused() else "▶ Playing"
    loop_icon = {"off": "", "track": " 🔂", "queue": " 🔁"}[p.loop.value]
    autoplay_icon = " ✨" if p.autoplay else ""

    title = cur.display
    if len(p.queue) == 0 and not p.autoplay:
        status_line = f"{state}{loop_icon}{autoplay_icon}"
    else:
        status_line = f"{state}{loop_icon}{autoplay_icon}"

    embed = Embed(
        title="🎵 Now Playing",
        description=f"**[{_truncate(title, 80)}]({cur.webpage_url or cur.spotify_url or 'https://youtube.com'})**",
        color=config.embed_color,
    )
    if cur.thumbnail:
        embed.set_thumbnail(url=cur.thumbnail)

    embed.add_field(name="Status", value=status_line, inline=True)
    embed.add_field(name="Volume", value=f"🔊 {p.volume}%", inline=True)
    embed.add_field(name="Requested by", value=cur.requester_name or "—", inline=True)

    embed.add_field(name="Progress", value=f"{bar}\n{time_str}", inline=False)

    if p.queue:
        lines = []
        for i, m in enumerate(p.queue[: config.queue_page_size], start=1):
            dur = format_duration(m.duration) if m.duration else "—"
            lines.append(f"`{i:>2}.` {_truncate(m.display, 50)} · `{dur}`")
        desc = "\n".join(lines)
        if len(p.queue) > config.queue_page_size:
            desc += f"\n… and **{len(p.queue) - config.queue_page_size}** more in queue"
        embed.add_field(name=f"📜 Up next ({len(p.queue)})", value=desc[:1024], inline=False)
    else:
        embed.add_field(name="📜 Up next", value="*Queue is empty*" + (" — autoplay will suggest songs" if p.autoplay else ""), inline=False)

    embed.set_footer(text=f"Jammy · {p.loop_label} · {p.autoplay_label}")
    embed.timestamp = dt.datetime.now(dt.timezone.utc)
    return embed


def queue_embed(player: "Player", config: Config, page: int = 0) -> tuple[Embed, int, int]:
    queue = player.queue
    page_size = config.queue_page_size
    total_pages = max(1, (len(queue) + page_size - 1) // page_size) if queue else 1
    page = max(0, min(page, total_pages - 1))
    start = page * page_size
    page_items = queue[start : start + page_size]

    embed = Embed(title="📜 Queue", color=config.embed_color)
    if player.current:
        embed.add_field(
            name="▶ Now playing",
            value=f"**{_truncate(player.current.display, 70)}**\nrequested by {player.current.requester_name or '—'}",
            inline=False,
        )

    if not queue:
        embed.description = "*The queue is empty.*"
    else:
        lines = []
        for offset, m in enumerate(page_items, start=start + 1):
            dur = format_duration(m.duration) if m.duration else "—"
            lines.append(f"`{offset:>3}.` {_truncate(m.display, 55)} · `{dur}` · {m.requester_name or '—'}")
        embed.description = "\n".join(lines) or "*Empty page*"
        total_dur = sum((m.duration or 0) for m in queue)
        embed.set_footer(text=f"Page {page + 1}/{total_pages} · {len(queue)} tracks · ~{format_duration(total_dur)} total")
    return embed, page, total_pages


def added_embed(metas: list["TrackMeta"], label: str, config: Config) -> Embed:
    if len(metas) == 1:
        m = metas[0]
        embed = Embed(
            title="✅ Added to queue",
            description=f"**{_truncate(m.display, 80)}**\nfrom *{label}*",
            color=config.embed_color,
        )
        if m.thumbnail:
            embed.set_thumbnail(url=m.thumbnail)
        embed.set_footer(text=f"Requested by {m.requester_name or '—'}")
        return embed
    total_dur = sum((m.duration or 0) for m in metas)
    first = metas[0].display
    embed = Embed(
        title=f"✅ Added {len(metas)} tracks",
        description=f"**{label}**\nStarting with *{_truncate(first, 70)}*\nTotal duration ~{format_duration(total_dur)}",
        color=config.embed_color,
    )
    embed.set_footer(text=f"Requested by {metas[0].requester_name or '—'}")
    return embed


def history_embed(rows, config: Config, kind: str = "commands") -> Embed:
    embed = Embed(title="🕘 History", color=config.embed_color)
    if kind == "commands":
        if not rows:
            embed.description = "*No command history yet.*"
            return embed
        lines = []
        for r in rows:
            ok = "✅" if r["success"] else "❌"
            args = f" `{r['args']}`" if r["args"] else ""
            ts = r["ts"].split("T")[1][:5]
            lines.append(f"`{ts}` {ok} **/{r['command']}**{args} — {r['user_name']}")
        embed.description = "\n".join(lines)[:4096]
        embed.set_footer(text="Most recent first")
    else:  # songs
        if not rows:
            embed.description = "*No song history yet.*"
            return embed
        lines = []
        for r in rows:
            ts = r["played_at"].split("T")[1][:5]
            by = f" — {r['requester_name']}" if r["requester_name"] else ""
            lines.append(f"`{ts}` {_truncate(r['title'], 55)}{by}")
        embed.description = "\n".join(lines)[:4096]
        embed.set_footer(text="Most recent first")
    return embed


def error_embed(message: str, config: Config) -> Embed:
    return Embed(title="⚠️ Error", description=message, color=config.embed_error_color)


def success_embed(message: str, config: Config) -> Embed:
    return Embed(description=message, color=config.embed_color)


class QueueView(View):
    def __init__(self, player: "Player", config: Config, page: int = 0, owner: int | None = None) -> None:
        super().__init__(timeout=120)
        self.player = player
        self.config = config
        self.page = page
        self.owner = owner

    async def interaction_check(self, interaction: Interaction) -> bool:
        return True

    async def _render(self, interaction: Interaction) -> None:
        embed, page, total = queue_embed(self.player, self.config, self.page)
        self.page = page
        self.children[1].disabled = page <= 0
        self.children[2].disabled = page >= total - 1
        await interaction.response.edit_message(embed=embed, view=self)

    @button(label="◀ Prev", style=discord.ButtonStyle.secondary)
    async def prev(self, interaction: Interaction, _: discord.ui.Button) -> None:
        self.page = max(0, self.page - 1)
        await self._render(interaction)

    @button(label="Refresh", style=discord.ButtonStyle.primary)
    async def refresh(self, interaction: Interaction, _: discord.ui.Button) -> None:
        await self._render(interaction)

    @button(label="Next ▶", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: Interaction, _: discord.ui.Button) -> None:
        self.page = self.page + 1
        await self._render(interaction)
