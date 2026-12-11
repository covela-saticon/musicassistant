"""Frontier radio controls and DLNA stream delivery."""

from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from dataclasses import replace
from enum import IntEnum
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from afsapi.exceptions import FSApiError, FSNodeBlockedError, FSNotImplementedError
from afsapi.models import PlayState
from afsapi.nodes import Endpoint
from async_upnp_client.exceptions import UpnpError
from async_upnp_client.profiles.dlna import DmrDevice, TransportState
from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import (
    ConfigEntryType,
    IdentifierType,
    MediaType,
    PlaybackState,
    PlayerFeature,
)
from music_assistant_models.errors import PlayerCommandFailed, PlayerUnavailableError
from music_assistant_models.player import DeviceInfo

from music_assistant.helpers.upnp import create_didl_metadata
from music_assistant.models.player import Player

if TYPE_CHECKING:
    from afsapi.api import AFSAPI
    from music_assistant_models.player import PlayerMedia

    from .provider import FrontierProvider

CONF_REPLACE_PAUSE_WITH_STOP = "replace_pause_with_stop"

DMR_UUID = Endpoint[str]("netRemote.sys.info.dmruuid", "c8_array")
GROUP_STATE = Endpoint[int]("netRemote.multiroom.group.state", "u8")
GROUP_ID = Endpoint[str]("netRemote.multiroom.group.id", "c8_array")
GROUP_NAME = Endpoint[str]("netRemote.multiroom.group.name", "c8_array")
GROUP_STREAMABLE = Endpoint[int]("netRemote.multiroom.group.streamable", "u8")
GROUP_SERVER_STATUS = Endpoint[int]("netRemote.multiroom.device.serverStatus", "u8")
GROUP_CLIENT_STATUS = Endpoint[int]("netRemote.multiroom.device.clientStatus", "u8")
GROUP_DIAGNOSTICS_DELAY = 5


class GroupRole(IntEnum):
    """Frontier's native multiroom roles."""

    NONE = 0
    CLIENT = 1
    SERVER = 2


