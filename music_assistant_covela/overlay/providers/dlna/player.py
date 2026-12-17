"""DLNA Player."""

import asyncio
import functools
import time
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Concatenate
from urllib.parse import urljoin, urlparse
from xml.etree.ElementTree import ParseError

import defusedxml.ElementTree as DefusedET
from aiohttp import ClientPayloadError
from aiohttp.http_exceptions import ContentLengthError
from async_upnp_client.exceptions import UpnpError, UpnpResponseError
from async_upnp_client.profiles.dlna import DmrDevice, TransportState
from music_assistant_models.enums import (
    IdentifierType,
    MediaType,
    PlaybackState,
    PlayerFeature,
    PlayerType,
)
from music_assistant_models.errors import PlayerCommandFailed, PlayerUnavailableError
from music_assistant_models.player import PlayerSource

from music_assistant.constants import VERBOSE_LOG_LEVEL
from music_assistant.controllers.players.constants import PlayerLockPurpose
from music_assistant.helpers.playback_metadata import display_title, resolve_playback_metadata
from music_assistant.helpers.upnp import create_didl_metadata
from music_assistant.models.player import DeviceInfo, Player

from .constants import (
    COMMAND_REFRESH_DELAYS,
    CONF_COMBINE_ARTIST_TITLE,
    CONF_EXPERIMENTAL_LIVE_METADATA,
    PLAYER_CONFIG_ENTRIES,
)
from .frontier_power import POWER_POLL_INTERVAL, FrontierPowerClient, FrontierPowerError
from .gapless_source import GaplessAudioSource

if TYPE_CHECKING:
    from async_upnp_client.client import UpnpDevice, UpnpService, UpnpStateVariable
    from music_assistant_models.config_entries import ConfigEntry
    from music_assistant_models.player import PlayerMedia

    from .provider import DLNAPlayerProvider


def catch_request_errors[DLNAPlayerT: "DLNAPlayer", **P, R](
    func: Callable[Concatenate[DLNAPlayerT, P], Awaitable[R]],
) -> Callable[Concatenate[DLNAPlayerT, P], Coroutine[Any, Any, R | None]]:
    """Catch UpnpError errors."""

    @functools.wraps(func)
    async def wrapper(self: DLNAPlayerT, *args: P.args, **kwargs: P.kwargs) -> R | None:
        """Catch UpnpError errors and check availability before and after request."""
        self.last_command = time.time()
        if self.logger.isEnabledFor(VERBOSE_LOG_LEVEL):
            self.logger.debug(
                "Handling command %s for player %s",
                func.__name__,
                self.display_name,
            )
        if not self.available and func.__name__ not in ("pause", "stop"):
            self.logger.warning("Device disappeared when trying to call %s", func.__name__)
            return None
        try:
            return await func(self, *args, **kwargs)
        except UpnpError as err:
            self.force_poll = True
            if self.logger.isEnabledFor(VERBOSE_LOG_LEVEL):
                self.logger.exception("Error during call %s", func.__name__)
            else:
                self.logger.error("Error during call %s: %r", func.__name__, str(err))
        return None

    return wrapper


@dataclass(slots=True)
class _LiveMetadataSession:
    """Track a continuous URI that MA has successfully handed to a renderer."""

    url: str
    media: PlayerMedia
    last_identity: tuple[str | None, str | None]
    last_sent_at: float | None = None


