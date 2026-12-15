"""Experimental DLNA metadata refreshes preserve the active URI and session."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest
from async_upnp_client.exceptions import UpnpError
from async_upnp_client.profiles.dlna import TransportState
from music_assistant_models.enums import MediaType, PlaybackState
from music_assistant_models.player import PlayerMedia

from music_assistant.controllers.players.constants import PlayerLockPurpose
from music_assistant.providers.dlna.constants import (
    CONF_COMBINE_ARTIST_TITLE,
    CONF_EXPERIMENTAL_LIVE_METADATA,
    PLAYER_CONFIG_ENTRIES,
)
from music_assistant.providers.dlna.player import DLNAPlayer, _LiveMetadataSession
from tests.providers.dlna.test_device_state import _mock_device, _player


@pytest.fixture
def renderer() -> tuple[DLNAPlayer, MagicMock, MagicMock]:
    """Make a renderer with a recorded live session and an active source owner."""
    device = _mock_device()
    device.async_set_transport_uri = AsyncMock()
    device.async_play = AsyncMock()
    device.async_stop = AsyncMock()
    player = _player(device)
    player._attr_available = True
    mass = player.mass
    mass.players.get_player_lock.return_value = AsyncMock()
    owner = MagicMock()
    owner.player_id = player.player_id
    owner.state.playback_state = PlaybackState.PLAYING
    owner.state.active_group = None
    owner.state.current_media = PlayerMedia(
        uri="track://new",
        media_type=MediaType.TRACK,
        title="New Song",
        artist="New Artist",
        album="New Album",
        image_url="http://server/new.jpg",
        duration=250,
        source_id=player.player_id,
        queue_item_id="new",
    )
    mass.players.get_player.return_value = owner
    mass.players.get_audio_source_session.return_value = None
    mass.player_queues.get.return_value = MagicMock()
    mass.player_queues.queue_data.return_value.session_id = "session"
    return player, device, owner


def _record_stream(
    player: DLNAPlayer, device: MagicMock, kind: MediaType = MediaType.TRACK
) -> _LiveMetadataSession:
    """Record the initial transport, with the original duration when applicable."""
    routes = {
        MediaType.TRACK: "flow/session/queue/item/player.flac",
        MediaType.FLOW_STREAM: "ugp/group.flac?player_id=test",
        MediaType.RADIO: "single/session/queue/item/player.mp3",
        MediaType.AUDIO_SOURCE: "source/session/queue/player.flac",
    }
    url = f"{player.mass.streams.base_url}/{routes[kind]}"
    media = PlayerMedia(
        uri=url,
        media_type=kind,
        title="Old Song",
        artist="Old Artist",
        album="Old Album",
        duration=180 if kind == MediaType.TRACK else None,
        stream_duration=180 if kind == MediaType.TRACK else None,
        source_id=player.player_id,
        queue_item_id="item",
        queue_session_id="session",
    )
    device.current_track_uri = url
    live = _LiveMetadataSession(url, media, (media.title, media.artist))
    player._live_metadata_session = live
    return live


def test_option_disabled_by_default() -> None:
    """No renderer is opted into the experimental command by default."""
    entry = next(x for x in PLAYER_CONFIG_ENTRIES if x.key == CONF_EXPERIMENTAL_LIVE_METADATA)
    assert entry.default_value is False


@pytest.mark.parametrize(
    "kind", [MediaType.TRACK, MediaType.RADIO, MediaType.AUDIO_SOURCE, MediaType.FLOW_STREAM]
)
async def test_same_url_only_new_metadata(
    renderer: tuple[DLNAPlayer, MagicMock, MagicMock], kind: MediaType
) -> None:
    """Do not resolve a new URL, play, stop, seek, or change stream duration."""
    player, device, owner = renderer
    live = _record_stream(player, device, kind)
    if kind == MediaType.AUDIO_SOURCE:
        player.mass.players.get_audio_source_session.return_value = MagicMock(
            playback_session_id="session"
        )
    with (
        patch.object(player, "get_config_value", return_value=True),
        patch.object(player, "_schedule_state_refresh"),
    ):
        # The real implementation must operate on the original URL.
        await player._refresh_live_metadata(live)
        await player._refresh_live_metadata(live)
    device.async_set_transport_uri.assert_awaited_once()
    url, title, xml = device.async_set_transport_uri.call_args.args
    assert url == live.url
    assert title == "New Artist - New Song"
    assert "<upnp:album>New Album</upnp:album>" in xml
    assert "http://server/new.jpg" in xml
    if kind == MediaType.TRACK:
        assert 'duration="00:03:00"' in xml
        assert 'duration="00:04:10"' not in xml
    else:
        assert 'duration="' not in xml
    device.async_play.assert_not_awaited()
    device.async_stop.assert_not_awaited()
    player.mass.streams.resolve_stream_url.assert_not_called()
    assert live.media.title == "Old Song"
    assert owner.state.current_media.title == "New Song"


async def test_group_member_uses_group_owner(
    renderer: tuple[DLNAPlayer, MagicMock, MagicMock],
) -> None:
    """A DLNA member of a UGP refreshes using the group's current track."""
    player, device, owner = renderer
    live = _record_stream(player, device, MediaType.FLOW_STREAM)
    live.media = replace(live.media, source_id="group")
    owner.player_id = "group"
    owner.state.current_media.source_id = "group"
    parent = MagicMock()
    parent.player_id = "member"
    parent.active_output_protocol = player.player_id
    parent.state.active_group = "group"
    player.mass.players.get_player.side_effect = {"member": parent, "group": owner}.get
    with (
        patch.object(
            type(player), "protocol_parent_id", new_callable=PropertyMock, return_value="member"
        ),
        patch.object(player, "get_config_value", return_value=True),
        patch.object(player, "_schedule_state_refresh"),
    ):
        await player._refresh_live_metadata(live)
    device.async_set_transport_uri.assert_awaited_once()
    player.mass.players.get_player_lock.assert_called_once_with(
        "member", PlayerLockPurpose.PLAYBACK
    )


