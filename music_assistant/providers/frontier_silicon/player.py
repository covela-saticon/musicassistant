"""Native Frontier Silicon player backed by the existing DLNA transport."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING

from music_assistant_models.enums import PlayerFeature
from music_assistant_models.errors import PlayerCommandFailed

from music_assistant.models.protocol_backed_player import ProtocolBackedPlayer
from music_assistant.providers.dlna.player import DLNAPlayer

from .constants import CONF_NATIVE_POWER

if TYPE_CHECKING:
    from .provider import FrontierSiliconProvider


def frontier_player_id(protocol_id: str) -> str:
    """Return a stable native player identifier for a DLNA renderer."""
    return f"frontier_{protocol_id.lower().removeprefix('uuid:')}"


class FrontierSiliconPlayer(ProtocolBackedPlayer):
    """Expose native Frontier power while delegating music playback to DLNA."""

    def __init__(self, provider: FrontierSiliconProvider, renderer: DLNAPlayer) -> None:
        """Initialize a player for a confirmed Frontier renderer."""
        self._renderer_id = renderer.player_id
        super().__init__(provider, frontier_player_id(renderer.player_id))
        self._attr_name = renderer.name or renderer.player_id
        self._attr_device_info = deepcopy(renderer.device_info)

    @property
    def available(self) -> bool:
        """Keep a confirmed standby device controllable."""
        renderer = self._renderer()
        return bool((renderer and renderer.frontier_power_reachable) or super().available)

    @property
    def supported_features(self) -> set[PlayerFeature]:
        """Expose centrally enabled native power on the physical player."""
        features = super().supported_features
        if (
            self.provider.get_config_value(CONF_NATIVE_POWER, True)
            and (renderer := self._renderer())
            and renderer.frontier_power_state is not None
        ):
            return features | {PlayerFeature.POWER}
        return features

    @property
    def powered(self) -> bool | None:
        """Return the last confirmed physical power state."""
        if not self.provider.get_config_value(CONF_NATIVE_POWER, True):
            return None
        if renderer := self._renderer():
            return renderer.frontier_power_state
        return None

    async def power(self, powered: bool) -> None:
        """Switch only this player's confirmed FSAPI endpoint."""
        renderer = self._renderer()
        if (
            not self.provider.get_config_value(CONF_NATIVE_POWER, True)
            or renderer is None
            or renderer.frontier_power_state is None
        ):
            raise PlayerCommandFailed("Native Frontier Silicon power is not available.")
        await renderer.set_frontier_power(powered)

    def _backing_protocol_player_ids(self) -> list[str]:
        return [self._renderer_id]

    def _renderer(self) -> DLNAPlayer | None:
        renderer = self.mass.players.get_player(self._renderer_id)
        if isinstance(renderer, DLNAPlayer) and renderer.provider.domain == "dlna":
            return renderer
        return None
