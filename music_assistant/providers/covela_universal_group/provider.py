"""Stable-based universal group provider, separate from the standard UGP."""

from __future__ import annotations

from typing import TYPE_CHECKING

import shortuuid
from music_assistant_models.enums import PlayerType

from music_assistant.constants import (
    CONF_DYNAMIC_GROUP_MEMBERS,
    CONF_FLOW_MODE_SAMPLE_RATE,
    CONF_GROUP_MEMBERS,
    FLOW_MODE_SAMPLE_RATE_BIT_PERFECT,
)
from music_assistant.providers.universal_group.constants import UGP_PREFIX
from music_assistant.providers.universal_group.provider import UniversalGroupProvider

from .player import CovelaUniversalPlayer

if TYPE_CHECKING:
    from music_assistant.models.player import Player


class CovelaUniversalProvider(UniversalGroupProvider):
    """Universal groups restricted to FLAC 24-bit at 44.1 or 48 kHz."""

    async def create_group_player(
        self, name: str, members: list[str], dynamic: bool = True
    ) -> Player:
        """Create a separate Covela group using the existing UGP transport."""
        members = [x for x in members if x in [y.player_id for y in self.mass.players]]
        player_id = f"{UGP_PREFIX}covela_{shortuuid.random(8).lower()}"
        self.mass.config.create_default_player_config(
            player_id=player_id,
            provider=self.instance_id,
            player_type=PlayerType.GROUP,
            name=name,
            enabled=True,
            values={
                CONF_GROUP_MEMBERS: members,
                CONF_DYNAMIC_GROUP_MEMBERS: dynamic,
                CONF_FLOW_MODE_SAMPLE_RATE: FLOW_MODE_SAMPLE_RATE_BIT_PERFECT,
            },
        )
        return await self._register_player(player_id)

    async def _register_player(self, player_id: str) -> Player:
        """Register a Covela group without altering existing groups."""
        group = CovelaUniversalPlayer(self, player_id)
        await self.mass.players.register_or_update(group)
        return group
