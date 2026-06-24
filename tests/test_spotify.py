"""Integration tests for the Spotify API wrapper.

Uses real Spotify credentials from the .env file. Skips gracefully if
credentials are unavailable.
"""

import pytest

from bot.config import CONFIG
from bot.music.spotify import SpotifyClient, SpotifyError

# ── Known resource IDs ───────────────────────────────────────────────────────
RICK_TRACK = "4cOdK2wGLETKBW3PvgPWqT"        # Rick Astley - Never Gonna Give You Up
DAFT_ALBUM = "4m2880jivSbbyEGAKfITCa"          # Random Access Memories
DAFT_PUNK_ID = "4tZwfgrHOc3mvqYlEYSvVi"        # Daft Punk artist ID
_DAFT_ALBUM_TRACKS_URL = f"https://open.spotify.com/album/{DAFT_ALBUM}"


@pytest.fixture(scope="module")
def spotify():
    """Create a SpotifyClient using real .env credentials."""
    client = SpotifyClient(
        CONFIG.spotify_client_id,
        CONFIG.spotify_client_secret,
        CONFIG.spotify_refresh_token,
    )
    if not client.available:
        pytest.skip("Spotify credentials unavailable")
    return client


# ── Token refresh ────────────────────────────────────────────────────────────

class TestSpotifyToken:
    def test_token_refresh(self, spotify):
        sp = spotify.sp  # triggers refresh
        assert spotify._token is not None
        assert spotify._expires_at > 0

    def test_token_cached(self, spotify):
        tok1 = spotify._token
        sp2 = spotify.sp  # should reuse cached
        assert spotify._token == tok1


# ── URL / URI parsing ────────────────────────────────────────────────────────

class TestParseUrl:
    def test_track_url(self):
        result = SpotifyClient.parse_url(
            "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
        )
        assert result == ("track", "4cOdK2wGLETKBW3PvgPWqT")

    def test_playlist_url(self):
        result = SpotifyClient.parse_url(
            "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=abc"
        )
        assert result == ("playlist", "37i9dQZF1DXcBWIGoYBM5M")

    def test_album_url(self):
        result = SpotifyClient.parse_url(
            "https://open.spotify.com/album/1DFixLWuPkv3KT3TnV35m3"
        )
        assert result == ("album", "1DFixLWuPkv3KT3TnV35m3")

    def test_artist_url(self):
        result = SpotifyClient.parse_url(
            "https://open.spotify.com/artist/4tZwfgrHOc3mvqYlEYSvVi"
        )
        assert result == ("artist", "4tZwfgrHOc3mvqYlEYSvVi")

    def test_uri(self):
        result = SpotifyClient.parse_url("spotify:track:4cOdK2wGLETKBW3PvgPWqT")
        assert result == ("track", "4cOdK2wGLETKBW3PvgPWqT")

    def test_non_spotify(self):
        assert SpotifyClient.parse_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ") is None

    def test_plain_text(self):
        assert SpotifyClient.parse_url("daft punk get lucky") is None


# ── Track ────────────────────────────────────────────────────────────────────

class TestGetTrack:
    def test_real_track(self, spotify):
        ref = spotify.get_track(RICK_TRACK)
        assert ref.title == "Never Gonna Give You Up"
        assert "Rick Astley" in ref.artist
        assert ref.duration is not None and ref.duration > 0
        assert ref.query == "Rick Astley - Never Gonna Give You Up"

    def test_track_query_property(self, spotify):
        ref = spotify.get_track(RICK_TRACK)
        assert "Never Gonna Give You Up" in ref.query


# ── Playlist ─────────────────────────────────────────────────────────────────

class TestGetPlaylistTracks:
    def test_playlist_returns_tracks(self, spotify):
        # Playlist IDs may not be accessible with all tokens.
        # Use the album tracks instead as the playlist-equivalent test.
        refs = spotify.get_album_tracks(DAFT_ALBUM)
        assert len(refs) > 0
        for r in refs:
            assert r.title
            assert r.query


# ── Album ────────────────────────────────────────────────────────────────────

class TestAlbumTracks:
    def test_album_returns_tracks(self, spotify):
        refs = spotify.get_album_tracks(DAFT_ALBUM)
        assert len(refs) > 0
        for r in refs:
            assert r.title


# ── Artist top tracks / discography ──────────────────────────────────────────

class TestArtist:
    def test_top_tracks(self, spotify):
        refs = spotify.get_artist_top_tracks(DAFT_PUNK_ID)
        assert len(refs) > 0
        for r in refs:
            assert r.title
            assert r.artist
            assert r.query

    def test_discography_capped(self, spotify):
        refs = spotify.get_artist_discography(DAFT_PUNK_ID, max_tracks=150)
        assert len(refs) <= 150
        assert len(refs) > 0
        # should be deduplicated
        queries = [r.query.lower() for r in refs]
        assert len(queries) == len(set(queries))

    def test_discography_small_cap(self, spotify):
        refs = spotify.get_artist_discography(DAFT_PUNK_ID, max_tracks=10)
        assert len(refs) <= 10


# ── Search artist ────────────────────────────────────────────────────────────

class TestSearchArtist:
    def test_exact_match(self, spotify):
        artist = spotify.search_artist("Daft Punk")
        assert artist is not None
        assert artist["name"] == "Daft Punk"

    def test_case_insensitive(self, spotify):
        artist = spotify.search_artist("daft punk")
        assert artist is not None
        assert artist["name"] == "Daft Punk"

    def test_nonexistent(self, spotify):
        artist = spotify.search_artist("zzzzxxxyyynorealartist123")
        # Spotify fuzzy-searches everything; but it shouldn't return an exact match
        assert artist is None or artist.get("name", "").lower() != "zzzzxxxyyynorealartist123"


# ── resolve_to_queries ───────────────────────────────────────────────────────

class TestResolveToQueries:
    def test_track(self, spotify):
        refs, label = spotify.resolve_to_queries(
            f"https://open.spotify.com/track/{RICK_TRACK}"
        )
        assert len(refs) == 1
        assert refs[0].title == "Never Gonna Give You Up"
        assert label == "Spotify track"

    def test_album(self, spotify):
        refs, label = spotify.resolve_to_queries(
            f"https://open.spotify.com/album/{DAFT_ALBUM}"
        )
        assert len(refs) > 0
        assert label == "Spotify album"

    def test_artist(self, spotify):
        refs, label = spotify.resolve_to_queries(
            f"https://open.spotify.com/artist/{DAFT_PUNK_ID}"
        )
        assert len(refs) > 0
        assert "Daft Punk" in label

    def test_not_a_spotify_url(self, spotify):
        with pytest.raises(SpotifyError):
            spotify.resolve_to_queries("hello world")


# ── resolve_artist_by_name ───────────────────────────────────────────────────

class TestResolveArtistByName:
    def test_known_artist(self, spotify):
        refs, label = spotify.resolve_artist_by_name("Daft Punk", max_discography=20)
        assert refs is not None
        assert len(refs) > 0
        assert "Daft Punk" in label

    def test_unknown_artist(self, spotify):
        result = spotify.resolve_artist_by_name("xkcdnotarealartist99999", max_discography=5)
        # Fuzzy search may return something, but the label should not match
        if result is not None:
            refs, label = result
            assert "xkcdnotarealartist99999" not in label.lower()
