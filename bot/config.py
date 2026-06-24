"""Runtime configuration loaded from environment / .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env(name: str, default: str | None = None, *, required: bool = False) -> str | None:
    value = os.getenv(name, default)
    value = value.strip().strip('"').strip("'") if isinstance(value, str) else value
    if required and not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


@dataclass(frozen=True)
class Config:
    bot_token: str
    prefix: str

    spotify_client_id: str | None
    spotify_client_secret: str | None
    spotify_refresh_token: str | None

    default_volume: int
    default_prefix: str
    data_dir: Path
    db_path: Path

    ffmpeg_path: str
    ytdl_verbose: bool

    embed_color: int
    embed_error_color: int

    # Tunables
    queue_page_size: int
    history_page_size: int
    skip_vote_ratio: float
    alone_leave_seconds: int
    search_result_count: int

    @classmethod
    def load(cls) -> "Config":
        token = _env("BOT_TOKEN", required=True)

        spotify_id = _env("CLIENT_ID") or _env("SPOTIPY_CLIENT_ID")
        spotify_secret = _env("CLIENT_SECRET") or _env("SPOTIPY_CLIENT_SECRET")
        spotify_refresh = _env("REFRESH_TOKEN") or _env("SPOTIPY_REFRESH_TOKEN")

        prefix = _env("PREFIX", "!") or "!"
        data_dir = Path(_env("DATA_DIR", str(ROOT / "data")) or (ROOT / "data"))
        data_dir.mkdir(parents=True, exist_ok=True)
        db_path = data_dir / "jammy.db"

        ffmpeg = _env("FFMPEG_PATH", "ffmpeg") or "ffmpeg"

        return cls(
            bot_token=token,
            prefix=prefix,
            spotify_client_id=spotify_id,
            spotify_client_secret=spotify_secret,
            spotify_refresh_token=spotify_refresh,
            default_volume=int(_env("DEFAULT_VOLUME", "50") or 50),
            default_prefix=prefix,
            data_dir=data_dir,
            db_path=db_path,
            ffmpeg_path=ffmpeg,
            ytdl_verbose=_env("YTDLP_VERBOSE", "0") == "1",
            embed_color=0x1DB954,
            embed_error_color=0xE74C3C,
            queue_page_size=10,
            history_page_size=12,
            skip_vote_ratio=float(_env("SKIP_VOTE_RATIO", "0.5") or 0.5),
            alone_leave_seconds=int(_env("ALONE_LEAVE_SECONDS", "300") or 300),
            search_result_count=int(_env("SEARCH_RESULT_COUNT", "5") or 5),
        )


CONFIG = Config.load()
