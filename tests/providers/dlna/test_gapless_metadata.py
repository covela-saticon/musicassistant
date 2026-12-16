"""Regression tests for DLNA live-source metadata handoff."""

import time
from dataclasses import replace
from unittest.mock import MagicMock

from music_assistant_models.enums import MediaType
from music_assistant_models.player import PlayerMedia
from music_assistant_models.streamdetails import StreamMetadata

from music_assistant.helpers.upnp import create_didl_metadata
from music_assistant.models.plugin import PluginProvider
from music_assistant.providers.dlna.constants import CONF_COMBINE_ARTIST_TITLE
from music_assistant.providers.dlna.gapless_source import GaplessAudioSource, _Segment
from music_assistant.providers.spotify_connect.provider import SpotifyConnectProvider


def _source() -> GaplessAudioSource:
    player = MagicMock()
    player.get_config_value.return_value = True
    player.mass.streams.base_url = "http://ma:8097"
    media = PlayerMedia(
        uri="http://ma:8097/live.flac",
        media_type=MediaType.AUDIO_SOURCE,
        title="Source",
        artist="Old artist",
        image_url="http://ma/old.jpg",
    )
    session = MagicMock()
    session.stream_metadata = StreamMetadata(
        uri="spotify:track:one",
        title="Title",
        artist="Artist",
        album="Album",
        image_url="http://ma/cover.jpg",
        duration=180,
        elapsed_time=20,
    )
    return GaplessAudioSource(player, media, session, None, MagicMock(), MagicMock(), [])


def test_same_display_fields_different_tracks() -> None:
    """Track URI distinguishes tracks whose displayed metadata is identical."""
    source = _source()
    assert source.first.source_track_uri == "spotify:track:one"
    assert source.first.media.stream_duration == 160
    assert source._track_changed(source.first, source.first.media, "spotify:track:two")


def test_same_track_correction_does_not_cut_stream() -> None:
    """A correction or transient missing URI is not a new audio item."""
    source = _source()
    updated = replace(source.first.media, title="Corrected", image_url="http://ma/new.jpg")
    assert not source._track_changed(source.first, updated, "spotify:track:one")
    assert not source._track_changed(source.first, updated, None)


def test_fallback_identity_before_uri_known() -> None:
    """Recognize a new title if the source has never supplied a track URI."""
    source = _source()
    segment = _Segment("http://ma/live.flac", source.first.media, "id")
    assert source._track_changed(segment, replace(segment.media, title="Next"), None)
    assert not source._track_changed(segment, segment.media, "spotify:track:one")
    assert segment.source_track_uri == "spotify:track:one"


def test_metadata_snapshot_no_stale_cover_or_artist() -> None:
    """A new track with missing artwork or artist must not inherit old values."""
    source = _source()
    source.session.stream_metadata = StreamMetadata(uri="spotify:track:two", title="Next")
    snapshot = source._metadata()
    assert snapshot is not None
    media, uri = snapshot
    assert uri == "spotify:track:two"
    assert media.title == "Next"
    assert media.artist is None
    assert media.image_url is None
    assert media.uri == source.media.uri


def test_cached_metadata_used_until_session_reports() -> None:
    """Use the provider cache both initially and during playback."""
    source = _source()
    source.session.stream_metadata = None
    provider = MagicMock(spec=PluginProvider)
    source.mass.get_provider.return_value = provider
    provider.get_cached_audio_source_metadata.return_value = StreamMetadata(
        uri="spotify:track:two", title="Next"
    )
    snapshot = source._metadata()
    assert snapshot is not None
    assert snapshot[1] == "spotify:track:two"
    provider.get_cached_audio_source_metadata.return_value = None
    assert source._metadata() is None


def test_flac_comments_match_display_title() -> None:
    """Keep title formatting consistent between DIDL and FLAC tags."""
    source = _source()
    assert source._flac_tags(source.first.media) == [
        "-metadata",
        "title=Artist - Title",
        "-metadata",
        "artist=Artist",
        "-metadata",
        "album=Album",
    ]
    source.player.get_config_value.assert_called_with(CONF_COMBINE_ARTIST_TITLE, False)
    source.player.get_config_value.return_value = False
    assert "title=Title" in source._flac_tags(source.first.media)