@pytest.mark.parametrize("reason", ["disabled", "new_url", "new_session", "paused", "stopped"])
async def test_refuses_stale_or_disabled_refresh(
    renderer: tuple[DLNAPlayer, MagicMock, MagicMock], reason: str
) -> None:
    """A queued metadata event cannot reclaim an old or paused stream."""
    player, device, _owner = renderer
    live = _record_stream(player, device)
    if reason == "new_url":
        device.current_track_uri = "http://server/elsewhere"
    elif reason == "new_session":
        player.mass.player_queues.queue_data.return_value.session_id = "different"
    elif reason == "paused":
        device.transport_state = TransportState.PAUSED_PLAYBACK
    elif reason == "stopped":
        player._live_metadata_session = None
    with patch.object(player, "get_config_value", return_value=reason != "disabled"):
        await player._refresh_live_metadata(live)
    device.async_set_transport_uri.assert_not_awaited()


async def test_failed_update_does_not_retry_or_restart(
    renderer: tuple[DLNAPlayer, MagicMock, MagicMock],
) -> None:
    """A rejected metadata update disables the experiment for the session."""
    player, device, _owner = renderer
    live = _record_stream(player, device)
    device.async_set_transport_uri.side_effect = UpnpError("not supported")
    with patch.object(player, "get_config_value", return_value=True):
        await player._refresh_live_metadata(live)
        await player._refresh_live_metadata(live)
    device.async_set_transport_uri.assert_awaited_once()
    device.async_play.assert_not_awaited()
    device.async_stop.assert_not_awaited()
    assert player._live_metadata_session is None


async def test_recorded_only_after_normal_play(
    renderer: tuple[DLNAPlayer, MagicMock, MagicMock],
) -> None:
    """The experiment starts only when a normal continuous play succeeds."""
    player, device, _owner = renderer
    live = _record_stream(player, device)
    player._live_metadata_session = None
    device.async_wait_for_can_play = AsyncMock()
    player.mass.streams.resolve_stream_url = AsyncMock(return_value=live.url)
    with (
        patch.object(
            player,
            "get_config_value",
            side_effect=lambda key, _: (
                key in {CONF_EXPERIMENTAL_LIVE_METADATA, CONF_COMBINE_ARTIST_TITLE}
            ),
        ),
        patch.object(player, "update_state"),
    ):
        await player.play_media(live.media)
    assert player._live_metadata_session is not None
    assert player._live_metadata_session.url == live.url
    assert player._live_metadata_session.last_identity == ("Old Song", "Old Artist")
    await player.stop()
    assert player._live_metadata_session is None


def test_transport_interruption_disables_experiment(
    renderer: tuple[DLNAPlayer, MagicMock, MagicMock],
) -> None:
    """A stopped renderer is never automatically restarted by this experiment."""
    player, device, _owner = renderer
    live = _record_stream(player, device)
    live.last_sent_at = 0.0
    player._observe_live_metadata_transport(PlaybackState.IDLE, live.url)
    assert player._live_metadata_session is None


def test_media_callback_schedules_only_when_enabled(
    renderer: tuple[DLNAPlayer, MagicMock, MagicMock],
) -> None:
    """The core media update callback schedules a refresh of the recorded session."""
    player, device, _owner = renderer
    live = _record_stream(player, device)
    with patch.object(player, "get_config_value", return_value=False):
        player.on_player_media_updated()
    player.mass.create_task.assert_not_called()
    with patch.object(player, "get_config_value", return_value=True):
        player.on_player_media_updated()
    player.mass.create_task.assert_called_once_with(
        player._refresh_live_metadata, live, task_id=f"dlna_live_metadata_{player.player_id}"
    )
