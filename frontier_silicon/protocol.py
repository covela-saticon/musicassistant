"""Native FSAPI controls, attached to a device's existing DLNA audio protocol."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import TYPE_CHECKING

from music_assistant_models.enums import PlayerFeature, ProtocolRole
from music_assistant_models.errors import PlayerCommandFailed

from music_assistant.models.player_protocol import PlayerProtocol

from .fsapi import FrontierPowerClient, FrontierPowerError

if TYPE_CHECKING:
    from .provider import FrontierProvider


def frontier_protocol_id(dlna_id: str) -> str:
    """Use a separate, stable identifier for FSAPI, not the DLNA protocol ID."""
    return f"frontier_{dlna_id.lower().removeprefix('uuid:')}"


class FrontierControlProtocol(PlayerProtocol):
    """Provide device power without claiming an audio transport."""

    _attr_role = ProtocolRole.CONTROL
    _attr_needs_poll = True
    _attr_poll_interval = 15

    def __init__(
        self,
        provider: FrontierProvider,
        renderer: PlayerProtocol,
        client: FrontierPowerClient,
        powered: bool,
    ) -> None:
        """A new control protocol for a device confirmed to support FSAPI."""
        super().__init__(provider, frontier_protocol_id(renderer.protocol_id))
        self._renderer_id = renderer.protocol_id
        self._client = client
        self._power_lock = asyncio.Lock()
        self._attr_name = renderer.name
        # The DLNA provider already supplies the physical device UUID and IP.
        # Let MA's own matching logic attach both protocols to one player.
        self._attr_device_info = deepcopy(renderer.device_info)
        self._attr_supported_features = {PlayerFeature.POWER}
        self._attr_powered = powered
        self._attr_available = True

    @property
    def default_output_protocol_domain(self) -> str:
        """Keep audio playback on the existing DLNA protocol."""
        return "dlna"

    def _renderer(self) -> PlayerProtocol | None:
        renderer = self.mass.players.get_protocol(self._renderer_id)
        return renderer if renderer and renderer.provider.domain == "dlna" else None

    @property
    def playback_state(self):
        """Reflect the audio protocol instead of claiming playback ourselves."""
        renderer = self._renderer()
        return renderer.playback_state if renderer else super().playback_state

    @property
    def current_media(self):
        """Expose metadata reported by the existing renderer."""
        renderer = self._renderer()
        return renderer.current_media if renderer else None

    @property
    def elapsed_time(self):
        renderer = self._renderer()
        return renderer.elapsed_time if renderer else None

    @property
    def elapsed_time_last_updated(self):
        renderer = self._renderer()
        return renderer.elapsed_time_last_updated if renderer else None

    @property
    def active_source(self):
        renderer = self._renderer()
        return renderer.active_source if renderer else None

    @property
    def source_list(self):
        renderer = self._renderer()
        return renderer.source_list if renderer else []

    async def poll(self) -> None:
        """A failed request means unknown, not that the physical radio is off."""
        async with self._power_lock:
            try:
                self._attr_powered = await self._client.get_power()
                self._attr_available = True
            except FrontierPowerError:
                self._attr_powered = None
                self._attr_available = False
        self.update_state()

    async def power(self, powered: bool) -> None:
        """Command only this receiver and report its confirmed physical state."""
        async with self._power_lock:
            try:
                self._attr_powered = await self._client.set_power(powered)
                self._attr_available = True
            except FrontierPowerError as err:
                self._attr_powered = None
                self._attr_available = False
                raise PlayerCommandFailed(str(err)) from None
            finally:
                self.update_state()
