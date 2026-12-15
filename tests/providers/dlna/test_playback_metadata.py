"""DLNA metadata forwarding without changing transport behavior."""

from unittest.mock import AsyncMock, patch

import pytest
from music_assistant_models.enums import MediaType
from music_assistant_models.player import PlayerMedia

from music_assistant.providers.dlna.constants import CONF_COMBINE_ARTIST_TITLE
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
