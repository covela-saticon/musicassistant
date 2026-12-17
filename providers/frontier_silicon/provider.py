"""Automatically find Frontier devices already discovered by Music Assistant's DLNA provider."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from time import monotonic

from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import ConfigEntryType, PlaybackState

from music_assistant.models.player_provider import PlayerProvider

from .fsapi import DEFAULT_PIN, FrontierPowerClient, FrontierPowerError, validate_pin
from .profile_actions import BlockProfileMixin
from .protocol import FrontierControlProtocol, frontier_protocol_id

CONF_NATIVE_POWER = "native_power"
CONF_FSAPI_PIN = "fsapi_pin"


def valid_pin(value: object) -> bool:
    """Validate a configured four-digit local device PIN."""
    if not isinstance(value, str):
        return False
    try:
        validate_pin(value)
    except ValueError:
        return False
    return True


class FrontierProvider(BlockProfileMixin, PlayerProvider):
    """An independent provider using the MA 2.11 protocol registration API."""

    async def get_config_entries(self) -> tuple[ConfigEntry, ...]:
        """Configure native power once for all recognized radios."""
        return (
            ConfigEntry(
                key=CONF_NATIVE_POWER,
                type=ConfigEntryType.BOOLEAN,
                label="Native power control",
                description="Use native FSAPI standby control for compatible devices.",
                default_value=True,
            ),
            ConfigEntry(
                key=CONF_FSAPI_PIN,
                type=ConfigEntryType.SECURE_STRING,
                label="FSAPI PIN",
                description="Four-digit local device PIN, shared by recognized receivers.",
                default_value=DEFAULT_PIN,
                validate=valid_pin,
            ),
            ConfigEntry(key="extended_metadata", type=ConfigEntryType.BOOLEAN,
                        label="Forward available track metadata", default_value=True),
            ConfigEntry(key="combine_artist_title", type=ConfigEntryType.BOOLEAN,
                        label="Combine artist and title on receiver display", default_value=True),
            ConfigEntry(key="force_flac24", type=ConfigEntryType.BOOLEAN,
                        label="24-bit FLAC on compatible Block receivers", default_value=True),
            ConfigEntry(key="automatic_output_codec", type=ConfigEntryType.BOOLEAN,
                        label="Automatic source-based codec (radio MP3)", default_value=True),
            ConfigEntry(key="gapless_source", type=ConfigEntryType.BOOLEAN,
                        label="Experimental gapless source", default_value=False),
            ConfigEntry(key="gapless_group", type=ConfigEntryType.BOOLEAN,
                        label="Experimental gapless group playback", default_value=False),
            ConfigEntry(key="gapless_precue", type=ConfigEntryType.BOOLEAN,
                        label="Prepare next Spotify title early", default_value=False),
            ConfigEntry(key="gapless_segment_length", type=ConfigEntryType.BOOLEAN,
                        label="Tested fixed length for gapless segments only", default_value=True),
            *(await self.profile_config_entries()),
        )

    async def handle_async_init(self) -> None:
        """Initialize discovery without changing the DLNA provider."""
        self._discovery_lock = asyncio.Lock()
        self._discovery_task: asyncio.Task | None = None
        self._stopping = False
        self._retry_after: dict[str, float] = {}

    @property
    def fsapi_pin(self) -> str:
        """Return the configured PIN, validated before a network request."""
        return validate_pin(self.get_config_value(CONF_FSAPI_PIN, DEFAULT_PIN))

    async def loaded_in_mass(self) -> None:
        """Find existing devices, then discover newly available ones."""
        if self.get_config_value(CONF_NATIVE_POWER, True):
            self._discovery_task = asyncio.create_task(self._discovery_loop())

    async def unload(self, is_removed: bool = False) -> None:
        """Stop discovery; MA unloads our own registered protocols."""
        self._stopping = True
        if self._discovery_task:
            self._discovery_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._discovery_task
            self._discovery_task = None
        async with self._discovery_lock:
            pass

    async def _discovery_loop(self) -> None:
        while not self._stopping:
            try:
                await self.discover_players()
            except Exception:
                self.logger.exception("Frontier device discovery failed")
            await asyncio.sleep(30)

    async def discover_players(self) -> None:
        """Probe eligible, idle DLNA renderers, not unrelated network hosts."""
        if self._stopping or not self.get_config_value(CONF_NATIVE_POWER, True):
            return
        async with self._discovery_lock:
            dlna = self.mass.get_provider("dlna")
            if not isinstance(dlna, PlayerProvider):
                return
            for renderer in tuple(dlna.protocols):
                if self._stopping:
                    return
                protocol_id = frontier_protocol_id(renderer.protocol_id)
                if self.get_protocol(protocol_id):
                    continue
                if not self.mass.players.wants_protocol(protocol_id):
                    continue
                if self._retry_after.get(protocol_id, 0) > monotonic():
                    continue
                if not renderer.player or renderer.player.own_protocol is not None:
                    # Do not replace native Sonos, HEOS or other existing controls.
                    continue
                if renderer.playback_state != PlaybackState.IDLE:
                    continue
                if renderer.player.active_group or renderer.player.synced_to:
                    continue
                # Avoid importing the DLNA module at community catalog import time:
                # its optional dependencies may not yet be installed.
                device = getattr(renderer, "device", None)
                if device is None:
                    continue
                description_url = getattr(renderer, "description_url", "")
                client = FrontierPowerClient.from_renderer(
                    self.mass.http_session,
                    device.manufacturer,
                    description_url,
                    model=device.model_name,
                    model_description=getattr(device, "model_description", None),
                    pin=self.fsapi_pin,
                )
                if client is None:
                    continue
                try:
                    powered = await client.get_power()
                except FrontierPowerError:
                    self._retry_after[protocol_id] = monotonic() + 60
                    continue
                # A request may have raced a user starting playback or another provider.
                if (
                    self._stopping
                    or renderer.player is None
                    or getattr(renderer, "description_url", "") != description_url
                    or renderer.player.own_protocol is not None
                    or renderer.playback_state != PlaybackState.IDLE
                    or renderer.player.active_group
                    or renderer.player.synced_to
                ):
                    continue
                self._retry_after.pop(protocol_id, None)
                await self.mass.players.register(
                    FrontierControlProtocol(self, renderer, client, powered)
                )
