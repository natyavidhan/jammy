# Jammy

A high-quality Discord music bot that streams audio to voice channels. Accepts YouTube links, Spotify links, playlist URLs, channel URLs, artist names, and plain-text search queries.

## Features

- **Multi-source input** -- YouTube (videos, playlists, channels), Spotify (tracks, albums, artists, playlists), plain-text search
- **Artist discography** -- `/artist <name>` pulls an artist's full catalog from Spotify and queues it
- **High-quality audio** -- `bestaudio` stream fed through a 320 kbps Opus encoder
- **Live now-playing embed** -- progress bar, current track info, upcoming queue, refreshed automatically
- **Queue management** -- shuffle, clear, remove by position, paginated queue view
- **Playback controls** -- play, pause, resume, skip, previous, stop, seek, forward, rewind
- **Loop modes** -- off, track, queue
- **Autoplay** -- auto-queues related songs when the queue empties (YouTube radio mix); toggleable
- **Volume control** -- 0 to 150%, persisted per server
- **Vote-skip** -- non-DJs can vote to skip; configurable ratio
- **DJ role** -- `/setdj` restricts control commands to a specific role
- **Command history** -- every command and song is logged to SQLite; viewable via `/history`, `/recent`, `/stats`
- **Favorites** -- save and list favorite songs per user per server
- **Auto-leave** -- disconnects after 5 minutes alone in a voice channel
- **Per-server prefix** -- `/prefix <char>` changes the text-command prefix
- **Hybrid commands** -- every command works as both a slash command and a text-prefix command
- **Docker support** -- `Dockerfile` and `docker-compose.yml` included

## Prerequisites

- Python 3.12+ (3.13 recommended)
- FFmpeg (`ffmpeg` on PATH)
- A [Discord bot token](https://discord.com/developers/applications)
- [Spotify API credentials](https://developer.spotify.com/dashboard) (optional but recommended)

### Discord intents

Enable **Message Content** under your app's Privileged Gateway Intents in the Discord Developer Portal. This is required for prefix commands (slash commands work without it).

Bot invite URL (replace `CLIENT_ID`):

```
https://discord.com/api/oauth2/authorize?client_id=CLIENT_ID&permissions=36700160&scope=bot%20applications.commands
```

## Setup

### 1. Clone and configure

```bash
git clone <repo-url> && cd jammy
cp .env.example .env
```

Edit `.env`:

```env
BOT_TOKEN=your_discord_bot_token_here
CLIENT_ID=your_spotify_client_id
CLIENT_SECRET=your_spotify_client_secret
REFRESH_TOKEN=                    # optional
PREFIX=!
DEFAULT_VOLUME=50
```

### 2. Run

**Local (venv):**

```bash
./run.sh
```

**Docker:**

```bash
docker compose up -d --build
```

## Commands

Every command is available as both a slash command (`/play`) and a prefix command (`!play`).

### Playback

| Command | Description |
|---|---|
| `play <query>` | Queue a song, playlist, or artist (any source) |
| `playnext <query>` | Same inputs, inserted at the front of the queue |
| `artist <name>` | Queue a Spotify artist's full discography |
| `search <query>` | Search YouTube and pick from a dropdown menu |
| `join` | Make the bot join your voice channel |
| `leave` | Stop playback and disconnect |

### Control

| Command | Description |
|---|---|
| `pause` | Pause the current track |
| `resume` | Resume playback |
| `skip` | Vote to skip (DJs force-skip) |
| `previous` | Replay the last track |
| `stop` | Stop and clear the queue (stays in channel) |
| `seek <pos>` | Seek to a position (seconds or `mm:ss`) |
| `forward <sec>` | Skip forward by seconds |
| `rewind <sec>` | Rewind by seconds |
| `volume <0-150>` | Set playback volume |

### Queue

| Command | Description |
|---|---|
| `queue [page]` | Show the queue (paginated) |
| `nowplaying` / `np` | Show the current track and upcoming queue |
| `shuffle` | Shuffle the queue |
| `clear` | Clear the queue (keeps current track) |
| `remove <index>` | Remove a track by position (1-based) |
| `loop [off/track/queue]` | Set loop mode (no argument cycles through modes) |
| `autoplay [on/off]` | Toggle related-song autoplay |

### Library & stats

| Command | Description |
|---|---|
| `save` | Save the current song to your favorites |
| `favorites` | List your saved songs |
| `history [commands/songs] [page]` | Browse command or song history |
| `recent` | Recently played songs |
| `stats` | Top 10 played songs in the server |

### Admin (requires Manage Server)

| Command | Description |
|---|---|
| `setdj [role]` | Set/clear the DJ role |
| `prefix <char>` | Change the prefix for this server |
| `clearhistory` | Delete the server's command and song history |

### Other

| Command | Description |
|---|---|
| `help` | Show all commands |
| `ping` | Show bot latency |

## Testing

```bash
.venv/bin/pip install pytest pytest-asyncio
.venv/bin/python -m pytest tests/ -v
```

Tests cover the database layer, embed builders, permissions, Spotify wrapper, YouTube extraction, input resolver, and player logic (176 test cases). Spotify and YouTube tests use real API credentials from `.env` and require network access.

## License

MIT
