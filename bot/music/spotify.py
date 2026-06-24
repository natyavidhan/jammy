"""Spotify API wrapper.

Uses the provided refresh token when available (user grant) and otherwise the
client-credentials flow. Exposes normalized helpers used by the resolver to turn
Spotify URLs / queries into a list of search queries fed to yt-dlp.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Iterable

import requests
import spotipy
from spotipy.exceptions import SpotifyException


URL_RE = re.compile(
    r"open\.spotify\.com/(track|playlist|album|artist)/([A-Za-z0-9]+)",
    re.IGNORECASE,
)
URI_RE = re.compile(r"spotify:(track|playlist|album|artist):([A-Za-z0-9]+)")


@dataclass
class TrackRef:
    title: str
    artist: str
    duration: int | None
    spotify_url: str | None = None

    @property
    def query(self) -> str:
        return f"{self.artist} - {self.title}" if self.artist else self.title


class SpotifyError(Exception):
    pass


class SpotifyClient:
    def __init__(self, client_id: str | None, client_secret: str | None, refresh_token: str | None) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self._token: str | None = None
        self._expires_at: float = 0.0
        self._sp: spotipy.Spotify | None = None

    @property
    def available(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def _refresh(self) -> None:
        if not self.available:
            raise SpotifyError("Spotify credentials not configured")
        if self.refresh_token:
            data = {"grant_type": "refresh_token", "refresh_token": self.refresh_token}
        else:
            data = {"grant_type": "client_credentials"}
        resp = requests.post(
            "https://accounts.spotify.com/api/token",
            data=data,
            auth=(self.client_id, self.client_secret),
            timeout=15,
        )
        if resp.status_code != 200:
            raise SpotifyError(f"Spotify token refresh failed: {resp.status_code} {resp.text}")
        payload = resp.json()
        self._token = payload["access_token"]
        self._expires_at = time.time() + payload.get("expires_in", 3600) - 60
        self._sp = spotipy.Spotify(auth=self._token)
        if "refresh_token" in payload:
            self.refresh_token = payload["refresh_token"]

    @property
    def sp(self) -> spotipy.Spotify:
        if not self._sp or time.time() >= self._expires_at:
            self._refresh()
        return self._sp  # type: ignore[return-value]

    @staticmethod
    def parse_url(text: str) -> tuple[str, str] | None:
        for pattern in (URL_RE, URI_RE):
            m = pattern.search(text)
            if m:
                return m.group(1).lower(), m.group(2)
        return None

    @staticmethod
    def _track_ref(track: dict) -> TrackRef:
        artists = ", ".join(a["name"] for a in track.get("artists", []) if a.get("name"))
        duration = track.get("duration_ms")
        url = track.get("external_urls", {}).get("spotify")
        return TrackRef(
            title=track["name"],
            artist=artists,
            duration=int(duration // 1000) if duration else None,
            spotify_url=url,
        )

    def get_track(self, track_id: str) -> TrackRef:
        track = self.sp.track(track_id)
        return self._track_ref(track)

    def get_playlist_tracks(self, playlist_id: str) -> list[TrackRef]:
        refs: list[TrackRef] = []
        results = self.sp.playlist_items(playlist_id, limit=100)
        while results:
            for item in results["items"]:
                track = item.get("track")
                if track and track.get("type") == "track":
                    refs.append(self._track_ref(track))
            if results.get("next"):
                results = self.sp.next(results)
            else:
                break
        return refs

    def get_album_tracks(self, album_id: str) -> list[TrackRef]:
        album = self.sp.album(album_id)
        artist = ", ".join(a["name"] for a in album.get("artists", []) if a.get("name"))
        refs: list[TrackRef] = []
        results = self.sp.album_tracks(album_id, limit=50)
        while results:
            for item in results["items"]:
                title = item.get("name")
                if not title:
                    continue
                duration = item.get("duration_ms")
                refs.append(TrackRef(
                    title=title,
                    artist=artist,
                    duration=int(duration // 1000) if duration else None,
                ))
            if results.get("next"):
                results = self.sp.next(results)
            else:
                break
        return refs

    def get_artist_top_tracks(self, artist_id: str) -> list[TrackRef]:
        try:
            data = self.sp.artist_top_tracks(artist_id, country="US")
        except SpotifyException:
            try:
                data = self.sp.artist_top_tracks(artist_id)
            except SpotifyException:
                data = {}
        return [self._track_ref(t) for t in data.get("tracks", []) if t.get("name")]

    def get_artist_discography(self, artist_id: str, max_tracks: int = 150) -> list[TrackRef]:
        refs: list[TrackRef] = []
        seen: set[tuple[str, str]] = set()

        def add(ref: TrackRef) -> None:
            key = (ref.artist.lower(), ref.title.lower())
            if key not in seen:
                seen.add(key)
                refs.append(ref)

        for ref in self.get_artist_top_tracks(artist_id):
            add(ref)
            if len(refs) >= max_tracks:
                return refs

        results = self.sp.artist_albums(artist_id, include_groups="album,single,appears_on", limit=50)
        while results and len(refs) < max_tracks:
            for album in results["items"]:
                if len(refs) >= max_tracks:
                    break
                try:
                    for ref in self.get_album_tracks(album["id"]):
                        add(ref)
                        if len(refs) >= max_tracks:
                            break
                except SpotifyException:
                    continue
            if results.get("next") and len(refs) < max_tracks:
                results = self.sp.next(results)
            else:
                break
        return refs

    def search_artist(self, name: str) -> dict | None:
        data = self.sp.search(q=name, type="artist", limit=10)
        artists = data.get("artists", {}).get("items", [])
        if not artists:
            return None
        key = name.strip().lower()
        for a in artists:
            if a.get("name", "").strip().lower() == key:
                return a
        for a in artists:
            n = a.get("name", "").strip().lower()
            if key in n or n in key:
                return a
        return artists[0]

    def resolve_to_queries(self, text: str, *, max_discography: int = 150) -> tuple[list[TrackRef], str]:
        """Return (refs, label) for a spotify url/uri, or raise SpotifyError."""
        parsed = self.parse_url(text)
        if not parsed:
            raise SpotifyError("Not a Spotify URL")
        kind, item_id = parsed
        if kind == "track":
            return [self.get_track(item_id)], "Spotify track"
        if kind == "playlist":
            refs = self.get_playlist_tracks(item_id)
            return refs, "Spotify playlist"
        if kind == "album":
            refs = self.get_album_tracks(item_id)
            return refs, "Spotify album"
        if kind == "artist":
            artist = self.sp.artist(item_id)
            name = artist.get("name", "artist")
            refs = self.get_artist_discography(item_id, max_tracks=max_discography)
            return refs, f"Spotify artist: {name}"
        raise SpotifyError(f"Unsupported Spotify type: {kind}")

    def resolve_artist_by_name(self, name: str, *, max_discography: int = 150) -> tuple[list[TrackRef], str] | None:
        artist = self.search_artist(name)
        if not artist:
            return None
        refs = self.get_artist_discography(artist["id"], max_tracks=max_discography)
        return refs, f"Spotify artist: {artist['name']}"
