"""Tests for metadata snapshots and compatible DLNA display titles."""

from unittest.mock import MagicMock

import pytest
from music_assistant_models.enums import MediaType
from music_assistant_models.player import PlayerMedia
from music_assistant_models.streamdetails import StreamMetadata

from music_assistant.helpers.playback_metadata import display_title, resolve_playback_metadata
from music_assistant.helpers.upnp import create_didl_metadata
from music_assistant.models.plugin import PluginProvider


@pytest.mark.parametrize("kind", [MediaType.RADIO, MediaType.AUDIO_SOURCE, MediaType.FLOW_STREAM])
def test_didl_continuous_metadata(kind: MediaType) -> None:
    """A display change retains stream class, flags and an unknown duration."""
    media = PlayerMedia(
        uri="http://server/stream.flac",
        media_type=kind,
        title="Rock & Soul",
        artist="Björk",
        album="Debut",
        image_url="http://server/cover.jpg",
    )
    xml = create_didl_metadata(media, combine_artist=True, include_stream_metadata=True)
    assert "<dc:title>Bj&#246;rk - Rock &amp; Soul</dc:title>" in xml
    assert "<upnp:artist>Bj&#246;rk</upnp:artist>" in xml
    assert "<dc:creator>Bj&#246;rk</dc:creator>" in xml
    assert "<upnp:album>Debut</upnp:album>" in xml
    assert "<upnp:albumArtURI>http://server/cover.jpg</upnp:albumArtURI>" in xml
    assert "audioBroadcast" in xml
    assert "DLNA.ORG_FLAGS=01700000000000000000000000000000" in xml
    assert 'duration="' not in xml
    assert media.title == "Rock & Soul"
    assert "<dc:title>Rock &amp; Soul</dc:title>" in create_didl_metadata(media)
    assert "<upnp:artist>" not in create_didl_metadata(media)


@pytest.mark.parametrize(
    ("title", "artist", "expected"),
    [
        ("My Song", "Artist", "Artist - My Song"),
        ("Artist - My Song", "Artist", "Artist - My Song"),
        ("COSMO", None, "COSMO"),
        ("Artist", "Artist", "Artist"),
        ("", "Artist", ""),
    ],
)
def test_display_title(title: str, artist: str | None, expected: str) -> None:
    """No duplicated artist, invented artist or source title."""
    media = PlayerMedia(uri="test", title=title, artist=artist)
    assert display_title(media, True) == expected
    assert display_title(media) == title


def test_radio_uses_already_loaded_metadata() -> None:
    """Metadata can be attached without modifying the source or duration."""
    media = PlayerMedia(
        uri="radio://cosmo",
        media_type=MediaType.RADIO,
        title="COSMO",
        source_id="queue",
        queue_item_id="item",
        queue_session_id="session",
    )
    mass = MagicMock()
    metadata = StreamMetadata(title="My Song", artist="Artist", duration=123)
    mass.player_queues.get_item.return_value.streamdetails.stream_metadata = metadata
    result = resolve_playback_metadata(mass, media)
    assert result.title == "My Song"
    assert result.artist == "Artist"
    assert result.duration is None
    assert result.uri == media.uri
    assert result.queue_session_id == media.queue_session_id
    assert media.title == "COSMO"
    mass.player_queues.get_item.assert_called_once_with("queue", "item")


@pytest.mark.parametrize("cached", [True, False])
def test_audio_source_uses_matching_session_metadata(cached: bool) -> None:
    """Spotify can supply cached metadata before its HTTP stream exists."""
    mass = MagicMock()
    media = PlayerMedia(
        uri="spotify_connect://player",
        media_type=MediaType.AUDIO_SOURCE,
        title="Spotify Connect",
        source_id="player",
        queue_session_id="session",
    )
    session = mass.players.get_audio_source_session.return_value
    session.playback_session_id = "session"
    session.source_id = "spotify"
    session.provider_instance_id = "spotify_instance"
    metadata = StreamMetadata(title="My Song", artist="Artist", album="Album", duration=123)
    session.stream_metadata = None if cached else metadata
    provider = MagicMock(spec=PluginProvider)
    provider.get_cached_audio_source_metadata.return_value = metadata
    mass.get_provider.return_value = provider
    result = resolve_playback_metadata(mass, media)
    assert result.title == "My Song"
    assert result.artist == "Artist"
    assert result.album == "Album"
    assert result.duration is None
    if cached:
        provider.get_cached_audio_source_metadata.assert_called_once_with("spotify")
    else:
        provider.get_cached_audio_source_metadata.assert_not_called()
    session.playback_session_id = "other_session"
    assert resolve_playback_metadata(mass, media) is media


def test_track_didl_keeps_existing_duration_and_flags() -> None:
    """Single track format and playback duration are unaffected."""
    media = PlayerMedia(
        uri="http://server/stream.flac",
        media_type=MediaType.TRACK,
        queue_item_id="item",
        title="Song",
        artist="Artist",
        duration=180,
    )
    xml = create_didl_metadata(media, combine_artist=True)
    assert "<dc:title>Artist - Song</dc:title>" in xml
    assert 'duration="00:03:00"' in xml
    assert "DLNA.ORG_FLAGS=01500000000000000000000000000000" in xml