class FrontierPlayer(Player):
    """A Frontier radio, or the playback target for the group it leads."""

    def __init__(
        self,
        provider: FrontierProvider,
        protocol_id: str,
        api: AFSAPI,
        location: str,
        name: str,
        renderer_id: str | None,
    ) -> None:
        """Initialize a discovered radio."""
        super().__init__(provider, protocol_id)
        self.frontier = provider
        self.api = api
        self.location = location
        self.radio_name = name
        self.renderer_id = normalize_udn(renderer_id) if renderer_id else None
        self._renderer: DmrDevice | None = None
        self._group_diagnostics_task = f"frontier_group_diagnostics_{self.player_id}"
        self.group_id: str | None = None
        self.group_role: int | None = None
        self._attr_name = name
        self._attr_device_info = DeviceInfo(model="Smart Radio", manufacturer="Frontier Silicon")
        self._attr_device_info.ip_address = urlsplit(location).hostname
        if self.renderer_id:
            self._attr_device_info.add_identifier(IdentifierType.UUID, self.renderer_id)
        self._attr_needs_poll = True
        self._attr_poll_interval = 10
        self._attr_supported_features = {
            PlayerFeature.PLAY_MEDIA,
            PlayerFeature.POWER,
            PlayerFeature.PAUSE,
            PlayerFeature.VOLUME_SET,
            PlayerFeature.VOLUME_MUTE,
        }

    async def reconnect(self, api: AFSAPI, location: str, renderer_id: str | None) -> None:
        """Replace the connection after an address change."""
        old_api = self.api
        self.api = api
        self.location = location
        self.renderer_id = normalize_udn(renderer_id) if renderer_id else None
        self._attr_device_info.ip_address = urlsplit(location).hostname
        self._renderer = None
        await old_api.close()

    async def on_unload(self) -> None:
        """Close the radio client when the protocol is detached."""
        await super().on_unload()
        self.mass.cancel_timer(self._group_diagnostics_task)
        self.mass.cancel_task(self._group_diagnostics_task)
        self._renderer = None
        await self.api.close()
        self.frontier.update_groups()

    def set_group_members(self, members: list[str]) -> bool:
        """Set the native group membership and indicate whether it changed."""
        if members == self._attr_group_members:
            return False
        self._attr_group_members = members
        return True

    async def poll(self) -> None:
        """Refresh radio controls and native UNDOK group membership."""
        renderer_online = await self._poll_renderer()
        with suppress(FSApiError):
            await self.refresh_group()
        try:
            self._attr_powered = await self.api.get_power()
            volume = await self.api.get_volume()
            steps = await self.api.get_volume_steps()
            if volume is not None and steps:
                self._attr_volume_level = round(100 * volume / steps)
            self._attr_volume_muted = await self.api.get_mute()
            if renderer_online:
                self._attr_available = True
                self.frontier.update_groups()
                self.update_state()
                return
            state = None
            if self._attr_powered:
                with suppress(FSNotImplementedError, FSNodeBlockedError):
                    state = await self.api.get_play_status()
                if self._attr_current_media:
                    with suppress(FSNotImplementedError, FSNodeBlockedError):
                        if (position := await self.api.get_play_position()) is not None:
                            self._attr_elapsed_time = position / 1000
                            self._attr_elapsed_time_last_updated = time.time()
            self._attr_playback_state = {
                PlayState.PLAYING: PlaybackState.PLAYING,
                PlayState.BUFFERING: PlaybackState.PLAYING,
                PlayState.REBUFFERING: PlaybackState.PLAYING,
                PlayState.PAUSED: PlaybackState.PAUSED,
            }.get(state, PlaybackState.IDLE)
        except FSApiError as err:
            if not renderer_online:
                self._attr_available = False
                self.frontier.update_groups()
                self.update_state()
                raise PlayerUnavailableError from err
        self._attr_available = True
        self.frontier.update_groups()
        self.update_state()

    async def power(self, powered: bool) -> None:
        """Switch the radio on or off."""
        await self.api.set_power(powered)

    async def volume_set(self, volume_level: int) -> None:
        """Set volume as a percentage of the radio's hardware scale."""
        if not (steps := await self.api.get_volume_steps()):
            raise PlayerCommandFailed("The Frontier radio did not report its volume range")
        await self.api.set_volume(round(volume_level * steps / 100))

    async def volume_mute(self, muted: bool) -> None:
        """Mute or unmute the radio."""
        await self.api.set_mute(muted)

    async def play(self) -> None:
        """Resume playback on the radio."""
        if self._renderer is not None:
            await self._renderer.async_play()
        else:
            await self.api.play()

    async def stop(self) -> None:
        """Stop playback on the radio."""
        if self._renderer is not None:
            await self._renderer.async_stop()
            self._renderer = None
        else:
            await self.api.stop()
        self._attr_playback_state = PlaybackState.IDLE
        self._attr_current_media = None
        self.update_state()

    async def get_config_entries(self) -> list[ConfigEntry]:
        """Expose compatibility settings for Frontier playback."""
        return [
            ConfigEntry(
                key=CONF_REPLACE_PAUSE_WITH_STOP,
                type=ConfigEntryType.BOOLEAN,
                default_value=False,
                advanced=True,
            ),
        ]

    async def pause(self) -> None:
        """Pause playback, optionally using Stop for legacy renderers."""
        if self.get_config_value(CONF_REPLACE_PAUSE_WITH_STOP, False) is True:
            await self.stop()
            return
        if self._renderer is not None:
            await self._renderer.async_pause()
        else:
            await self.api.pause()

    async def play_media(self, media: PlayerMedia) -> None:
        """Send a Music Assistant stream to the radio's UPnP renderer."""
        if self.group_role == GroupRole.CLIENT:
            raise PlayerCommandFailed("Select the Frontier group leader to start playback")
        if not self.renderer_id or not (
            location := self.frontier.renderer_urls.get(self.renderer_id)
        ):
            raise PlayerCommandFailed("No DLNA renderer was discovered for this Frontier radio")
        url = await self.mass.streams.resolve_stream_url(self.player_id, media)
        stream_media = replace(media, uri=url)
        is_flow_stream = urlsplit(url).path.startswith("/flow/")
        if is_flow_stream:
            stream_media = replace(stream_media, media_type=MediaType.FLOW_STREAM)
        metadata = create_didl_metadata(stream_media, url, supports_seek=not is_flow_stream)

        if self._attr_powered is False:
            await self.api.set_power(True)
        device = await self.frontier.upnp_factory.async_create_device(location)
        renderer = DmrDevice(device, None)
        if (previous := self._renderer) is not None and previous.can_stop:
            await previous.async_stop()
            self._renderer = None
        await renderer.async_set_transport_uri(url, media.title or media.uri, metadata)
        await renderer.async_wait_for_can_play(10)
        await renderer.async_play()
        self._renderer = renderer
        self._attr_current_media = stream_media
        self.logger.debug(
            "Started Frontier stream on %s (group %s, %d known members, %s)",
            self.radio_name,
            self.group_id,
            len(self.group_members),
            stream_media.media_type,
        )
        self._attr_playback_state = PlaybackState.PLAYING
        self._attr_elapsed_time = 0
        self._attr_elapsed_time_last_updated = time.time()
        self.update_state()
        if self.group_role == GroupRole.SERVER and self.group_id:
            self.mass.call_later(
                GROUP_DIAGNOSTICS_DELAY,
                self._log_group_playback,
                renderer,
                self.group_id,
                task_id=self._group_diagnostics_task,
            )

    async def set_members(
        self,
        player_ids_to_add: list[str] | None = None,
        player_ids_to_remove: list[str] | None = None,
    ) -> None:
        """Change the native UNDOK group led by this radio."""
        await self.frontier.change_group(self, player_ids_to_add or [], player_ids_to_remove or [])

    async def refresh_group(self) -> None:
        """Read the radio's current group role, ID and display name."""
        group_id = None
        name = self.radio_name
        try:
            role = await self.api.get(GROUP_STATE)
        except FSNotImplementedError:
            role = None
        except FSNodeBlockedError:
            return

        if role in (GroupRole.CLIENT, GroupRole.SERVER):
            group_id = await self.api.get(GROUP_ID)
            if group_id and role == GroupRole.SERVER:
                if group_id == self.group_id:
                    name = self.name or name
                with suppress(FSNotImplementedError, FSNodeBlockedError):
                    name = await self.api.get(GROUP_NAME) or name
        self.group_role = role
        self.group_id = group_id
        self._attr_name = name
        if group_id and role in (GroupRole.CLIENT, GroupRole.SERVER):
            self._attr_supported_features.add(PlayerFeature.SET_MEMBERS)
            self._attr_can_group_with = {self.provider_id}
        else:
            self._attr_supported_features.discard(PlayerFeature.SET_MEMBERS)
            self._attr_can_group_with.clear()

    async def _log_group_playback(self, renderer: DmrDevice, group_id: str) -> None:
        """Log whether the leader can distribute audio and members can receive it."""
        if renderer is not self._renderer:
            return

        async def read(radio: FrontierPlayer, node: Endpoint[int]) -> int | str | None:
            try:
                return await radio.api.get(node)
            except FSApiError as err:
                return type(err).__name__

        async def client_status(radio: FrontierPlayer) -> str:
            status = await read(radio, GROUP_CLIENT_STATUS)
            label = {"0": "connected", "1": "synchronizing", "2": "ready to stream"}.get(
                str(status), status
            )
            return f"{radio.radio_name}: {label}"

        members = [
            radio
            for radio in self.frontier.players
            if isinstance(radio, FrontierPlayer)
            and radio is not self
            and radio.group_id == group_id
            and radio.group_role == GroupRole.CLIENT
        ]
        client_results = await asyncio.gather(*(client_status(radio) for radio in members))
        streamable = await read(self, GROUP_STREAMABLE)
        server_status = await read(self, GROUP_SERVER_STATUS)
        if renderer is not self._renderer:
            return
        label = {"0": "starting", "1": "presentable", "2": "unpresentable"}.get(
            str(server_status), server_status
        )
        self.logger.info(
            "Frontier group playback on %s (%s): streamable=%s, server=%s, clients=%s",
            self.radio_name,
            self.name,
            {"0": "no", "1": "yes"}.get(str(streamable), streamable),
            label,
            ", ".join(client_results) or "none detected",
        )

    async def _poll_renderer(self) -> bool:
        """Read playback state from the renderer handling the current stream."""
        if (renderer := self._renderer) is None:
            return False
        try:
            await renderer.async_update(do_ping=True)
        except UpnpError as err:
            self.logger.debug("Could not read Frontier DLNA transport: %s", err)
            return False
        state = renderer.transport_state
        if state is None:
            return False
        if renderer is not self._renderer:
            return False
        self._attr_playback_state = {
            TransportState.PLAYING: PlaybackState.PLAYING,
            TransportState.TRANSITIONING: PlaybackState.PLAYING,
            TransportState.PAUSED_PLAYBACK: PlaybackState.PAUSED,
        }.get(state, PlaybackState.IDLE)
        if (position := renderer.media_position) is not None:
            self._attr_elapsed_time = position
            self._attr_elapsed_time_last_updated = time.time()
        return True


def normalize_udn(value: str) -> str:
    """Normalize Frontier's renderer UUID and the SSDP UDN to the same key."""
    return value.strip().lower().removeprefix("uuid:")