class DLNAPlayer(Player):
    """
    DLNA Player.

    All DLNA players are considered generic protocol endpoints (PlayerType.PROTOCOL)
    and will be wrapped in a UniversalPlayer. Devices with native provider support
    (e.g., Sonos) are handled by their respective providers and will link to
    the DLNA player as a protocol output.
    """

    # All DLNA devices are generic protocol endpoints - no vendor has native DLNA support in MA
    _attr_type = PlayerType.PROTOCOL

    def __init__(
        self,
        provider: DLNAPlayerProvider,
        player_id: str,
        description_url: str,
        device: DmrDevice | None = None,
    ) -> None:
        """
        Init Player.

        The player_id is the udn.
        """
        super().__init__(provider, player_id)

        self.device = device
        self.description_url = description_url  # last known location (description.xml) url

        self.lock = asyncio.Lock()  # Held when connecting or disconnecting the device

        self.force_poll = False  # used, if connection is lost
        self._live_metadata_session: _LiveMetadataSession | None = None
        self._gapless_source: GaplessAudioSource | None = None
        self._frontier_power_client: FrontierPowerClient | None = None
        self._frontier_power_state: bool | None = None
        self._frontier_power_reachable = False
        self._frontier_power_lock = asyncio.Lock()
        self._frontier_power_last_poll = float("-inf")

        self._observed_playback_state: PlaybackState | None = None
        self._playing_since: float | None = None

        # ssdp_connect_failed: bool = False
        #
        # Track BOOTID in SSDP advertisements for device changes
        self.bootid: int | None = None
        self.last_seen = time.time()
        self.last_command = time.time()

    @property
    def pause_ends_playback(self) -> bool:
        """Return whether the configured pause command must release the queue."""
        return self.get_config_value("replace_pause_with_stop", False)

    def set_available(self, available: bool) -> None:
        """Set the availability of the player."""
        self._attr_available = available

    async def setup(self) -> bool:
        """
        Set up player in MA.

        :return: True if setup was successful, False if device should be ignored.
        """
        await self._device_connect()

        if self.device and not self.device.has_play_media:
            self.logger.debug("Ignoring %s - no play capability", self.device.name)
            return False

        if self.device and await self._is_sonos_passive_speaker():
            self.logger.debug("Ignoring %s - passive stereo pair speaker", self.device.name)
            return False

        await self._discover_frontier_power()
        self.set_static_attributes()
        await self.mass.players.register_or_update(self)
        return True

    @property
    def frontier_power_state(self) -> bool | None:
        """Return the last confirmed physical power state, if supported."""
        return self._frontier_power_state

    @property
    def frontier_power_reachable(self) -> bool:
        """Return whether the confirmed native control is currently reachable."""
        return self._frontier_power_reachable

    async def set_frontier_power(self, powered: bool) -> None:
        """Switch physical power separately from the DLNA transport."""
        if self._frontier_power_client is None or self._frontier_power_state is None:
            raise PlayerCommandFailed("Frontier Silicon power control is not available.")
        async with self._frontier_power_lock:
            try:
                state = await self._frontier_power_client.set_power(powered)
            except FrontierPowerError as err:
                raise PlayerCommandFailed(str(err)) from None
            self._frontier_power_last_poll = time.monotonic()
            self._update_frontier_power(state, reachable=True)
        if powered and not self.device:
            self.force_poll = True
            try:
                await self._device_connect()
            except UpnpError:
                # The physical device is on; UPnP can take longer to come back.
                return
            if self.device:
                self.set_static_attributes()
                await self.set_dynamic_attributes()
                self.update_state()

    def set_static_attributes(self) -> None:
        """Set static attributes."""
        self._attr_needs_poll = True
        self._attr_poll_interval = POWER_POLL_INTERVAL if self._frontier_power_client else 30
        self._set_player_features()

    async def set_dynamic_attributes(self) -> None:
        """Set dynamic attributes."""
        available = self.device is not None and self.device.profile_device.available
        self._attr_available = available
        if not available:
            return
        assert self.device is not None  # for type checking
        self._attr_name = self.device.name
        # a device reports an unknown volume as None (RenderingControl Volume/Mute unset
        # or not reported yet), which must stay unknown instead of collapsing to 0/unmuted
        volume_level = self.device.volume_level
        self._attr_volume_level = int(volume_level * 100) if volume_level is not None else None
        self._attr_volume_muted = self.device.is_volume_muted
        _playback_state = self._get_playback_state()
        assert _playback_state is not None  # for type checking
        prev_playback_state = self._observed_playback_state
        self._observed_playback_state = _playback_state
        if _playback_state != PlaybackState.PLAYING:
            self._playing_since = None
        elif prev_playback_state not in (None, PlaybackState.PLAYING):
            self._playing_since = time.time()
        self._attr_playback_state = _playback_state

        _device_uri = self.device.current_track_uri or ""
        self._observe_live_metadata_transport(_playback_state, _device_uri)
        try:
            media_title = self.device.media_title
            media_artist = self.device.media_artist
            media_album = self.device.media_album_name
            media_image_url = self.device.media_image_url
            media_duration = self.device.media_duration
        except ParseError as err:
            # some devices (e.g. Bose SoundTouch) return malformed DIDL-Lite
            # metadata XML - drop the metadata but keep the player updated
            self.logger.debug(
                "Ignoring malformed media metadata from device %s: %s", self.display_name, err
            )
            media_title = media_artist = media_album = media_image_url = None
            media_duration = None
        if self._gapless_source is not None:
            self._gapless_source.observe_renderer(
                _device_uri, media_title, media_artist, media_album, media_image_url
            )
        self.set_current_media(
            uri=_device_uri,
            clear_all=True,
            title=media_title,
            artist=media_artist,
            album=media_album,
            image_url=media_image_url,
            duration=int(media_duration) if media_duration is not None else None,
        )

        self._attr_source_list = []
        # Let player controller determine active source, only override for known external sources
        if _device_uri and _device_uri.startswith(self.mass.streams.base_url):
            # MA stream - let controller determine source
            self._attr_active_source = None
        elif "spotify" in _device_uri:
            # Spotify or Spotify Connect
            self._attr_active_source = "spotify"
            self._attr_source_list = [
                PlayerSource(
                    id="spotify",
                    name="Spotify",
                    passive=True,
                    can_play_pause=self.device.has_pause,
                    # pause/next/previous are force-called, seek follows the live transport actions
                    can_seek=self.device.can_seek_rel_time,
                    can_next_previous=self.device.has_next and self.device.has_previous,
                )
            ]
        elif _device_uri:
            # External HTTP source
            self._attr_active_source = "http"
        else:
            # No URI - idle or unknown
            self._attr_active_source = None
        # TODO: extend this list with other possible sources
        # a device reports 'no position' as None (RelativeTimePosition unset, sent as
        # NOT_IMPLEMENTED or unparsable), so a reported 0 is a position like any other
        # and is adopted instead of being discarded as 'not reported'.
        if (media_position := self.device.media_position) is not None:
            self._attr_elapsed_time = (
                self._gapless_source.group_elapsed_time(_device_uri, float(media_position))
                if self._gapless_source is not None
                else float(media_position)
            )
            if (position_updated_at := self.device.media_position_updated_at) is not None:
                anchor = position_updated_at.timestamp()
                if self._playing_since is not None:
                    # a device only re-stamps a position that actually changed, so shortly
                    # after a resume the timestamp still dates from before the pause. The
                    # position may not be extrapolated across the time it was not playing.
                    anchor = max(anchor, self._playing_since)
                self._attr_elapsed_time_last_updated = anchor

    async def get_config_entries(self) -> list[ConfigEntry]:
        """Return all (provider/player specific) Config Entries for the given player (if any)."""
        return [*PLAYER_CONFIG_ENTRIES]

    def on_player_media_updated(self) -> None:
        """Test updating metadata on a continuous stream without sending Stop or Play."""
        if self._live_metadata_session is None or not self.get_config_value(
            CONF_EXPERIMENTAL_LIVE_METADATA, False
        ):
            return
        self.mass.create_task(
            self._refresh_live_metadata,
            self._live_metadata_session,
            task_id=f"dlna_live_metadata_{self.player_id}",
        )

    def on_protocol_parent_updated(
        self, protocol_parent: Player, changed_values: dict[str, tuple[Any, Any]]
    ) -> None:
        """Refresh external source metadata when its owning player reports a change."""
        super().on_protocol_parent_updated(protocol_parent, changed_values)
        self._check_audio_source_metadata()

    def _use_frontier_single_track_metadata(self, media: PlayerMedia) -> bool:
        """Only opt in for a known Frontier renderer playing its own source."""
        return (
            self._frontier_power_client is not None
            and media.source_id is not None
            and media.source_id == (self.protocol_parent_id or self.player_id)
            and media.media_type in (MediaType.AUDIO_SOURCE, MediaType.FLOW_STREAM)
            and not (media.custom_data or {}).get("ugp_player_id")
        )

    # COMMANDS
    @catch_request_errors
    async def stop(self) -> None:
        """Send STOP command to given player."""
        self._close_gapless_source()
        self._live_metadata_session = None
        assert self.device is not None  # for type checking
        if self.device.can_stop:
            await self.device.async_stop()
            return
        # Some devices report stale/empty CurrentTransportActions while still
        # accepting AVTransport Stop. Force-call Stop when action exists.
        action = self.device._action("AVT", "Stop")
        if action is not None:
            await action.async_call(InstanceID=0)

    @catch_request_errors
    async def play(self) -> None:
        """Send PLAY command to given player."""
        assert self.device is not None  # for type checking
        await self.device.async_play()

    @catch_request_errors
    async def play_media(self, media: PlayerMedia) -> None:
        """Handle PLAY MEDIA on given player."""
        self._close_gapless_source()
        self._live_metadata_session = None
        assert self.device is not None  # for type checking
        # always clear queue (by sending stop) first
        if self.device.can_stop:
            await self.stop()
        url = await self.provider.mass.streams.resolve_stream_url(self.player_id, media)
        metadata = resolve_playback_metadata(self.mass, media)
        if gapless := await GaplessAudioSource.create(self, media, url):
            self._gapless_source = gapless
            url = gapless.first.url
            metadata = gapless.first.media
            self.logger.info("DLNA gapless source experiment enabled for %s", self.display_name)
        combine_artist = self.get_config_value(CONF_COMBINE_ARTIST_TITLE, False)
        didl_metadata = create_didl_metadata(
            metadata,
            url,
            combine_artist=combine_artist,
            include_stream_metadata=True,
            unicode_text=True,
            live_track_id=gapless.first.item_id if gapless else None,
            frontier_single_track=self._use_frontier_single_track_metadata(media),
        )
        title = display_title(metadata, combine_artist) or media.uri
        self.logger.debug(
            "DLNA initial metadata on %s: media=%s, combine=%s, title=%r, artist=%r, "
            "album=%r, cover=%s, duration=%s, stream_duration=%s, position=%s",
            self.display_name,
            media.media_type,
            combine_artist,
            title,
            metadata.artist,
            metadata.album,
            bool(metadata.image_url),
            metadata.duration,
            metadata.stream_duration,
            metadata.elapsed_time,
        )
        # optimistically set the state here to help in case of a player
        # that is slow or failing to report state changes.
        prev_state = self._attr_playback_state
        self.set_current_media(uri=url, clear_all=True)
        self._attr_playback_state = PlaybackState.PLAYING
        self._attr_elapsed_time = 0
        self._attr_elapsed_time_last_updated = time.time()
        try:
            await self.device.async_set_transport_uri(url, title, didl_metadata)
            await self.device.async_wait_for_can_play(10)
            await self.device.async_play()
        except Exception:
            self._close_gapless_source()
            self._attr_playback_state = prev_state
            raise
        if gapless:
            gapless.ready.set()
            self.update_state()
            return
        # The old same-URI metadata experiment caused renderer interruptions.
        # Do not start it, even if a legacy configuration still has it enabled.
        self.update_state()
        self._check_audio_source_metadata()

    @catch_request_errors
    async def enqueue_next_media(self, media: PlayerMedia) -> None:
        """Handle enqueuing of the next queue item on the player."""
        assert self.device is not None  # for type checking
        url = await self.provider.mass.streams.resolve_stream_url(self.player_id, media)
        metadata = resolve_playback_metadata(self.mass, media)
        combine_artist = self.get_config_value(CONF_COMBINE_ARTIST_TITLE, False)
        didl_metadata = create_didl_metadata(
            metadata,
            url,
            combine_artist=combine_artist,
            include_stream_metadata=True,
            unicode_text=True,
            frontier_single_track=self._use_frontier_single_track_metadata(media),
        )
        title = display_title(metadata, combine_artist) or media.uri
        try:
            await self.device.async_set_next_transport_uri(url, title, didl_metadata)
        except UpnpError:
            self.logger.error(
                "Enqueuing the next track failed for player %s - "
                "the player probably doesn't support this. "
                "Enable 'flow mode' for this player.",
                self.display_name,
            )

    @catch_request_errors
    async def pause(self) -> None:
        """Send PAUSE command to given player."""
        assert self.device is not None  # for type checking

        replace_pause_with_stop = self.get_config_value("replace_pause_with_stop", return_type=bool)

        if replace_pause_with_stop and self.device.can_stop:
            await self.stop()
            return

        if self.device.can_pause:
            await self.device.async_pause()
            return

        # Some devices expose Pause but report stale CurrentTransportActions.
        # Force-call Pause when action exists; otherwise fallback to Stop.
        if not await self._force_avt_action("Pause"):
            await self._force_avt_action("Stop")

    @catch_request_errors
    async def next_track(self) -> None:
        """Send NEXT TRACK command to given player."""
        assert self.device is not None  # for type checking
        if self.device.can_next:
            await self.device.async_next()
        else:
            # Some devices expose Next but report stale CurrentTransportActions.
            await self._force_avt_action("Next")
        self._schedule_state_refresh()

    @catch_request_errors
    async def previous_track(self) -> None:
        """Send PREVIOUS TRACK command to given player."""
        assert self.device is not None  # for type checking
        if self.device.can_previous:
            await self.device.async_previous()
        else:
            # Some devices expose Previous but report stale CurrentTransportActions.
            await self._force_avt_action("Previous")
        self._schedule_state_refresh()

    @catch_request_errors
    async def seek(self, position: int) -> None:
        """Send SEEK command to given player."""
        assert self.device is not None  # for type checking
        await self.device.async_seek_rel_time(timedelta(seconds=position))
        self._schedule_state_refresh()

    @catch_request_errors
    async def volume_set(self, volume_level: int) -> None:
        """Send VOLUME_SET command to given player."""
        assert self.device is not None  # for type checking
        await self.device.async_set_volume_level(volume_level / 100)
        self.mass.call_later(
            0.25,
            self._poll_volume_state,
            task_id=f"dlna_poll_volume_{self.player_id}",
        )

    @catch_request_errors
    async def volume_mute(self, muted: bool) -> None:
        """Send VOLUME MUTE command to given player."""
        assert self.device is not None  # for type checking
        await self.device.async_mute_volume(muted)
        await self._poll_volume_state()

    async def poll(self) -> None:
        """Poll player for state updates."""
        await self._poll_frontier_power()
        # try to reconnect the device if the connection was lost
        if not self.device:
            if not self.force_poll:
                return
            try:
                await self._device_connect()
            except UpnpError as err:
                raise PlayerUnavailableError from err

        assert self.device is not None

        try:
            now = time.time()
            do_ping = self.force_poll or (now - self.last_seen) > 60
            with suppress(ValueError, ParseError):
                await self.device.async_update(do_ping=do_ping)
            self.last_seen = now if do_ping else self.last_seen
            if not self.device.profile_device.available:
                await self._resubscribe()
        except UpnpError as err:
            # Some devices (e.g. Denon HEOS) return SOAP responses containing
            # non-UTF-8 bytes in track metadata, which the underlying library
            # surfaces as a UpnpCommunicationError wrapping UnicodeDecodeError.
            # Treat this as a transient metadata issue and keep the player
            # connected; the next poll will likely succeed.
            if isinstance(err.__cause__, UnicodeDecodeError):
                self.logger.debug("Ignoring non-UTF-8 SOAP response from device: %r", err)
                return
            # Some firmware (e.g. Busch-Jaeger 8216 U) announces a Content-Length one byte
            # larger than the complete body it sends; that is a quirk, not a lost connection.
            if isinstance(err.__cause__, ClientPayloadError) and isinstance(
                err.__cause__.__cause__, ContentLengthError
            ):
                self.logger.debug("Ignoring Content-Length mismatch from device: %r", err)
                return
            self.logger.debug("Device unavailable: %r", err)
            await self._device_disconnect()
            raise PlayerUnavailableError from err
        finally:
            self.force_poll = False
        self._check_audio_source_metadata()

    async def on_unload(self) -> None:
        """Handle logic when the player is unloaded from the Player controller."""
        await super().on_unload()
        await self._device_disconnect()

    async def _discover_frontier_power(self) -> None:
        """Use SSDP device identity and address; confirm FSAPI without switching power."""
        if self.device is None:
            return
        client = FrontierPowerClient.from_renderer(
            self.mass.http_session,
            self.device.manufacturer,
            self.description_url,
            model=self.device.model_name,
            model_description=self.device.model_description,
        )
        async with self._frontier_power_lock:
            previous = self._frontier_power_client
            if previous is not None and client is not None and previous.ip == client.ip:
                return
            self._frontier_power_client = client
            self._frontier_power_last_poll = float("-inf")
            self._update_frontier_power(None, reachable=False)
        await self._poll_frontier_power()

    async def _poll_frontier_power(self) -> None:
        """Read confirmed power on the regular poll, including in network standby."""
        if (
            self._frontier_power_client is None
            or self._frontier_power_lock.locked()
            or time.monotonic() - self._frontier_power_last_poll < POWER_POLL_INTERVAL
        ):
            return
        async with self._frontier_power_lock:
            self._frontier_power_last_poll = time.monotonic()
            try:
                state = await self._frontier_power_client.get_power()
            except FrontierPowerError:
                self._update_frontier_power(self._frontier_power_state, reachable=False)
                return
            self._update_frontier_power(state, reachable=True)
            if state and not self.device:
                self.force_poll = True

    def _update_frontier_power(self, state: bool | None, *, reachable: bool) -> None:
        """Publish the state to the linked physical Universal Player."""
        if self._frontier_power_state == state and self._frontier_power_reachable == reachable:
            return
        self._frontier_power_state = state
        self._frontier_power_reachable = reachable
        if self.protocol_parent_id and (
            parent := self.mass.players.get_player(self.protocol_parent_id)
        ):
            if parent.initialized.is_set():
                parent.refresh_state()

    async def _device_connect(self) -> None:
        """Connect DLNA/DMR Device."""
        self.logger.debug("Connecting to device at %s", self.description_url)

        async with self.lock:
            if self.device:
                self.logger.debug("Trying to connect when device already connected")
                return

            # Connect to the base UPNP device
            if TYPE_CHECKING:
                assert isinstance(self.provider, DLNAPlayerProvider)  # for type checking
            upnp_device = await self.provider.upnp_factory.async_create_device(self.description_url)

            # Create profile wrapper
            self.device = DmrDevice(upnp_device, self.provider.notify_server.event_handler)

            # Subscribe to event notifications
            try:
                self.device.on_event = self._handle_event
                await self.device.async_subscribe_services(auto_resubscribe=True)
            except UpnpResponseError as err:
                # Device rejected subscription request. This is OK, variables
                # will be polled instead.
                self.logger.debug("Device rejected subscription: %r", err)
            except UpnpError as err:
                # Don't leave the device half-constructed
                self.device.on_event = None
                self.device = None
                self.logger.debug("Error while subscribing during device connect: %r", err)
                raise
            else:
                # connect was successful, update device info
                self._attr_device_info = DeviceInfo(
                    model=self.device.model_name,
                    manufacturer=self.device.manufacturer,
                )
                # Add UDN (player_id) as UUID identifier for matching with other protocols
                # Strip the "uuid:" prefix if present for proper matching
                uuid_value = self.player_id
                if uuid_value.lower().startswith("uuid:"):
                    uuid_value = uuid_value[5:]
                self._attr_device_info.add_identifier(IdentifierType.UUID, uuid_value)
                # MAC address is NOT extracted from UUID because the last 12 chars
                # of UPnP UUIDs are unreliable — many devices put random/model
                # values there, not the real hardware MAC. Instead, the player
                # controller resolves the real MAC via ARP during registration
                # using the IP address extracted below.
                # Try to extract just the IP from the URL for matching
                # presentationURL may be relative (e.g. "/"), resolve it against the description URL
                with suppress(ValueError):
                    parsed = urlparse(
                        urljoin(self.description_url, self.device.device.presentation_url or "")
                    )
                    if parsed.hostname:
                        self._attr_device_info.add_identifier(
                            IdentifierType.IP_ADDRESS, parsed.hostname
                        )

    def _handle_event(
        self,
        service: UpnpService,
        state_variables: Sequence[UpnpStateVariable[Any]],
    ) -> None:
        """Handle state variable(s) changed event from DLNA device."""
        if not state_variables:
            # Indicates a failure to resubscribe, check if device is still available
            self.force_poll = True
            return
        poll_first = False
        if service.service_id == "urn:upnp-org:serviceId:AVTransport":
            for state_variable in state_variables:
                # Force a state refresh when player begins or pauses playback
                # to update the position info.
                if state_variable.name == "TransportState" and state_variable.value in (
                    TransportState.PLAYING,
                    TransportState.PAUSED_PLAYBACK,
                ):
                    self.force_poll = True
                    poll_first = True
                    self.logger.log(
                        VERBOSE_LOG_LEVEL,
                        "Received new state from event for Player %s: %s",
                        self.display_name,
                        state_variable.value,
                    )
        self.last_seen = time.time()
        self.mass.create_task(self._update_player(poll_first=poll_first))

    async def _update_player(self, poll_first: bool = False) -> None:
        """
        Update DLNA Player.

        :param poll_first: Refresh the device state before reading it, so that the
            position info belongs to the state that is about to be reported.
        """
        if poll_first:
            # an unavailable device is reported as such by the state update below
            with suppress(PlayerUnavailableError):
                await self.poll()
        prev_url = self._attr_current_media.uri if self._attr_current_media is not None else ""
        prev_state = self.state
        await self.set_dynamic_attributes()
        current_url = self._attr_current_media.uri if self._attr_current_media is not None else ""
        current_state = self.state

        if (prev_url != current_url) or (prev_state != current_state):
            # fetch track details on state or url change
            self.force_poll = True

        try:
            self.update_state()
        except (KeyError, TypeError):
            # at start the update might come faster than the config is initialized
            await asyncio.sleep(2)
            self.update_state()

    def _close_gapless_source(self) -> None:
        """End the experimental source and remove its HTTP routes."""
        if self._gapless_source is not None:
            self._gapless_source.close()
            self._gapless_source = None

    def _observe_live_metadata_transport(self, state: PlaybackState, uri: str) -> None:
        """Report an interruption after a test update and stop refreshing that stream."""
        live = self._live_metadata_session
        if live is None or live.last_sent_at is None:
            return
        if state != PlaybackState.IDLE and (not uri or uri == live.url):
            return
        if time.monotonic() - live.last_sent_at < 10:
            self.logger.warning(
                "DLNA live metadata test: playback stopped or URI changed shortly after "
                "the update on %s; disabling refresh for this stream",
                self.display_name,
            )
        self._live_metadata_session = None

    def _is_live_metadata_candidate(self, media: PlayerMedia, url: str) -> bool:
        """Allow only MA-owned continuous streams with a known session."""
        if not media.source_id or not media.queue_session_id:
            return False
        prefix = f"{self.mass.streams.base_url}/"
        if not url.startswith(prefix):
            return False
        path = url.removeprefix(prefix)
        return path.startswith(("flow/", "source/", "ugp/")) or (
            media.media_type == MediaType.RADIO and path.startswith("single/")
        )

    def _check_audio_source_metadata(self) -> None:
        """Check plugin metadata even if the mirrored player media event was missed."""
        live = self._live_metadata_session
        if live is None or live.media.media_type != MediaType.AUDIO_SOURCE:
            return
        current = self._current_live_metadata(live)
        if current is not None and (current.title, current.artist) != live.last_identity:
            self.on_player_media_updated()

    def _current_live_metadata(self, live: _LiveMetadataSession) -> PlayerMedia | None:
        """Get metadata from the owner of the same still-active playback session."""
        if (
            self._live_metadata_session is not live
            or not self.get_config_value(CONF_EXPERIMENTAL_LIVE_METADATA, False)
            or not self.available
            or self.device is None
            or self.device.transport_state != TransportState.PLAYING
            or self.device.current_track_uri != live.url
        ):
            return None
        parent: Player = self
        if self.protocol_parent_id:
            protocol_parent = self.mass.players.get_player(self.protocol_parent_id)
            if protocol_parent is None or protocol_parent.active_output_protocol != self.player_id:
                return None
            parent = protocol_parent
        source_id = live.media.source_id
        if not source_id:
            return None
        if source_id not in {parent.player_id, parent.state.active_group}:
            return None
        owner = self.mass.players.get_player(source_id)
        if owner is None or owner.state.playback_state != PlaybackState.PLAYING:
            return None
        session_id: str | None
        if session := self.mass.players.get_audio_source_session(source_id):
            if session.playback_session_id != live.media.queue_session_id:
                return None
            if live.media.media_type != MediaType.AUDIO_SOURCE:
                return None
            # Plugin metadata belongs to the audio source session, not the queue.
            # Read it directly rather than waiting for the mirrored PlayerState.
            metadata = session.stream_metadata
            if metadata is None or not metadata.title:
                return None
            return replace(
                live.media,
                title=metadata.title,
                artist=metadata.artist,
                album=metadata.album,
                image_url=metadata.image_url,
            )
        if live.media.media_type == MediaType.AUDIO_SOURCE:
            return None
        if self.mass.player_queues.get(source_id) is not None:
            session_id = self.mass.player_queues.queue_data(source_id).session_id
        else:
            return None
        if session_id != live.media.queue_session_id:
            return None
        current = owner.state.current_media
        if current is None or current.source_id != source_id or not current.title:
            return None
        return current

    async def _refresh_live_metadata(self, live: _LiveMetadataSession) -> None:
        """Send exactly one SetAVTransportURI with unchanged URI for new track metadata."""
        # Use the same member playback lock that individual and group commands use.
        # Never acquire a group lock from under it.
        lock_id = self.protocol_parent_id or self.player_id
        async with self.mass.players.get_player_lock(lock_id, PlayerLockPurpose.PLAYBACK):
            current = self._current_live_metadata(live)
            if current is None:
                self.logger.debug(
                    "DLNA live metadata test skipped on %s: no matching active stream/session",
                    self.display_name,
                )
                return
            identity = (current.title, current.artist)
            if identity == live.last_identity:
                return
            # Copy display fields only. Keep the original duration, media type, flags,
            # source/session and URL exactly as they were on the initial play command.
            metadata = replace(
                live.media,
                title=current.title,
                artist=current.artist,
                album=current.album,
                image_url=current.image_url,
            )
            combine = self.get_config_value(CONF_COMBINE_ARTIST_TITLE, False)
            didl = create_didl_metadata(
                metadata,
                live.url,
                combine_artist=combine,
                include_stream_metadata=True,
                unicode_text=True,
            )
            title = display_title(metadata, combine) or live.url
            assert self.device is not None
            live.last_identity = identity
            live.last_sent_at = time.monotonic()
            self.logger.info(
                "DLNA live metadata test on %s: sending %r using unchanged stream URI",
                self.display_name,
                title,
            )
            try:
                await self.device.async_set_transport_uri(live.url, title, didl)
            except (UpnpError, TimeoutError, OSError) as err:
                self._live_metadata_session = None
                self.logger.warning(
                    "DLNA live metadata test failed on %s; no retry or playback restart: %r",
                    self.display_name,
                    err,
                )
                return
            self.logger.info(
                "DLNA live metadata test on %s: renderer accepted update (continuity unverified)",
                self.display_name,
            )
            self._schedule_state_refresh()

    def _set_player_features(self) -> None:
        """Set Player Features based on config values and capabilities."""
        assert self.device is not None  # for type checking
        supported_features: set[PlayerFeature] = set()

        # Only add PLAY_MEDIA if the device actually supports playback
        # Passive speakers (like stereo pair satellites) don't have play capability
        if self.device.has_play_media:
            supported_features.add(PlayerFeature.PLAY_MEDIA)
            # there is no way to check if a dlna player support enqueuing
            # so we simply assume it does and if it doesn't
            # you'll find out at playback time and we log a warning
            supported_features.add(PlayerFeature.ENQUEUE)
            supported_features.add(PlayerFeature.GAPLESS_PLAYBACK)

        if self.device.has_volume_level:
            supported_features.add(PlayerFeature.VOLUME_SET)
        if self.device.has_volume_mute:
            supported_features.add(PlayerFeature.VOLUME_MUTE)
        if self.device.has_pause:
            supported_features.add(PlayerFeature.PAUSE)
        if self.device.has_next and self.device.has_previous:
            supported_features.add(PlayerFeature.NEXT_PREVIOUS)
        if self.device.has_seek_rel_time:
            supported_features.add(PlayerFeature.SEEK)
        self._attr_supported_features = supported_features

    async def _is_sonos_passive_speaker(self) -> bool:
        """
        Check if this is a Sonos passive stereo pair speaker.

        Queries the device's own topology. If that returns 403, the device is
        considered passive (passive satellites and speakers with UPnP disabled
        block topology queries). If successful, checks for Invisible="1" attribute.
        """
        if not self.device:
            return False

        manufacturer = (self.device.manufacturer or "").lower()
        if "sonos" not in manufacturer:
            return False

        # Extract base UUID (strip "uuid:" prefix and "_MR" suffix)
        our_uuid = self.player_id.removeprefix("uuid:").removesuffix("_MR")

        # Query this device's topology
        upnp_device = self.device.profile_device.root_device
        result = await self._check_invisible_in_topology(upnp_device, our_uuid)

        # Return the result: True if passive/403, False if active or check failed
        return result if result is not None else False

    async def _check_invisible_in_topology(
        self, upnp_device: UpnpDevice, our_uuid: str
    ) -> bool | None:
        """
        Check if our UUID is marked as Invisible in the topology.

        :param upnp_device: UPnP device to query
        :param our_uuid: Our device UUID to search for
        :return: True if invisible/403 error, False if visible, None if check failed
        """
        zone_topology_service = None
        for service in upnp_device.all_services:
            if "ZoneGroupTopology" in service.service_type:
                zone_topology_service = service
                break

        if not zone_topology_service:
            return None

        try:
            action = zone_topology_service.action("GetZoneGroupState")
            if not action:
                return None

            result = await action.async_call()
            zone_group_state_xml = result.get("ZoneGroupState", "")
            if not zone_group_state_xml:
                return None

            root = DefusedET.fromstring(zone_group_state_xml)
            for member in root.iter("ZoneGroupMember"):
                if member.get("UUID", "").upper() == our_uuid.upper():
                    return str(member.get("Invisible", "0")) == "1"

        except UpnpResponseError as err:
            # 403 Forbidden indicates passive satellite (blocks topology queries)
            if "403" in str(err):
                self.logger.debug(
                    "Sonos device %s returned 403 - treating as passive satellite",
                    our_uuid,
                )
                return True
            self.logger.log(
                VERBOSE_LOG_LEVEL,
                "Error checking Sonos zone topology: %s",
                err,
            )
        except (UpnpError, DefusedET.ParseError) as err:
            self.logger.log(
                VERBOSE_LOG_LEVEL,
                "Error checking Sonos zone topology: %s",
                err,
            )

        return None

    def _get_playback_state(self) -> PlaybackState | None:
        """Return current PlaybackState of the player."""
        if self.device is None:
            return None
        if self.device.transport_state is None:
            return PlaybackState.IDLE
        if self.device.transport_state in (
            TransportState.PLAYING,
            TransportState.TRANSITIONING,
        ):
            return PlaybackState.PLAYING
        if self.device.transport_state in (
            TransportState.PAUSED_PLAYBACK,
            TransportState.PAUSED_RECORDING,
        ):
            return PlaybackState.PAUSED
        if self.device.transport_state == TransportState.VENDOR_DEFINED:
            # Unable to map this state to anything reasonable, fallback to idle
            return PlaybackState.IDLE

        return PlaybackState.IDLE

    async def _poll_volume_state(self) -> None:
        """
        Poll the device for current volume/mute state and update player.

        Some DLNA devices don't send RenderingControl events for
        volume/mute changes initiated via UPnP actions, and the library
        skips polling RC state variables when subscribed to events.
        This forces a targeted poll to keep state in sync.
        """
        if not self.device:
            return
        actions: list[str] = []
        if self.device.has_volume_level:
            actions.append("GetVolume")
        if self.device.has_volume_mute:
            actions.append("GetMute")
        if not actions:
            return
        await self.device._async_poll_state_variables("RC", actions, InstanceID=0, Channel="Master")
        await self._update_player()

    def _schedule_state_refresh(self) -> None:
        """Read the transport state back shortly after a skip or seek."""
        # many devices send no event for these, which would leave the old track and
        # position on display until the next regular poll
        for index, delay in enumerate(COMMAND_REFRESH_DELAYS):
            self.mass.call_later(
                delay, self._refresh_state, task_id=f"dlna_refresh_{index}_{self.player_id}"
            )

    async def _refresh_state(self) -> None:
        """Poll the full device state and update the player."""
        if not self.device:
            # unloaded (or dropped) since the command was sent; a forced poll on a
            # disconnected device would reconnect and resubscribe it
            return
        # a subscribed device only re-reads its transport state on a forced poll
        self.force_poll = True
        await self._update_player(poll_first=True)

    async def _device_disconnect(self) -> None:
        """Destroy connections to the device."""
        self._close_gapless_source()
        self._live_metadata_session = None
        async with self.lock:
            if not self.device:
                self.logger.debug("Disconnecting from device that's not connected")
                return

            self.logger.debug("Disconnecting from %s", self.device.name)

            self.device.on_event = None
            old_device = self.device
            self.device = None
            self.set_available(False)
            await old_device.async_unsubscribe_services()
        self.update_state()

    async def _resubscribe(self) -> None:
        """Renew the event subscriptions of a device that responds again after a failed renewal."""
        async with self.lock:
            if not self.device or self.device.profile_device.available:
                return
            self.logger.debug("Resubscribing to %s after a failed event renewal", self.device.name)
            await self.device.async_unsubscribe_services()
            # the library marks the device unavailable on a failed renewal and never resets it
            self.device.profile_device.available = True
            try:
                await self.device.async_subscribe_services(auto_resubscribe=True)
            except UpnpResponseError as err:
                self.logger.debug("Device rejected subscription: %r", err)

    async def _force_avt_action(self, name: str) -> bool:
        """Call an AVTransport action regardless of CurrentTransportActions; False if absent."""
        assert self.device is not None  # for type checking
        action = self.device._action("AVT", name)
        if action is None:
            return False
        await action.async_call(InstanceID=0)
        return True
