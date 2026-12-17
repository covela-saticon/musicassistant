"""Read-only native Frontier group inspection based on the UNDOK FSAPI nodes."""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import TYPE_CHECKING
from xml.etree import ElementTree

from aiohttp import ClientError, ClientTimeout

if TYPE_CHECKING:
    from aiohttp import ClientSession

MAX_XML_BYTES = 16384
PREFIX = "netRemote."
GROUP_STATE = "multiroom.group.state"
GROUP_ID = "multiroom.group.id"
GROUP_NAME = "multiroom.group.name"
ATTACHED_CLIENTS = "multiroom.group.attachedClients"
METADATA_NODES = (
    "play.info.name", "play.info.text", "play.info.artist", "play.info.album",
    "play.info.duration", "play.position", "play.info.graphicUri",
)
NODES = frozenset((GROUP_STATE, GROUP_ID, GROUP_NAME, ATTACHED_CLIENTS, *METADATA_NODES))
Value = str | int | None


def parse_value(payload: bytes) -> Value:
    """Parse one successful FSAPI read, preserving absent and zero values."""
    if len(payload) > MAX_XML_BYTES or b"<!" in payload:
        return None
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError:
        return None
    if root.tag != "fsapiResponse" or root.findtext("status") != "FS_OK":
        return None
    value = root.find("value")
    if value is None or len(value) != 1:
        return None
    field = value[0]
    if field.tag == "c8":
        return field.text or ""
    if field.tag not in ("u8", "e8", "u16", "u32"):
        return None
    try:
        result = int(field.text or "")
    except ValueError:
        return None
    limits = {"u8": 255, "e8": 255, "u16": 65535, "u32": 4294967295}
    return result if 0 <= result <= limits[field.tag] else None


@dataclass(frozen=True)
class Snapshot:
    """A stable native group role and its independently read metadata."""

    player_name: str
    group_id: str | None
    group_name: str | None
    role: int | None
    attached_clients: int | None
    metadata: dict[str, Value]


class ReadOnlyFSAPI:
    """Read only allowlisted nodes, never create or modify a native group."""

    def __init__(self, session: ClientSession, ip: str, pin: str = "1234") -> None:
        address = IPv4Address(ip)
        if (
            not address.is_private or address.is_loopback or address.is_unspecified
            or address.is_multicast or address.is_link_local
        ):
            raise ValueError("Expected a private IPv4 device address.")
        if len(pin) != 4 or not pin.isascii() or not pin.isdigit():
            raise ValueError("Expected a four-digit device PIN.")
        self._session = session
        self._ip = str(address)
        self._pin = pin

    async def get(self, node: str) -> Value:
        """Fetch a single allowlisted node without logging URLs or PINs."""
        if node not in NODES:
            raise ValueError("Unsupported read-only node.")
        try:
            async with self._session.get(
                f"http://{self._ip}/fsapi/GET/{PREFIX}{node}",
                params={"pin": self._pin},
                timeout=ClientTimeout(total=2),
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    return None
                payload = bytearray()
                async for chunk in response.content.iter_chunked(1024):
                    payload.extend(chunk)
                    if len(payload) > MAX_XML_BYTES:
                        return None
                return parse_value(bytes(payload))
        except (ClientError, TimeoutError, OSError):
            return None

    async def snapshot(self, name: str) -> Snapshot:
        """Read group and metadata, discarding a sample if its group role changed."""
        role = await self.get(GROUP_STATE)
        unknown = Snapshot(name, None, None, None, None, {})
        if type(role) is not int or role not in (0, 1, 2):
            return unknown
        if role == 0:
            return Snapshot(name, None, None, 0, None, {})
        group_id = await self.get(GROUP_ID)
        if not isinstance(group_id, str) or not group_id.strip():
            return unknown
        group_name = await self.get(GROUP_NAME)
        clients = await self.get(ATTACHED_CLIENTS) if role == 2 else None
        metadata = {node: await self.get(node) for node in METADATA_NODES}
        # Do not combine metadata across a track transition during the sample.
        if await self.get("play.info.name") != metadata["play.info.name"]:
            metadata = {}
        if await self.get(GROUP_STATE) != role or await self.get(GROUP_ID) != group_id:
            return unknown
        return Snapshot(
            name, group_id, group_name if isinstance(group_name, str) else None,
            role, clients if type(clients) is int else None, metadata,
        )


def group_summary(snapshots: list[Snapshot]) -> list[dict]:
    """Accept only groups with exactly one confirmed native server."""
    groups: list[dict] = []
    for group_id in sorted({s.group_id for s in snapshots if s.group_id}):
        members = [s for s in snapshots if s.group_id == group_id]
        servers = [s for s in members if s.role == 2]
        clients = [s for s in members if s.role == 1]
        leader = servers[0] if len(servers) == 1 else None
        results = []
        for member in members:
            # Do not expose a graphic URI, which can include private tokens.
            metadata = {
                node: member.metadata.get(node) for node in METADATA_NODES
                if node != "play.info.graphicUri"
            }
            cover = member.metadata.get("play.info.graphicUri")
            metadata["cover_present"] = bool(cover) if cover is not None else None
            if leader and member is not leader:
                matching = {}
                for node in METADATA_NODES:
                    a, b = leader.metadata.get(node), member.metadata.get(node)
                    matching[node] = a == b if a is not None and b is not None else None
            else:
                matching = None
            results.append({
                "player": member.player_name, "role": "server" if member.role == 2 else "client",
                "metadata": metadata, "same_as_server": matching,
            })
        groups.append({
            "group_name": leader.group_name if leader else members[0].group_name,
            "server": leader.player_name if leader else None,
            "reported_attached_clients": leader.attached_clients if leader else None,
            "detected_clients": len(clients),
            "members": results,
        })
    return groups
