"""Tests for the SQLite persistence layer."""

import pytest


@pytest.mark.asyncio
class TestDatabase:
    async def test_connect_creates_tables(self, temp_db):
        """The schema should create command_history, song_history, guild_settings, favorites."""
        db = temp_db
        tables = await db.conn.execute_fetchall(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        names = [r[0] for r in tables]
        assert "command_history" in names
        assert "song_history" in names
        assert "guild_settings" in names
        assert "favorites" in names

    async def test_log_command(self, temp_db):
        await temp_db.log_command("g1", "c1", "u1", "natya", "play", "daft punk", success=True)
        rows = await temp_db.get_command_history("g1")
        assert len(rows) == 1
        assert rows[0]["command"] == "play"
        assert rows[0]["user_name"] == "natya"
        assert rows[0]["success"] == 1
        assert rows[0]["args"] == "daft punk"

    async def test_log_command_failure(self, temp_db):
        await temp_db.log_command("g1", "c1", "u2", "bob", "skip", "", success=False)
        rows = await temp_db.get_command_history("g1")
        assert rows[0]["success"] == 0

    async def test_log_song(self, temp_db):
        await temp_db.log_song("g1", "Get Lucky", "https://youtu.be/xyz", "Spotify", 248, "u1", "natya")
        rows = await temp_db.get_song_history("g1")
        assert len(rows) == 1
        assert rows[0]["title"] == "Get Lucky"
        assert rows[0]["source"] == "Spotify"
        assert rows[0]["requester_name"] == "natya"
        assert rows[0]["duration"] == 248

    async def test_command_history_most_recent_first(self, temp_db):
        for i in range(5):
            await temp_db.log_command("g2", "c1", "u1", "a", "play", f"song{i}")
        rows = await temp_db.get_command_history("g2", limit=3)
        assert len(rows) == 3
        assert rows[0]["args"] == "song4"
        assert rows[2]["args"] == "song2"

    async def test_command_history_offset(self, temp_db):
        for i in range(10):
            await temp_db.log_command("g3", "c1", "u1", "a", "play", f"s{i}")
        rows = await temp_db.get_command_history("g3", limit=3, offset=5)
        assert len(rows) == 3
        # order: newest first, so offset 5 skips newest 5 → entries 4,3,2
        assert rows[0]["args"] == "s4"

    async def test_song_history_offset(self, temp_db):
        for i in range(10):
            await temp_db.log_song("g4", f"Song {i}", f"url{i}", "YouTube", 200, "u1", "natya")
        rows = await temp_db.get_song_history("g4", limit=3, offset=5)
        assert len(rows) == 3

    async def test_top_songs(self, temp_db):
        for _ in range(5):
            await temp_db.log_song("g5", "Hit", "url", "YouTube", 200, "u1", "a")
        await temp_db.log_song("g5", "Flop", "url2", "YouTube", 200, "u1", "a")
        rows = await temp_db.get_top_songs("g5", limit=5)
        assert len(rows) == 2
        assert rows[0]["title"] == "Hit"
        assert rows[0]["plays"] == 5
        assert rows[1]["title"] == "Flop"
        assert rows[1]["plays"] == 1

    async def test_get_settings_defaults(self, temp_db):
        s = await temp_db.get_settings("new-guild")
        assert s["volume"] == 50
        assert s["autoplay"] is True
        assert s["dj_role_id"] is None
        assert s["prefix"] == "!"

    async def test_upsert_setting_volume(self, temp_db):
        await temp_db.upsert_setting("g6", volume=80)
        s = await temp_db.get_settings("g6")
        assert s["volume"] == 80
        assert s["autoplay"] is True  # unchanged

    async def test_upsert_setting_autoplay(self, temp_db):
        await temp_db.upsert_setting("g7", autoplay=0)
        s = await temp_db.get_settings("g7")
        assert s["autoplay"] is False

    async def test_upsert_setting_dj_role_id(self, temp_db):
        await temp_db.upsert_setting("g8", dj_role_id=999888777)
        s = await temp_db.get_settings("g8")
        assert s["dj_role_id"] == 999888777

    async def test_upsert_setting_prefix(self, temp_db):
        await temp_db.upsert_setting("g9", prefix="?")
        s = await temp_db.get_settings("g9")
        assert s["prefix"] == "?"

    async def test_upsert_updates_existing(self, temp_db):
        await temp_db.upsert_setting("g10", volume=70, autoplay=0)
        await temp_db.upsert_setting("g10", volume=90)
        s = await temp_db.get_settings("g10")
        assert s["volume"] == 90
        assert s["autoplay"] is False  # retained from first upsert

    async def test_add_favorite(self, temp_db):
        ok = await temp_db.add_favorite("u1", "g1", "Song A", "https://y")
        assert ok is True

    async def test_add_favorite_duplicate(self, temp_db):
        await temp_db.add_favorite("u1", "g1", "Song A", "https://y")
        ok = await temp_db.add_favorite("u1", "g1", "Song A", "https://y")
        assert ok is False

    async def test_get_favorites(self, temp_db):
        await temp_db.add_favorite("u1", "g1", "A", "url-a")
        await temp_db.add_favorite("u1", "g1", "B", "url-b")
        rows = await temp_db.get_favorites("u1", "g1")
        assert len(rows) == 2
        assert rows[0]["title"] == "B"  # newest first

    async def test_favorites_scoped_to_guild(self, temp_db):
        await temp_db.add_favorite("u1", "g1", "A", "url")
        await temp_db.add_favorite("u1", "g2", "B", "url2")
        rows = await temp_db.get_favorites("u1", "g1")
        assert len(rows) == 1
        assert rows[0]["title"] == "A"

    async def test_favorites_scoped_to_user(self, temp_db):
        await temp_db.add_favorite("u1", "g1", "A", "url")
        await temp_db.add_favorite("u2", "g1", "B", "url")
        rows = await temp_db.get_favorites("u1", "g1")
        assert len(rows) == 1
        assert rows[0]["title"] == "A"

    async def test_history_isolated_per_guild(self, temp_db):
        await temp_db.log_command("guild-a", "c1", "u1", "a", "play", "q")
        await temp_db.log_command("guild-b", "c2", "u2", "b", "stop", "")
        rows_a = await temp_db.get_command_history("guild-a")
        rows_b = await temp_db.get_command_history("guild-b")
        assert len(rows_a) == 1
        assert rows_a[0]["command"] == "play"
        assert len(rows_b) == 1
        assert rows_b[0]["command"] == "stop"
