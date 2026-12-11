"""Discover Frontier radios and project their native group topology."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import suppress
from typing import TYPE_CHECKING, cast

from afsapi.api import AFSAPI
from afsapi.exceptions import FSApiError, FSNotImplementedError
from async_upnp_client.aiohttp import AiohttpSessionRequester
from async_upnp_client.client_factory import UpnpFactory
from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import ConfigEntryType

from music_assistant.models.player_provider import PlayerProvider

from .player import DMR_UUID, FrontierPlayer, GroupRole, normalize_udn

if TYPE_CHECKING:
    from async_upnp_client.utils import CaseInsensitiveDict

RENDERER_TARGET = "urn:schemas-upnp-org:device:MediaRenderer:1"


class FrontierProvider(PlayerProvider):
    """Frontier Silicon player provider."""

    async def get_config_entries(self) -> tuple[ConfigEntry, ...]:
        """Configure the network remote PIN."""
        return (
            ConfigEntry(
                key="pin",
                type=ConfigEntryType.SECURE_STRING,
                default_value="1234",
                required=True,
            ),
        )

    async def handle_async_init(self) -> None:
        """Initialize discovery state."""
        self.upnp_factory = UpnpFactory(
            AiohttpSessionRequester(self.mass.http_session, with_sleep=True), non_strict=True
        )
        self.renderer_urls: dict[str, str] = {}
        self._locations: dict[str, str] = {}
        self._discovery_lock = asyncio.Lock()

    async def on_upnp_service_discovered(
        self, search_target: str, discovery_info: CaseInsensitiveDict
    ) -> None:
        """Handle Frontier device descriptions and related DLNA renderers."""
        if not (location := discovery_info.get("location")) or not (
            usn := discovery_info.get("usn")
        ):
            return
        udn = normalize_udn(usn.split("::", 1)[0])
        if search_target == RENDERER_TARGET:
            self.renderer_urls[udn] = location
            return
        self._locations[udn] = location
        async with self._discovery_lock:
            await self._discover_radio(udn, location)

    async def discover_players(self) -> None:
        """Retry known descriptions when the player controller requests discovery."""
        async with self._discovery_lock:
            for udn, location in list(self._locations.items()):
                await self._discover_radio(udn, location)

    def update_groups(self) -> None:
        """Update leaders and members together before publishing player state."""
        players = [player for player in self.protocols if isinstance(player, FrontierPlayer)]
        groups: dict[str, list[FrontierPlayer]] = defaultdict(list)
        for player in players:
            if player.available and player.group_id:
                groups[player.group_id].append(player)

        memberships: dict[str, list[str]] = {}
        for members in groups.values():
            leaders = [player for player in members if player.group_role == GroupRole.SERVER]
            if len(leaders) != 1:
                continue
            leader = leaders[0]
            clients = sorted(
                player.protocol_id for player in members if player.group_role == GroupRole.CLIENT
            )
            memberships[leader.protocol_id] = [leader.protocol_id, *clients] if clients else []

        changed = [
            player
            for player in players
            if player.set_group_members(memberships.get(player.protocol_id, []))
        ]
        if changed:
            for player in players:
                player.update_state()

    async def _discover_radio(self, udn: str, location: str) -> None:
        """Register a radio once its network remote API answers."""
        protocol_id = f"frontier_{udn}"
        existing = self.get_protocol(protocol_id)
        if isinstance(existing, FrontierPlayer) and existing.location == location:
            return
        if not self.mass.players.wants_protocol(protocol_id):
            return
        try:
            endpoint = await AFSAPI.get_webfsapi_endpoint(location, timeout=5)
        except FSApiError, ValueError:
            self.logger.debug("Could not read Frontier description at %s", location, exc_info=True)
            return
        pin = cast("str", self.config.get_value("pin", "1234"))
        api = AFSAPI(endpoint, pin, timeout=5)
        try:
            async with api:
                name = await api.get_friendly_name()
                renderer_id = None
                with suppress(FSNotImplementedError):
                    renderer_id = await api.get(DMR_UUID)
        except FSApiError as err:
            self.logger.debug("Frontier device %s is unavailable: %s", udn, type(err).__name__)
            return
        renderer_id = renderer_id or udn
        if isinstance(existing, FrontierPlayer):
            await existing.reconnect(api, location, renderer_id)
            return
        player = FrontierPlayer(self, protocol_id, api, location, name or udn, renderer_id)
        await self.mass.players.register(player)
