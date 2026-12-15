"""DLNA metadata forwarding without changing transport behavior."""

from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree

import pytest
from music_assistant_models.enums import MediaType
from music_assistant_models.player import PlayerMedia
from music_assistant_models.streamdetails import StreamMetadata

from music_assistant.helpers.upnp import create_didl_metadata

from music_assistant.providers.dlna.constants import CONF_COMBINE_ARTIST_TITLE
from music_assistant.providers.dlna.gapless_source import GaplessAudioSource
from tests.providers.dlna.test_device_state import _mock_device, _player


@pytest.mark.parametrize("combine", [True, False])
async def test_play_media_sends_metadata_to_device(combine: bool) -> None:
    """The renderer receives artist/title/album at its normal play command."""
    device = _mock_device()
    device.async_set_transport_uri = AsyncMock()
    device.async_wait_for_can_play = AsyncMock()
    device.async_play = AsyncMock()
    player = _player(device)
    player._attr_available = True
    url = "http://server/ugp/group.flac?player_id=test"
    player.mass.streams.resolve_stream_url = AsyncMock(return_value=url)
    media = PlayerMedia(
        uri=url,
        media_type=MediaType.FLOW_STREAM,
        title="Song",
        artist="Artist",
        album="Album",
        image_url="http://server/cover.jpg",
        source_id="group",
        queue_session_id="session",
    )
    with (
        patch.object(player, "stop", AsyncMock()) as stop,
        patch.object(player, "get_config_value", return_value=combine) as config,
        patch.object(player, "update_state"),
    ):
        await player.play_media(media)
    config.assert_called_with(CONF_COMBINE_ARTIST_TITLE, False)
    stop.assert_awaited_once()
    device.async_play.assert_awaited_once()
    device.async_set_transport_uri.assert_awaited_once()
    sent_url, title, xml = device.async_set_transport_uri.call_args.args
    assert sent_url == url
    assert title == ("Artist - Song" if combine else "Song")
    assert f"<dc:title>{title}</dc:title>" in xml
    assert "<upnp:artist>Artist</upnp:artist>" in xml
    assert "<upnp:album>Album</upnp:album>" in xml
    assert "<upnp:albumArtURI>http://server/cover.jpg</upnp:albumArtURI>" in xml
    assert "audioBroadcast" in xml
    assert "DLNA.ORG_FLAGS=01700000000000000000000000000000" in xml
    assert 'duration="' not in xml
    assert media.title == "Song"


def test_segment_metadata_uses_duration_and_realtime_flags() -> None:
    """A live track can advertise its duration without claiming a finite byte length."""
    media = PlayerMedia(
        uri="http://server/segment.flac",
        media_type=MediaType.AUDIO_SOURCE,
        title="Song",
        artist="Artist",
        album="Album",
        stream_duration=125,
    )
    xml = create_didl_metadata(media, live_track_id="segment", include_stream_metadata=True)
    res = ElementTree.fromstring(xml).find(".//{*}res")
    assert res is not None
    assert res.attrib["duration"] == "00:02:05"
    assert "size" not in res.attrib
    assert "DLNA.ORG_FLAGS=01700000000000000000000000000000" in res.attrib["protocolInfo"]
    assert 'duration="' not in create_didl_metadata(media, include_stream_metadata=True)
    media.stream_duration = None
    assert 'duration="' not in create_didl_metadata(media, live_track_id="segment")


def test_segment_duration_and_flac_tags() -> None:
    """Track position determines the remaining duration and the encoder receives tags."""
    metadata = StreamMetadata(title="Song", duration=180, elapsed_time=25)
    assert GaplessAudioSource._remaining_duration(metadata) == 155
    metadata.elapsed_time = 180
    assert GaplessAudioSource._remaining_duration(metadata) is None
    media = PlayerMedia(uri="test", title="Song", artist="Artist", album="Album")
    assert GaplessAudioSource._flac_tags(media) == [
        "-metadata", "title=Song",
        "-metadata", "artist=Artist",
        "-metadata", "album=Album",
    ]


@pytest.mark.parametrize("kind", ["track", "flow", "live"])
def test_didl_unicode_display_text(kind: str) -> None:
    """DLNA can receive accented characters directly while XML stays valid."""
    media = PlayerMedia(
        uri="http://server/track.flac",
        media_type={
            "track": MediaType.TRACK,
            "flow": MediaType.FLOW_STREAM,
            "live": MediaType.AUDIO_SOURCE,
        }[kind],
        title="L’été & <soleil>",
        artist="Beyoncé",
        album="Música",
        duration=180 if kind == "track" else None,
        queue_item_id="track" if kind == "track" else None,
    )
    kwargs = {"include_stream_metadata": True, "combine_artist": True}
    live_id = "segment" if kind == "live" else None
    xml = create_didl_metadata(media, live_track_id=live_id, unicode_text=True, **kwargs)
    assert "Beyoncé - L’été &amp; &lt;soleil&gt;" in xml
    assert "&#233;" not in xml
    root = ElementTree.fromstring(xml)
    assert root.findtext(".//{*}title") == "Beyoncé - L’été & <soleil>"
    assert root.findtext(".//{*}artist") == "Beyoncé"
    assert root.findtext(".//{*}album") == "Música"
    legacy_xml = create_didl_metadata(media, live_track_id=live_id, **kwargs)
    assert "&#233;" in legacy_xml
    assert ElementTree.fromstring(legacy_xml).findtext(".//{*}title") == (
        root.findtext(".//{*}title")
    )
