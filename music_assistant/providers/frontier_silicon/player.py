"""Native Frontier Silicon player backed by the existing DLNA transport."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING

from music_assistant_models.enums import PlayerFeature
from music_assistant_models.errors import PlayerCommandFailed

from music_assistant.constants import (
    CONF_HTTP_PROFILE,
    CONF_PREFERRED_OUTPUT_PROTOCOL,
    CONF_SAMPLE_RATES,
)
from music_assistant.controllers.streams.output_policy import (
    CONF_AUTO_OUTPUT_CODEC,
    CONF_FORCE_FLAC_24,
    CONF_RADIO_OUTPUT_CODEC,
    OUTPUT_AUTO_AAC,
    OUTPUT_PLAYER_DEFAULT,
)
from music_assistant.models.protocol_backed_player import ProtocolBackedPlayer
from music_assistant.providers.dlna.constants import (
    CONF_COMBINE_ARTIST_TITLE,
    CONF_EXPERIMENTAL_GAPLESS_GROUP,
    CONF_EXPERIMENTAL_GAPLESS_SOURCE,
    CONF_EXPERIMENTAL_LIVE_METADATA,
)
from music_assistant.providers.dlna.player import DLNAPlayer

from .constants import (
    CONF_FORCE_CONTENT_LENGTH,
    CONF_NATIVE_POWER,
    CONF_RADIO_MP3,
    CONF_REPLACE_PAUSE_WITH_STOP,
)

if TYPE_CHECKING:
    from music_assistant_models.config_entries import ConfigValueType

    from music_assistant.models.player import Player

    from .provider import FrontierSiliconProvider


def frontier_player_id(protocol_id: str) -> str:
    """Return a stable native player identifier for a DLNA renderer."""
    return f"frontier_{protocol_id.lower().removeprefix('uuid:')}"


def has_validated_block_profile(model: str | None, firmware: str | None) -> bool:
    """Identify the Block C and VR-120 firmware families tested with this profile."""
    return (model or "").strip().casefold() == "blockc" or (firmware or "").casefold().startswith(
        ("ir-mmi-fs2026-0500-0792", "ir-mmi-fs2026-0500-0668")
    )


class FrontierSiliconPlayer(ProtocolBackedPlayer):
    """Expose native Frontier power while delegating music playback to DLNA."""

    def __init__(self, provider: FrontierSiliconProvider, renderer: DLNAPlayer) -> None:
        """Initialize a player for a confirmed Frontier renderer."""
        self._renderer_id = renderer.player_id
        self._block_profile = bool(
            renderer.device
            and has_validated_block_profile(
                renderer.device.model_name, renderer.device.model_description
            )
        )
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

    @property
    def default_output_protocol_domain(self) -> str:
        """Prefer the DLNA endpoint supplying the validated transport."""
        return "dlna"

    def get_protocol_config_override(
        self, protocol_player: Player, key: str
    ) -> ConfigValueType:
        """Apply shared settings only to our own validated Block renderer."""
        if (
            not self._block_profile
            or protocol_player.player_id != self._renderer_id
            or protocol_player.provider.domain != "dlna"
        ):
            return None
        if key == CONF_AUTO_OUTPUT_CODEC:
            return self.provider.get_config_value(CONF_AUTO_OUTPUT_CODEC, OUTPUT_AUTO_AAC)
        if key == CONF_RADIO_OUTPUT_CODEC:
            return (
                "mp3"
                if self.provider.get_config_value(CONF_RADIO_MP3, True)
                else OUTPUT_PLAYER_DEFAULT
            )
        if key == CONF_FORCE_FLAC_24:
            return self.provider.get_config_value(CONF_FORCE_FLAC_24, True)
        if key == CONF_SAMPLE_RATES and self.provider.get_config_value(CONF_FORCE_FLAC_24, True):
            return ["44100||24", "48000||24"]
        if key == CONF_HTTP_PROFILE:
            return (
                "forced_content_length"
                if self.provider.get_config_value(CONF_FORCE_CONTENT_LENGTH, True)
                else "default"
            )
        if key == CONF_EXPERIMENTAL_LIVE_METADATA:
            return False
        if key in (
            CONF_COMBINE_ARTIST_TITLE,
            CONF_EXPERIMENTAL_GAPLESS_SOURCE,
            CONF_EXPERIMENTAL_GAPLESS_GROUP,
            CONF_REPLACE_PAUSE_WITH_STOP,
        ):
            return self.provider.get_config_value(key, True)
        return None

    def get_group_output_config_override(self, key: str) -> ConfigValueType:
        """Advertise the same audio preferences when the group will use our DLNA endpoint."""
        if not (renderer := self._renderer()) or renderer.protocol_parent_id != self.player_id:
            return None
        preferred = self.mass.config.get_raw_player_config_value(
            self.player_id, CONF_PREFERRED_OUTPUT_PROTOCOL
        )
        if preferred not in (None, "auto", self._renderer_id):
            return None
        # A group can select a currently grouped alternate protocol ahead of the default.
        # Avoid applying a hardware profile to such an ambiguous route.
        if any(link.output_protocol_id != self._renderer_id for link in self.linked_output_protocols):
            return None
        return self.get_protocol_config_override(renderer, key)

    def _backing_protocol_player_ids(self) -> list[str]:
        return [self._renderer_id]

    def _renderer(self) -> DLNAPlayer | None:
        renderer = self.mass.players.get_player(self._renderer_id)
        if isinstance(renderer, DLNAPlayer) and renderer.provider.domain == "dlna":
            return renderer
        return None
