"""Discover native Frontier devices, retain identity, and coordinate group changes."""

from __future__ import annotations

import asyncio
import re
from collections import defaultdict

from async_upnp_client.aiohttp import AiohttpSessionRequester
from async_upnp_client.client_factory import UpnpFactory
from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import ConfigEntryType
from music_assistant_models.errors import PlayerCommandFailed
from music_assistant.models.player_provider import PlayerProvider

from .fsapi import FSAPI, FSError, endpoint_host, private_ip
from .groups import CLIENT, SERVER, GroupState, change_members
from .player import FrontierPlayer
from .wav_relay import WavRelayManager


def normalize(value: str) -> str:
    return value.lower().removeprefix("uuid:").strip()


class FrontierProvider(PlayerProvider):
    """A native player provider, not a Universal Group or a second HTTP stream server."""

    async def get_config_entries(self):
        return (
            ConfigEntry(key="pin", type=ConfigEntryType.SECURE_STRING, default_value="1234", required=True,
                        label="Netzwerk-PIN"),
            ConfigEntry(key="hosts", type=ConfigEntryType.STRING, default_value="", required=False,
                        label="Zusätzliche Geräte-IP-Adressen"),
        )

    async def handle_async_init(self):
        self.upnp_factory = UpnpFactory(
            AiohttpSessionRequester(self.mass.http_session, with_sleep=True), non_strict=True
        )
        self.renderers: dict[str, str] = {}
        self.native_locations: dict[str, str] = {}
        self.discovery_lock = asyncio.Lock()
        self.group_lock = asyncio.Lock()
        self.wav_relays = WavRelayManager(self.mass.streams, self.mass.http_session, self.logger)
        self.manual_hosts = []
        for host in str(self.config.get_value("hosts", "") or "").split(","):
            if host.strip():
                self.manual_hosts.append(private_ip(host.strip()))

    async def unload(self, is_removed=False):
        await self.wav_relays.close()
        await super().unload(is_removed)

    async def on_upnp_service_discovered(self, search_target, discovery_info):
        location = discovery_info.get("location")
        usn = discovery_info.get("usn", "")
        target = str(discovery_info.get("st", discovery_info.get("nt", search_target))).lower()
        if not location or not usn:
            return
        try:
            ip = endpoint_host(location)
        except ValueError:
            return
        udn = normalize(usn.split("::")[0])
        if "mediarenderer" in target:
            self.renderers[udn] = location
            # A device stays on its native provider even when the DLNA protocol
            # is independently discovered. Only its DMR endpoint is cached here.
            for player in self.players:
                if isinstance(player, FrontierPlayer) and player.renderer_id == udn:
                    player.renderer_location_changed(location)
            return
        if "frontier-silicon" not in target or "fsapi" not in target:
            return
        self.native_locations[ip] = udn
        async with self.discovery_lock:
            await self._discover(ip, udn)

    async def discover_players(self):
        async with self.discovery_lock:
            for ip in dict.fromkeys([*self.native_locations, *self.manual_hosts]):
                await self._discover(ip, self.native_locations.get(ip))

    async def _discover(self, ip: str, udn: str | None):
        try:
            api = FSAPI(self.mass.http_session, ip, self.config.get_value("pin", "1234"))
            name = await api.get("sys.info.friendlyName")
            version = await api.get("sys.info.version")
            if not isinstance(name, str) or not name.strip() or not isinstance(version, str):
                return
            if not re.search(r"FS\d{4}", version, re.IGNORECASE):
                return
            renderer = await api.get("sys.info.dmruuid")
            radio_id = await api.get("sys.info.radioId")
            # DMR UUID is stable across discovery methods and used only as
            # the MA identity; group SET requests use the native device list.
            identity = renderer if isinstance(renderer, str) and renderer else radio_id or udn
            if not isinstance(identity, str) or not re.fullmatch(r"(?:uuid:)?[A-Za-z0-9-]{8,64}", identity):
                return
            renderer_id = normalize(renderer) if isinstance(renderer, str) and renderer else None
            player_id = "frontier_" + normalize(identity)
            existing = self.mass.players.get_player(player_id)
            if isinstance(existing, FrontierPlayer):
                if existing.api.ip != ip:
                    await existing.reconnect(api, renderer_id)
                return
            player = FrontierPlayer(self, player_id, name, version, api, renderer_id)
            await self.mass.players.register_or_update(player)
            if self.mass.players.get_player(player_id) is not player:
                return
            await player.poll()
            self.publish_groups()
        except (FSError, ValueError):
            self.logger.debug("Frontier device %s is not ready", ip)

    def publish_groups(self):
        players = [p for p in self.players if isinstance(p, FrontierPlayer)]
        groups = defaultdict(list)
        for p in players:
            if p.available and p.group.known and p.group.group_id:
                groups[p.group.group_id].append(p)
        members = {}
        for radios in groups.values():
            leaders = [p for p in radios if p.group.role == SERVER]
            if len(leaders) != 1:
                continue
            leader = leaders[0]
            children = sorted(p.player_id for p in radios if p.group.role == CLIENT)
            if children:
                members[leader.player_id] = [leader.player_id, *children]
        changed = []
        for p in players:
            if p.set_group_members(members.get(p.player_id, [])):
                changed.append(p)
        if changed:
            for p in players:
                p.update_state()

    def _radio(self, player_id):
        p = self.mass.players.get_player(player_id)
        if not isinstance(p, FrontierPlayer) or p.provider is not self or not p.available:
            raise PlayerCommandFailed("Frontier-Gerät ist nicht erreichbar")
        return p

    async def change_group(self, leader, add, remove):
        async with self.group_lock:
            additions = [self._radio(pid) for pid in dict.fromkeys(add)]
            removals = [self._radio(pid) for pid in dict.fromkeys(remove)]
            if any(leader.protocol_version is not None and p.protocol_version is not None
                   and str(leader.protocol_version) != str(p.protocol_version) for p in additions):
                raise PlayerCommandFailed("Incompatible Frontier AudioSync versions")
            affected = list(dict.fromkeys([leader, *additions, *removals]))
            try:
                await change_members(leader, additions, removals)
            except FSError as err:
                raise PlayerCommandFailed(str(err)) from None
            finally:
                # Read physical topology again even after a partial failure.
                for p in affected:
                    try:
                        await p.refresh_group()
                    except FSError:
                        p.group = GroupState(None, None)
                    p.update_state()
                self.publish_groups()
