"""Jammy Discord music bot entrypoint."""

from __future__ import annotations

import asyncio
import logging
import sys

from bot.bot import JammyBot
from bot.config import CONFIG


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        stream=sys.stdout,
    )
    logging.getLogger("discord").setLevel(logging.WARNING)
    logging.getLogger("discord.http").setLevel(logging.WARNING)
    logging.getLogger("discord.voice_state").setLevel(logging.WARNING)

    bot = JammyBot()

    try:
        asyncio.run(bot.start(CONFIG.bot_token))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
