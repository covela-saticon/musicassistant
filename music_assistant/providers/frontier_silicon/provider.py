"""Discover Frontier radios and project their native group topology."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import suppress
from typing import TYPE_CHECKING, cast

from afsapi.api import AFSAPI
from afsapi.exceptions import FSApiError, FSNotImplementedError
from afsapi.nodes import Endpoint
from async_upnp_client.aiohttp import AiohttpSessionRequester
from async_upnp_client.client_factory import UpnpFactory
from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import ConfigEntryType
from music_assistant_models.errors import PlayerCommandFailed

from music_assistant.models.player_provider import PlayerProvider

from .player import DMR_UUID, FrontierPlayer, GroupRole, normalize_udn

if TYPE_CHECKING:
    from async_upnp_client.utils import CaseInsensitiveDict

RENDERER_TARGET = "urn:schemas-upnp-org:device:MediaRenderer:1"


GROUP_CREATE = Endpoint[str]("netRemote.multiroom.group.create", "c8_array")
GROUP_ADD = Endpoint[str]("netRemote.multiroom.group.addClient", "c8_array")
GROUP_REMOVE = Endpoint[str]("netRemote.multiroom.group.removeClient", "c8_array")
GROUP_DESTROY = Endpoint[int]("netRemote.multiroom.group.destroy", "u8")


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
        self._group_lock = asyncio.Lock()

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

    async def create_group_player(
        self, name: str, members: list[str], dynamic: bool = True
    ) -> FrontierPlayer:
        """Create a named UNDOK group with the first selected radio as leader."""
        del dynamic  # Hardware groups always allow their members to change.
        members = list(dict.fromkeys(members))
        if not name.strip() or len(members) < 2:
            raise PlayerCommandFailed("Enter a group name and select at least two Frontier radios")
        leader_id, *client_ids = members
        leader = self._get_group_radio(leader_id)
        await self.change_group(leader, client_ids, [], name=name.strip())
        return leader

    async def change_group(
        self,
        leader: FrontierPlayer,
        add: list[str],
        remove: list[str],
        *,
        name: str | None = None,
    ) -> None:
        """Apply group commands to the hardware and refresh the observed topology."""
        async with self._group_lock:
            additions = [self._get_group_radio(player_id) for player_id in dict.fromkeys(add)]
            removals = [self._get_group_radio(player_id) for player_id in dict.fromkeys(remove)]
            affected = list(dict.fromkeys([leader, *additions, *removals]))
            if len(set(additions) & set(removals)) or leader in additions or leader in removals:
                raise PlayerCommandFailed("Select distinct Frontier radios for the group")
            created = False
            completed = False
            try:
                for radio in affected:
                    await radio.refresh_group()
                if leader.group_role not in (GroupRole.NONE, GroupRole.SERVER):
                    raise PlayerCommandFailed("This Frontier radio cannot lead a group")
                if name is not None and leader.group_role != GroupRole.NONE:
                    raise PlayerCommandFailed("Choose an ungrouped Frontier radio as group leader")
                if any(
                    radio.group_role != GroupRole.NONE and not self._is_group_client(leader, radio)
                    for radio in additions
                ):
                    raise PlayerCommandFailed("Select ungrouped radios or members of this group")
                if leader.group_role == GroupRole.NONE and additions:
                    await self._set_group_node(leader, GROUP_CREATE, name or leader.radio_name)
                    created = True
                for radio in removals:
                    if self._is_group_client(leader, radio):
                        await self._set_group_node(leader, GROUP_REMOVE, self._group_udn(radio))
                for radio in additions:
                    if not self._is_group_client(leader, radio):
                        await self._set_group_node(leader, GROUP_ADD, self._group_udn(radio))
                completed = True
            except FSApiError as err:
                raise PlayerCommandFailed(f"Frontier group command failed: {err}") from err
            finally:
                if created and not completed:
                    try:
                        await self._set_group_node(leader, GROUP_DESTROY, 1)
                    except FSApiError, PlayerCommandFailed:
                        self.logger.warning("Could not undo incomplete Frontier group creation")
                await self._refresh_affected_groups(affected)

    def update_groups(self) -> None:
        """Update leaders and members together before publishing player state."""
        players = [player for player in self.players if isinstance(player, FrontierPlayer)]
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
                player.player_id for player in members if player.group_role == GroupRole.CLIENT
            )
            memberships[leader.player_id] = [leader.player_id, *clients] if clients else []

        changed = [
            player
            for player in players
            if player.set_group_members(memberships.get(player.player_id, []))
        ]
        if changed:
            for player in players:
                player.update_state()

    def _get_group_radio(self, player_id: str) -> FrontierPlayer:
        """Resolve a player on this provider before changing the hardware."""
        player = self.mass.players.get_player(player_id)
        if (
            not isinstance(player, FrontierPlayer)
            or player.provider is not self
            or not player.available
        ):
            raise PlayerCommandFailed(f"Frontier radio {player_id} is unavailable")
        return player

    @staticmethod
    def _is_group_client(leader: FrontierPlayer, radio: FrontierPlayer) -> bool:
        return bool(
            leader.group_id
            and radio.group_id == leader.group_id
            and radio.group_role == GroupRole.CLIENT
        )

    @staticmethod
    def _group_udn(radio: FrontierPlayer) -> str:
        # Frontier grouping uses the FSAPI discovery UDN, separate from the DLNA UUID.
        return radio.player_id.removeprefix("frontier_").upper()

    @staticmethod
    async def _set_group_node[T: (str, int)](
        leader: FrontierPlayer, node: Endpoint[T], value: T
    ) -> None:
        if not await leader.api.set(node, value):
            raise PlayerCommandFailed(f"Frontier radio rejected {node.path}")

    async def _refresh_affected_groups(self, affected: list[FrontierPlayer]) -> None:
        for radio in affected:
            with suppress(FSApiError):
                await radio.refresh_group()
        self.update_groups()
        for radio in affected:
            radio.update_state()

    async def _discover_radio(self, udn: str, location: str) -> None:
        """Register a radio once its network remote API answers."""
        protocol_id = f"frontier_{udn}"
        existing = self.mass.players.get_player(protocol_id)
        if isinstance(existing, FrontierPlayer) and existing.location == location:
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
