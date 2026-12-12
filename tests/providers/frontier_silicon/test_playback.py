"""Tests for delivering Music Assistant streams to Frontier radios."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from afsapi.api import AFSAPI
from afsapi.exceptions import FSConnectionError
from async_upnp_client.profiles.dlna import PlayMode, TransportState
from music_assistant_models.enums import PlaybackState, PlayerFeature
from music_assistant_models.errors import PlayerCommandFailed
from music_assistant_models.player import PlayerMedia

from music_assistant.providers.frontier_silicon import player as player_module
from music_assistant.providers.frontier_silicon.player import FrontierPlayer, GroupRole


async def test_play_media_targets_the_group_leaders_renderer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve the stream for the leader and send it to the matching DLNA renderer."""
    provider = MagicMock()
    location = "http://leader:8080/renderer"
    provider.renderer_urls = {"leader-renderer": location}
    provider.upnp_factory.async_create_device = AsyncMock()
    url = "http://music-assistant:8097/test.mp3"
    provider.mass.streams.resolve_stream_url = AsyncMock(return_value=url)
    renderer = AsyncMock()
    monkeypatch.setattr(player_module, "DmrDevice", MagicMock(return_value=renderer))
    api = AsyncMock(spec=AFSAPI)
    radio = FrontierPlayer(
        provider, "leader", api, "http://leader/device", "Kitchen", "uuid:LEADER-RENDERER"
    )
    radio.group_role = GroupRole.SERVER
    assert PlayerFeature.PLAY_MEDIA in radio.supported_features
    media = PlayerMedia(uri="library://track/1", title="Example")

    await radio.play_media(media)

    provider.mass.streams.resolve_stream_url.assert_awaited_once_with("leader", media)
    provider.upnp_factory.async_create_device.assert_awaited_once_with(location)
    assert renderer.async_set_transport_uri.await_args.args[:2] == (url, "Example")
    assert 'protocolInfo="http-get:*:audio/mpeg:*"' in (
        renderer.async_set_transport_uri.await_args.args[2]
    )
    renderer.async_set_play_mode.assert_awaited_once_with(PlayMode.NORMAL)
    assert [call[0] for call in renderer.mock_calls][:4] == [
        "async_set_transport_uri",
        "async_set_play_mode",
        "async_wait_for_can_play",
        "async_play",
    ]
    renderer.async_wait_for_can_play.assert_awaited_once_with(10)
    renderer.async_play.assert_awaited_once()
    renderer.async_stop.assert_not_awaited()

    api.get_power.side_effect = FSConnectionError
    renderer.transport_state = TransportState.PLAYING
    renderer.media_position = 15
    await radio.poll()
    assert radio.available
    assert radio.playback_state == PlaybackState.PLAYING
    assert radio.elapsed_time == 15

    await radio.pause()
    await radio.stop()
    renderer.async_pause.assert_awaited_once()
    renderer.async_stop.assert_awaited_once()
    api.pause.assert_not_awaited()
    api.stop.assert_not_awaited()

    radio.group_role = GroupRole.CLIENT
    with pytest.raises(PlayerCommandFailed, match="group leader"):
        await radio.play_media(media)
    renderer.async_play.assert_awaited_once()