def test_group_queue_item_identity() -> None:
    """Queue identity remains authoritative for non-Spotify group playback."""
    source = _source()
    source.group = MagicMock()
    source.session = None
    segment = _Segment(
        "http://ma/live.flac", replace(source.first.media, queue_item_id="one"), "id"
    )
    assert not source._track_changed(segment, replace(segment.media, title="Corrected"), None)
    assert source._track_changed(segment, replace(segment.media, queue_item_id="two"), None)

def test_initial_didl_contains_full_metadata() -> None:
    """Deliver title, artist, album and artwork without exposing the source URI."""
    source = _source()
    didl = create_didl_metadata(
        source.first.media,
        source.first.url,
        combine_artist=True,
        include_stream_metadata=True,
        unicode_text=True,
        live_track_id=source.first.item_id,
    )
    assert "<dc:title>Artist - Title</dc:title>" in didl
    assert "<upnp:artist>Artist</upnp:artist>" in didl
    assert "<upnp:album>Album</upnp:album>" in didl
    assert "<upnp:albumArtURI>http://ma/cover.jpg</upnp:albumArtURI>" in didl
    assert 'duration="00:02:40"' in didl
    assert "spotify:track:" not in didl


def _upcoming() -> StreamMetadata:
    return StreamMetadata(
        uri="spotify:track:two",
        title="Next",
        artist="Artist",
        album="Album",
        image_url="http://ma/next.jpg",
        duration=200,
    )


def test_precue_only_near_track_boundary() -> None:
    """Metadata can be prepared early, but only near the predicted end."""
    source = _source()
    provider = MagicMock(spec=SpotifyConnectProvider)
    source.mass.get_provider.return_value = provider
    provider.get_cached_next_track_metadata.return_value = _upcoming()
    current = source.session.stream_metadata
    current.elapsed_time_last_updated = int(time.time())
    assert source._precue_metadata(source.first) is None
    current.elapsed_time = 178
    assert source._precue_metadata(source.first) == (
        provider.get_cached_next_track_metadata.return_value
    )
    provider.get_cached_next_track_metadata.return_value.image_url = None
    assert source._precue_metadata(source.first) is None


def test_precue_waits_for_real_transition() -> None:
    """Do not end the current stream or release an early GET on a prediction."""
    source = _source()
    candidate = source._new_segment(
        source._source_media(_upcoming()), "spotify:track:two", precued=True
    )
    assert not candidate.confirmed.is_set()
    assert source._confirm_precue(source.first, candidate) is None
    assert not candidate.confirmed.is_set()
    actual = _upcoming()
    actual.title = "Actual title"
    source.session.stream_metadata = actual
    assert source._confirm_precue(source.first, candidate) is True
    assert candidate.confirmed.is_set()
    assert candidate.media.title == "Actual title"


def test_skip_discards_wrong_precue() -> None:
    """Skipping to another URI cannot route its samples into the predicted track."""
    source = _source()
    candidate = source._new_segment(
        source._source_media(_upcoming()), "spotify:track:two", precued=True
    )
    source.session.stream_metadata = StreamMetadata(uri="spotify:track:three", title="Skip")
    assert source._confirm_precue(source.first, candidate) is False
    assert not candidate.confirmed.is_set()
    source._discard_segment(candidate)
    assert candidate.discarded and candidate.confirmed.is_set()
    assert candidate.url.removeprefix(source.mass.streams.base_url) not in source._segments


def test_cached_queue_is_scoped_to_current_track() -> None:
    """An old queue snapshot must never supply a candidate for another track."""
    provider = MagicMock()
    daemon = MagicMock()
    provider._daemons = {"source": daemon}
    daemon.spotify_session_active = True
    daemon.backend.supports_queue_control = True
    daemon.stream_metadata.uri = "spotify:track:one"
    daemon.queue_track_uri = "spotify:track:one"
    daemon.next_track_metadata = MagicMock(
        track_uri="spotify:track:two",
        title="Next",
        artist="Artist",
        album="Album",
        image_url="http://ma/next.jpg",
        duration=200,
    )
    get_next = SpotifyConnectProvider.get_cached_next_track_metadata
    next_track = get_next(provider, "source", "spotify:track:one")
    assert next_track is not None
    assert next_track.uri == "spotify:track:two"
    assert get_next(provider, "source", "spotify:track:wrong") is None
    daemon.spotify_session_active = False
    assert get_next(provider, "source", "spotify:track:one") is None
