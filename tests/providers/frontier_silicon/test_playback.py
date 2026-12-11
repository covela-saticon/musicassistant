"""Tests for delivering Music Assistant streams to Frontier radios."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from afsapi.api import AFSAPI
from afsapi.exceptions import FSConnectionError
from async_upnp_client.profiles.dlna import TransportState
from music_assistant_models.enums import MediaType, PlaybackState, PlayerFeature
from music_assistant_models.errors import PlayerCommandFailed
from music_assistant_models.player import PlayerMedia

from music_assistant.providers.frontier_silicon import player as player_module
from music_assistant.providers.frontier_silicon.player import FrontierPlayer, GroupRole


@pytest.mark.parametrize("replace_pause", [False, True])
@pytest.mark.parametrize("flow", [False, True])
async def test_play_media_targets_the_group_leaders_renderer(
    monkeypatch: pytest.MonkeyPatch,
    replace_pause: bool,
    flow: bool,
) -> None:
    """Resolve the stream for the leader and send it to the matching DLNA renderer."""
    provider = MagicMock()
    location = "http://leader:8080/renderer"
    provider.renderer_urls = {"leader-renderer": location}
    provider.upnp_factory.async_create_device = AsyncMock()
    url = f"http://music-assistant:8097/{'flow' if flow else 'single'}/test.mp3"
    provider.mass.streams.resolve_stream_url = AsyncMock(return_value=url)
    renderer = AsyncMock()
    monkeypatch.setattr(player_module, "DmrDevice", MagicMock(return_value=renderer))
    api = AsyncMock(spec=AFSAPI)
    radio = FrontierPlayer(
        provider, "leader", api, "http://leader/device", "Kitchen", "uuid:LEADER-RENDERER"
    )
    radio.group_role = GroupRole.SERVER
    radio.group_id = "group-a"
    assert PlayerFeature.PLAY_MEDIA in radio.supported_features
    media = PlayerMedia(
        uri="library://track/1",
        title="Example",
        media_type=MediaType.TRACK,
        duration=180,
        queue_item_id="item",
    )

    await radio.play_media(media)

    provider.mass.streams.resolve_stream_url.assert_awaited_once_with("leader", media)
    provider.upnp_factory.async_create_device.assert_awaited_once_with(location)
    assert renderer.async_set_transport_uri.await_args.args[:2] == (url, "Example")
    metadata = renderer.async_set_transport_uri.await_args.args[2]
    assert ('duration="00:03:00"' in metadata) is not flow
    assert ("object.item.audioItem.audioBroadcast" in metadata) is flow
    assert ("DLNA.ORG_OP=00" in metadata) is flow
    assert ("DLNA.ORG_OP=01" in metadata) is not flow
    assert radio.current_media is not None
    assert radio.current_media.uri == url
    renderer.async_play.assert_awaited_once()

    provider.mass.call_later.assert_any_call(
        5,
        radio._log_group_playback,
        renderer,
        "group-a",
        task_id="frontier_group_diagnostics_leader",
    )

    api.get_power.side_effect = FSConnectionError
    renderer.transport_state = TransportState.PLAYING
    renderer.media_position = 15
    await radio.poll()
    assert radio.available
    assert radio.playback_state == PlaybackState.PLAYING
    assert radio.elapsed_time == 15

    original_get_value = radio.config.get_value
    monkeypatch.setattr(
        radio.config,
        "get_value",
        lambda key, default=None: (
            replace_pause if key == "replace_pause_with_stop" else original_get_value(key, default)
        ),
    )
    await radio.pause()
    if replace_pause:
        renderer.async_pause.assert_not_awaited()
    else:
        renderer.async_pause.assert_awaited_once()
        await radio.stop()
    renderer.async_stop.assert_awaited_once()
    api.pause.assert_not_awaited()
    api.stop.assert_not_awaited()

    radio.group_role = GroupRole.CLIENT
    with pytest.raises(PlayerCommandFailed, match="group leader"):
        await radio.play_media(media)
    renderer.async_play.assert_awaited_once()


async def test_group_diagnostics_reads_leader_and_client_status() -> None:
    """Report a ready leader and a client that is still synchronizing."""
    provider = MagicMock()
    api = AsyncMock(spec=AFSAPI)
    api.get.side_effect = [1, 1]
    radio = FrontierPlayer(provider, "leader", api, "http://leader/device", "Kitchen", None)
    radio.group_id = "group-a"
    renderer = MagicMock()
    radio._renderer = renderer
    client_api = AsyncMock(spec=AFSAPI)
    client_api.get.return_value = 1
    client = FrontierPlayer(provider, "client", client_api, "http://client/device", "Office", None)
    client.group_role = GroupRole.CLIENT
    client.group_id = radio.group_id
    provider.players = [radio, client]
    await radio._log_group_playback(renderer, "group-a")

    provider.logger.info.assert_any_call(
        "Frontier group playback on %s (%s): streamable=%s, server=%s, clients=%s",
        "Kitchen",
        "Kitchen",
        "yes",
        "presentable",
        "Office: synchronizing",
    )
