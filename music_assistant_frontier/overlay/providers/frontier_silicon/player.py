"""One physical Frontier receiver. FSAPI controls it; a DMR receives MA audio."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from urllib.parse import urlsplit, urlunsplit

from async_upnp_client.exceptions import UpnpError
from async_upnp_client.profiles.dlna import DmrDevice, PlayMode, TransportState
from music_assistant_models.config_entries import ConfigEntry, ConfigValueOption
from music_assistant_models.enums import (
    ConfigEntryType, ContentType, IdentifierType, MediaType, PlaybackState, PlayerFeature,
)
from music_assistant_models.errors import PlayerCommandFailed
from music_assistant_models.player import DeviceInfo, PlayerSource

from music_assistant.constants import (
    CONF_ENTRY_FLOW_MODE, CONF_ENTRY_OUTPUT_CODEC_HIDDEN, CONF_OUTPUT_CODEC,
)
from music_assistant.models.player import Player

from .fsapi import FSError, endpoint_host
from .groups import CLIENT, SERVER, GroupState, read_group, same_group
from .metadata import didl, spotify_track_snapshot

BASE_FEATURES = {PlayerFeature.POWER, PlayerFeature.VOLUME_SET, PlayerFeature.VOLUME_MUTE,
                 PlayerFeature.PAUSE}
DIDL_FEATURES = {PlayerFeature.PLAY_MEDIA, PlayerFeature.ENQUEUE, PlayerFeature.GAPLESS_PLAYBACK}
FIXED_CODECS = ("flac", "mp3", "wav")
CONF_FRONTIER_CODEC = "frontier_codec"
CONF_SPOTIFY_METADATA_SWITCH = "frontier_spotify_metadata_switch"


class FrontierPlayer(Player):
    """Native player with hardware grouping, power and source state."""

    _attr_needs_poll = True
    _attr_poll_interval = 10

    def __init__(self, provider, player_id, name, version, api, renderer_id):
        # The base class creates the config using the initial device name.
        self._attr_name = name
        super().__init__(provider, player_id)
        self.radio_name = name
        self.api = api
        self.renderer_id = renderer_id
        self.group = GroupState(None, None)
        self.protocol_version = None
        self._renderer = None
        self._renderer_url = None
        self._command_lock = asyncio.Lock()
        self._ma_media = None
        self._next_media = None
        self._spotify_next_until = 0.0
        self._modes = {}
        self._mode = None
        self._steps = None
        self._last_mode_refresh = 0.0
        self._attr_device_info = DeviceInfo(model="Frontier Smart Radio", manufacturer="Frontier Silicon")
        self._attr_device_info.ip_address = api.ip
        if renderer_id:
            self._attr_device_info.add_identifier(IdentifierType.UUID, renderer_id)
        self._attr_supported_features = set(BASE_FEATURES)
        if renderer_id:
            self._attr_supported_features.add(PlayerFeature.PLAY_MEDIA)
        self._attr_supported_sample_rates = [(44100, 24), (48000, 24)]
        self._attr_available = True
        self.logger.debug("Native Frontier device %s (%s)", name, version)

    @property
    def prefer_native_grouping(self):
        return True

    @property
    def native_grouping_requires_own_stream(self):
        # Our native player owns the DMR transport, not a second DLNA protocol.
        return True

    @property
    def playback_state_is_active(self):
        return self._attr_playback_state in (PlaybackState.PLAYING, PlaybackState.PAUSED)

    @property
    def requires_flow_mode(self):
        # Never force a continuous stream just because a receiver does not
        # advertise SetNext; MA can also start the next queue item itself.
        return False

    def is_native_group_compatible(self, other):
        return (isinstance(other, FrontierPlayer) and other.provider is self.provider
                and self.group.known and other.group.known
                and (self.protocol_version is None or other.protocol_version is None
                     or self.protocol_version == other.protocol_version))

    async def get_config_entries(self):
        return [
            CONF_ENTRY_FLOW_MODE, CONF_ENTRY_OUTPUT_CODEC_HIDDEN,
            ConfigEntry(key=CONF_FRONTIER_CODEC, type=ConfigEntryType.STRING,
                        default_value=self._legacy_codec(), label="Frontier: Ausgabeformat",
                        description="Automatisch: MP3/AAC als MP3, verlustfrei einzeln FLAC 24 Bit, "
                                    "in nativen Gruppen WAV 16 Bit. Die Auswahl des Gruppenleiters gilt.",
                        options=[ConfigValueOption(value="auto", title="Automatisch (nach Quelle)"),
                                 *[ConfigValueOption(value=codec, title=("FLAC (Gruppe: WAV)" if codec == "flac" else codec.upper())) for codec in FIXED_CODECS]],
                        advanced=False),
            ConfigEntry(key=CONF_SPOTIFY_METADATA_SWITCH, type=ConfigEntryType.BOOLEAN,
                        default_value=False, label="Spotify Connect: Metadaten bei Titelwechsel (WAV)",
                        description="Nur Spotify-Connect-WAV-Ausgabe (auch native Gruppen): Titel, "
                                    "Interpret, Album und Cover bei Titelwechsel übergeben. "
                                    "Kurze hörbare Unterbrechung möglich. Aus: kontinuierlicher Stream.",
                        advanced=False),
            ConfigEntry(key="replace_pause_with_stop", type=ConfigEntryType.BOOLEAN,
                        default_value=True, label="Pause durch Stopp ersetzen", advanced=True),
        ]

    async def reconnect(self, api, renderer_id):
        async with self._command_lock:
            self.api = api
            self.renderer_id = renderer_id
            self._attr_device_info.ip_address = api.ip
            self._renderer = None
            self._renderer_url = None
            self._last_mode_refresh = 0

    def renderer_location_changed(self, location):
        if self._renderer_url and location != self._renderer_url:
            self._renderer_url = None
        if self.renderer_id and endpoint_host(location) == self.api.ip:
            self._attr_supported_features.add(PlayerFeature.PLAY_MEDIA)
            self.update_state()

    def set_group_members(self, members):
        if self._attr_group_members == members:
            return False
        self._attr_group_members = members
        return True

    async def refresh_group(self):
        self.group = await read_group(self.api)
        if self.group.known:
            self._attr_supported_features.add(PlayerFeature.SET_MEMBERS)
            self._attr_can_group_with = {self.provider_id}
        else:
            self._attr_supported_features.discard(PlayerFeature.SET_MEMBERS)
            self._attr_can_group_with.clear()

    async def set_members(self, player_ids_to_add=None, player_ids_to_remove=None):
        await self.provider.change_group(self, player_ids_to_add or [], player_ids_to_remove or [])

    async def ensure_power(self):
        value = await self.api.get("sys.power")
        if value == 1:
            self._attr_powered = True
            return
        if value != 0:
            raise FSError("The radio did not report its power state")
        await self.api.set("sys.power", 1)
        for _ in range(10):
            await asyncio.sleep(.5)
            if await self.api.get("sys.power") == 1:
                self._attr_powered = True
                self.update_state()
                return
        raise FSError("Radio did not confirm power-on")

    async def power(self, powered):
        try:
            async with self._command_lock:
                if powered:
                    await self.ensure_power()
                else:
                    if self._ma_media is not None and self.group.role != CLIENT:
                        await self._stop_locked()
                    await self.api.set("sys.power", 0)
                    for _ in range(10):
                        await asyncio.sleep(.5)
                        if await self.api.get("sys.power") == 0:
                            self._attr_powered = False
                            self._clear_media()
                            self._attr_playback_state = PlaybackState.IDLE
                            break
                    else:
                        raise FSError("Radio did not confirm standby")
                self.update_state()
        except (FSError, UpnpError) as err:
            raise PlayerCommandFailed(str(err)) from None

    async def volume_set(self, volume_level):
        try:
            async with self._command_lock:
                if not self._steps:
                    self._steps = await self.api.get("sys.caps.volumeSteps")
                if type(self._steps) is not int or self._steps <= 0:
                    raise FSError("The radio did not report its volume scale")
                value = round(max(0, min(100, volume_level)) * self._steps / 100)
                await self.api.set("sys.audio.volume", value)
                actual = await self.api.get("sys.audio.volume")
                if type(actual) is int:
                    self._attr_volume_level = round(100 * actual / self._steps)
                self.update_state()
        except FSError as err:
            raise PlayerCommandFailed(str(err)) from None

    async def volume_mute(self, muted):
        try:
            async with self._command_lock:
                await self.api.set("sys.audio.mute", int(muted))
                actual = await self.api.get("sys.audio.mute")
                self._attr_volume_muted = bool(actual) if actual in (0, 1) else None
                self.update_state()
        except FSError as err:
            raise PlayerCommandFailed(str(err)) from None

    async def select_source(self, source):
        mode = next((key for key, row in self._modes.items()
                     if source == f"frontier_mode_{key}" and row.get("selectable") == 1), None)
        if mode is None:
            raise PlayerCommandFailed("Unknown or unavailable native source")
        try:
            async with self._command_lock:
                await self.ensure_power()
                if self._ma_media is not None:
                    await self._stop_locked()
                await self.api.set("sys.mode", mode)
                for _ in range(10):
                    if await self.api.get("sys.mode") == mode:
                        self._mode = mode
                        self._attr_active_source = source
                        self.update_state()
                        return
                    await asyncio.sleep(.5)
                raise FSError("Radio did not confirm source change")
        except (FSError, UpnpError) as err:
            raise PlayerCommandFailed(str(err)) from None

    async def play_media(self, media):
        async with self.provider.group_lock, self._command_lock:
            renderer = None
            uri_attempted = False
            try:
                await self.ensure_power()
                await self.refresh_group()
                if self.group.role == CLIENT:
                    raise FSError("Start playback on the native group leader")
                renderer = await self._get_renderer(wait=True)
                if self._ma_media is not None:
                    await self._stop_dmr(renderer)
                self._clear_media()
                url, codec = await self._resolve_url(media)
                handoff_media = media
                spotify_uri = None
                if media.media_type == MediaType.AUDIO_SOURCE:
                    try:
                        handoff_media, origin, track_duration, spotify_uri = spotify_track_snapshot(self.mass, media)
                        self.logger.debug("Frontier Spotify initial metadata: %s; title=%s; duration=%s (not declared on live URI)",
                                          origin, handoff_media.title, track_duration)
                    except (AttributeError, TypeError, ValueError):
                        # Metadata is best-effort; do not make a playing source
                        # fail merely because its metadata is not yet available.
                        self.logger.debug("Frontier source metadata snapshot unavailable", exc_info=True)
                relay = self.provider.wav_relays.get(url)
                if (relay and relay.live and media.media_type == MediaType.AUDIO_SOURCE
                        and self.get_config_value(CONF_SPOTIFY_METADATA_SWITCH, False)):
                    # Only the existing WAV path is eligible; keep MP3/FLAC
                    # and the default continuous source completely untouched.
                    session = self.mass.players.get_audio_source_session(media.source_id)
                    source_provider = self.mass.get_provider(session.provider_instance_id) if session else None
                    if (source_provider and source_provider.domain == "spotify_connect"
                            and session.playback_session_id == media.queue_session_id):
                        relay.transition = self._spotify_transition(media, spotify_uri, renderer)
                metadata = self._transport_metadata(handoff_media, url, codec)
                uri_attempted = True
                await renderer.async_set_transport_uri(url, handoff_media.title or "Music Assistant", metadata)
                if renderer._action("AVT", "SetPlayMode") is not None:
                    try:
                        await renderer.async_set_play_mode(PlayMode.NORMAL)
                    except UpnpError:
                        self.logger.debug("Renderer did not accept NORMAL play mode")
                await renderer.async_wait_for_can_play(10)
                await renderer.async_play()
                self._ma_media = replace(media, uri=url)
                self._next_media = None
                self._attr_current_media = self._ma_media
                self._attr_active_source = None
                self._attr_playback_state = PlaybackState.PLAYING
                self._attr_elapsed_time = 0
                self._attr_elapsed_time_last_updated = time.time()
                self.update_state()
                if self.group.role == SERVER:
                    await self._check_distribution(renderer)
            except (FSError, UpnpError, TimeoutError, ValueError) as err:
                if uri_attempted and renderer is not None:
                    try:
                        await self._stop_dmr(renderer)
                    except (FSError, UpnpError, TimeoutError):
                        self.logger.warning("Could not stop failed Frontier playback")
                self._clear_media()
                self._attr_playback_state = PlaybackState.IDLE
                self.update_state()
                raise PlayerCommandFailed(f"Frontier playback: {err}") from None

    def _spotify_transition(self, media, track_uri, renderer):
        """Return the one-shot-per-track cue handler for this source selection."""
        disabled = False

        async def transition(current):
            nonlocal track_uri, disabled
            if disabled:
                return None
            try:
                snapshot, _, _, identity = spotify_track_snapshot(self.mass, media)
                if not identity or identity == track_uri:
                    return None
                async with self._command_lock:
                    if (current.closed or self._ma_media is None
                            or self._ma_media.queue_session_id != media.queue_session_id
                            or self._ma_media.uri != current.url
                            or self._next_media is not None
                            or not self.get_config_value(CONF_SPOTIFY_METADATA_SWITCH, False)):
                        return None
                    # Re-read after the lock: a skip may have superseded the metadata.
                    snapshot, _, _, identity = spotify_track_snapshot(self.mass, media)
                    if not identity or identity == track_uri:
                        return None
                    relay = self.provider.wav_relays.create(
                        self.player_id, self.api.ip, current.upstream, current.rate, None, current.bits
                    )
                    # Prevent an eager GET during SetNext from opening a second
                    # Spotify request. The active producer hands over its PCM.
                    relay.producer = asyncio.current_task()
                    try:
                        await asyncio.wait_for(renderer.async_set_next_transport_uri(
                            relay.url, snapshot.title or "Spotify Connect",
                            self._transport_metadata(snapshot, relay.url, "wav")), 5)
                    except (UpnpError, TimeoutError, ValueError, AttributeError, TypeError, FSError):
                        relay.producer = None
                        self.provider.wav_relays.discard(relay.url)
                        disabled = True
                        self.logger.warning("Frontier Spotify Next rejected; keeping continuous audio")
                        return None
                    except asyncio.CancelledError:
                        relay.producer = None
                        self.provider.wav_relays.discard(relay.url)
                        raise
                    self._next_media = replace(self._ma_media, uri=relay.url)
                    self._spotify_next_until = time.monotonic() + 15
                    track_uri = identity
                    self.logger.info("Frontier Spotify metadata transition: %s", snapshot.title)
                    return relay
            except (AttributeError, TypeError, ValueError, FSError):
                disabled = True
                self.logger.debug("Frontier Spotify transition unavailable; keeping continuous audio",
                                  exc_info=True)
                return None

        return transition

    async def enqueue_next_media(self, media):
        # Only MA's ordinary finite queue items use native SetNext.
        async with self._command_lock:
            url = None
            try:
                renderer = await self._get_renderer()
                url, codec = await self._resolve_url(media)
                relay = self.provider.wav_relays.get(url)
                if self._is_live(media, url) or (relay and relay.live):
                    self.provider.wav_relays.discard(url)
                    return
                await renderer.async_set_next_transport_uri(url, media.title or "Music Assistant",
                                                            self._transport_metadata(media, url, codec))
                if self._next_media is not None:
                    self.provider.wav_relays.discard(self._next_media.uri)
                self._next_media = replace(media, uri=url)
            except (FSError, UpnpError, TimeoutError, ValueError) as err:
                if url:
                    self.provider.wav_relays.discard(url)
                self.logger.warning("Native SetNext not accepted on %s: %s", self.radio_name, type(err).__name__)
                self._attr_supported_features.discard(PlayerFeature.ENQUEUE)
                self._attr_supported_features.discard(PlayerFeature.GAPLESS_PLAYBACK)
                self.update_state()

    async def play(self):
        await self._transport("play")

    async def pause(self):
        if self._ma_media is not None and self.get_config_value("replace_pause_with_stop", True):
            await self.stop()
            return
        await self._transport("pause")

    async def stop(self):
        async with self._command_lock:
            try:
                await self._stop_locked()
                self.update_state()
            except (FSError, UpnpError, TimeoutError) as err:
                raise PlayerCommandFailed(f"Frontier stop: {err}") from None

    async def stop_for_group(self):
        # A standalone, paused native Spotify source is already quiescent.
        # The Block rejects FSAPI Stop in this state; a successful stop of
        # active audio is still required for every other source.
        async with self._command_lock:
            try:
                if self._ma_media is None and await self._native_spotify_paused():
                    self.logger.debug("Frontier group: %s already paused in native Spotify; no Stop needed",
                                      self.radio_name)
                    return
                await self._stop_locked()
                self.update_state()
            except (FSError, UpnpError, TimeoutError) as err:
                raise PlayerCommandFailed(f"Frontier stop: {err}") from None

    async def _native_spotify_paused(self):
        if await self._optional("play.status") != 3:
            return False
        mode = await self._optional("sys.mode")
        if mode is None:
            return False
        try:
            rows = await self.api.list("sys.caps.validModes")
        except FSError:
            return False
        # Resolve the source ID dynamically rather than hard-coding mode 1.
        if not any(str(row.get("key")) == str(mode)
                   and str(row.get("id", "")).casefold() == "spotify" for row in rows):
            return False
        return (await self._optional("sys.mode") == mode
                and await self._optional("play.status") == 3)

    async def next_track(self):
        await self._transport("next")

    async def previous_track(self):
        await self._transport("previous")

    async def poll(self):
        async with self._command_lock:
            try:
                power = await self.api.get("sys.power")
                if power not in (0, 1):
                    raise FSError("Unknown power state")
                self._attr_available = True
                self._attr_powered = bool(power)
                # Network standby remains a reachable native device.
                try:
                    await self.refresh_group()
                except FSError:
                    self.group = GroupState(None, None)
                    self._attr_can_group_with.clear()
                    self._attr_supported_features.discard(PlayerFeature.SET_MEMBERS)
                if self.protocol_version is None and self.group.known:
                    self.protocol_version = await self._optional("multiroom.caps.protocolVersion")
                if not power:
                    self._clear_media()
                    self._attr_playback_state = PlaybackState.IDLE
                    return
                if self._steps is None:
                    self._steps = await self._optional("sys.caps.volumeSteps")
                volume = await self._optional("sys.audio.volume")
                if type(volume) is int and type(self._steps) is int and self._steps > 0:
                    self._attr_volume_level = min(100, round(100 * volume / self._steps))
                muted = await self._optional("sys.audio.mute")
                self._attr_volume_muted = bool(muted) if muted in (0, 1) else None
                if time.monotonic() - self._last_mode_refresh > 120 or not self._modes:
                    await self._load_modes()
                if self.renderer_id and self.provider.renderers.get(self.renderer_id):
                    if self._renderer is None:
                        try:
                            await self._get_renderer()
                        except (FSError, UpnpError, TimeoutError):
                            pass
                self._mode = await self._optional("sys.mode")
                status = await self._optional("play.status")
                if self._ma_media is not None:
                    if await self._poll_ma():
                        return
                if type(status) is int:
                    self._attr_playback_state = {
                        1: PlaybackState.PLAYING, 2: PlaybackState.PLAYING,
                        3: PlaybackState.PAUSED,
                    }.get(status, PlaybackState.IDLE)
                self._attr_active_source = f"frontier_mode_{self._mode}" if self._mode in self._modes else None
                await self._poll_native_metadata()
            except FSError:
                self._attr_available = False
                self.group = GroupState(None, None)
                self._attr_can_group_with.clear()
                self._attr_supported_features.discard(PlayerFeature.SET_MEMBERS)
            finally:
                self.provider.publish_groups()
                self.update_state()

    async def _optional(self, node):
        try:
            return await self.api.get(node)
        except FSError:
            return None

    async def _load_modes(self):
        try:
            rows = await self.api.list("sys.caps.validModes")
        except FSError:
            return
        self._last_mode_refresh = time.monotonic()
        modes = {}
        for row in rows:
            try:
                key = int(row["key"])
            except (KeyError, ValueError, TypeError):
                continue
            if row.get("selectable") == 1 and isinstance(row.get("label"), str):
                modes[key] = row
        self._modes = modes
        self._attr_source_list = [
            PlayerSource(id=f"frontier_mode_{key}", name=row["label"], passive=False,
                         can_play_pause=True, can_seek=False, can_next_previous=False)
            for key, row in modes.items()
        ]
        if modes:
            self._attr_supported_features.add(PlayerFeature.SELECT_SOURCE)

    async def _get_renderer(self, wait=False):
        if wait and self.renderer_id:
            for _ in range(10):
                if self.provider.renderers.get(self.renderer_id):
                    break
                await asyncio.sleep(.5)
        location = self.provider.renderers.get(self.renderer_id)
        if not location or endpoint_host(location) != self.api.ip:
            raise FSError("No matching DLNA renderer has been discovered for this radio")
        if self._renderer is None or self._renderer_url != location:
            device = await self.provider.upnp_factory.async_create_device(location)
            renderer = DmrDevice(device, None)
            if not renderer.has_play_media:
                raise FSError("The radio has no AVTransport playback capability")
            self._renderer = renderer
            self._renderer_url = location
            self._attr_supported_features.add(PlayerFeature.PLAY_MEDIA)
            if renderer._action("AVT", "SetNextAVTransportURI") is not None:
                self._attr_supported_features.update(DIDL_FEATURES)
        return self._renderer

    def _legacy_codec(self):
        # Preserve .7 behavior when migrating a player with auto codec disabled.
        if self.get_config_value("automatic_codec", True):
            return "auto"
        value = self.get_config_value(CONF_OUTPUT_CODEC, "flac")
        return "mp3" if value == "aac" else value if value in FIXED_CODECS else "flac"

    async def _resolve_url(self, media):
        url = await self.mass.streams.resolve_stream_url(self.player_id, media)
        if not url.startswith(self.mass.streams.base_url + "/"):
            return url, None
        parts = urlsplit(url)
        path = parts.path
        if not path.startswith(("/single/", "/flow/", "/source/")):
            return url, None
        preferred = self.get_config_value(CONF_FRONTIER_CODEC, self._legacy_codec())
        if preferred == "aac":  # migrate 2.10.16.8 settings; Block cannot play AAC
            preferred = "mp3"
        source = None
        source_rate = None
        if media.source_id and media.queue_item_id:
            item = self.mass.player_queues.get_item(media.source_id, media.queue_item_id)
            if item and item.streamdetails:
                fmt = item.streamdetails.audio_format
                source = fmt.codec_type if fmt.codec_type != ContentType.UNKNOWN else fmt.content_type
                source_rate = getattr(fmt, "sample_rate", None)
        if preferred == "mp3" or source in (ContentType.AAC, ContentType.MP4A):
            codec = "mp3"
        elif preferred in ("flac", "wav"):
            codec = preferred
        elif source == ContentType.MP3 or (media.media_type == MediaType.RADIO and source != ContentType.FLAC):
            # Unknown radio codec defaults to the compatible MP3 path.
            codec = "mp3"
        else:
            codec = "flac"
        grouped = self.group.role == SERVER and self.group.attached != 0
        if grouped and codec == "flac":
            codec = "wav"
        if codec == "wav":
            rate = 48000 if source_rate and source_rate >= 48000 else 44100
            duration = None if self._is_live(media, url) else (
                getattr(media, "stream_duration", None) or getattr(media, "duration", None)
            )
            # The rate is encoded in the internal PCM request so HEAD does not
            # have to open the source just to know its WAV header and size.
            bits = 16 if grouped else 24
            pcm_path = path.rsplit(".", 1)[0] + f".pcm;frontier_rate={rate}"
            if bits == 16:
                pcm_path += ";frontier_bits=16"
            upstream = urlunsplit(parts._replace(path=pcm_path))
            relay = self.provider.wav_relays.create(
                self.player_id, self.api.ip, upstream, rate, duration, bits
            )
            self.logger.info("Frontier WAV: %s %d Hz / %d bit stereo; %s length=%d group=%s",
                             self.radio_name, rate, bits, "live" if relay.live else "track",
                             relay.size, grouped)
            return relay.url, codec
        new_path = path.rsplit(".", 1)[0] + "." + codec
        self.logger.debug("Frontier output on %s: selection=%s codec=%s", self.radio_name, preferred, codec)
        return urlunsplit(parts._replace(path=new_path)), codec

    def _transport_metadata(self, media, url, codec):
        relay = self.provider.wav_relays.get(url)
        return didl(media, url, codec, live=relay.live if relay else self._is_live(media, url),
                    size=relay.size if relay else None)

    @staticmethod
    def _is_live(media, url):
        return (media.media_type in (MediaType.RADIO, MediaType.FLOW_STREAM, MediaType.AUDIO_SOURCE)
                or urlsplit(url).path.startswith(("/flow/", "/source/")))

    async def _poll_ma(self):
        try:
            r = await self._get_renderer()
            await r.async_update(do_ping=True)
        except (UpnpError, FSError, TimeoutError):
            return False
        current = r.current_track_uri
        if self._next_media is not None and current == self._next_media.uri:
            self.provider.wav_relays.discard(self._ma_media.uri)
            self._ma_media = self._next_media
            self._next_media = None
        elif current and current != self._ma_media.uri and not current.startswith(self.mass.streams.base_url + "/"):
            self._clear_media()
            return False
        state = r.transport_state
        if state is None:
            return False
        self._attr_playback_state = {
            TransportState.PLAYING: PlaybackState.PLAYING,
            TransportState.TRANSITIONING: PlaybackState.PLAYING,
            TransportState.PAUSED_PLAYBACK: PlaybackState.PAUSED,
        }.get(state, PlaybackState.IDLE)
        # In the tested native transition the client briefly loads. Do not
        # report an idle group while a successful Spotify Next is taking over.
        if (self._attr_playback_state == PlaybackState.IDLE
                and time.monotonic() < self._spotify_next_until):
            self._attr_playback_state = PlaybackState.PLAYING
        self._attr_active_source = None
        self._attr_current_media = self._ma_media
        position = r.media_position
        if position is not None:
            self._attr_elapsed_time = float(position)
            stamp = r.media_position_updated_at
            self._attr_elapsed_time_last_updated = stamp.timestamp() if stamp else time.time()
        if self._attr_playback_state == PlaybackState.IDLE and (
                self._next_media is None or self._spotify_next_until
        ):
            self._clear_media()
        return True

    async def _poll_native_metadata(self):
        if self._attr_playback_state == PlaybackState.IDLE:
            self._attr_current_media = None
            self._attr_elapsed_time = None
            return
        position = await self._optional("play.position")
        if type(position) is int:
            self._attr_elapsed_time = position / 1000
            self._attr_elapsed_time_last_updated = time.time()
        # A failed DMR poll must not replace the MA queue identity with a native
        # synthetic URI. FSAPI values only describe the actual radio display.
        if self._ma_media is not None:
            self._attr_current_media = self._ma_media
            self._attr_active_source = None
            return
        title = await self._optional("play.info.name")
        if not isinstance(title, str):
            return
        text = await self._optional("play.info.text")
        artist = await self._optional("play.info.artist")
        album = await self._optional("play.info.album")
        duration = await self._optional("play.info.duration")
        cover = await self._optional("play.info.graphicUri")
        if await self._optional("play.info.name") != title:
            return  # do not mix fields from two titles
        self.set_current_media(
            uri=f"frontier://{self.player_id}/{self._mode}", clear_all=True,
            title=title or (text if isinstance(text, str) else None),
            artist=artist if isinstance(artist, str) else None,
            album=album if isinstance(album, str) else None,
            duration=duration // 1000 if type(duration) is int and duration > 0 else None,
            image_url=cover if isinstance(cover, str) and cover.startswith(("http://", "https://")) else None,
        )

    async def _check_distribution(self, renderer):
        # Only the group server receives an MA URI. Read back the firmware
        # source flag and member topology; never pretend these prove audible sync.
        streamable = await self._optional("multiroom.group.streamable")
        if streamable == 0:
            await asyncio.sleep(1)
            streamable = await self._optional("multiroom.group.streamable")
        await self.refresh_group()
        self.provider.publish_groups()
        self.logger.info("Frontier native audio: server=%s members=%s source_streamable=%s",
                         self.radio_name, self.group.attached, streamable)
        if self.group.role != SERVER or streamable == 0:
            raise FSError("Frontier firmware did not confirm that this source can be distributed")
        peers = [p for p in self.provider.players if isinstance(p, FrontierPlayer)
                 and same_group(self.group, p.group)]
        for p in peers:
            status = await p._optional("multiroom.device.clientStatus")
            self.logger.debug("Frontier hardware client %s status=%s", p.radio_name, status)

    async def _transport(self, action):
        async with self._command_lock:
            try:
                if self._ma_media is not None:
                    renderer = await self._get_renderer()
                    await getattr(renderer, "async_" + action)()
                else:
                    if action == "play":
                        status = await self.api.get("play.status")
                        if status in (1, 2):
                            return
                    await self.api.set("play.control", {"play": 1, "pause": 2, "next": 3, "previous": 4}[action])
            except (FSError, UpnpError, TimeoutError) as err:
                raise PlayerCommandFailed(f"Frontier control: {err}") from None

    @staticmethod
    async def _stop_dmr(renderer):
        if renderer.can_stop:
            await renderer.async_stop()
        elif (action := renderer._action("AVT", "Stop")) is not None:
            await action.async_call(InstanceID=0)
        else:
            raise FSError("No native Stop action available")

    async def _stop_locked(self):
        if self._ma_media is not None:
            await self._stop_dmr(await self._get_renderer())
        else:
            status = await self.api.get("play.status")
            if status in (1, 2, 3):
                await self.api.set("play.control", 0)
        self._clear_media()
        self._attr_playback_state = PlaybackState.IDLE

    def _clear_media(self):
        self._spotify_next_until = 0.0
        self.provider.wav_relays.discard_player(self.player_id)
        self._ma_media = None
        self._next_media = None
        self._attr_current_media = None
        self._attr_elapsed_time = None
