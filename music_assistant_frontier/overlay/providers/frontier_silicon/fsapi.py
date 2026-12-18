"""Small, explicit Frontier NetRemote client; no firmware or debug writes."""

from __future__ import annotations

import asyncio
from ipaddress import IPv4Address, IPv4Network
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from aiohttp import ClientError, ClientTimeout

NETWORKS = tuple(IPv4Network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
MAX_XML = 65536
READ = frozenset({
    "sys.info.friendlyName", "sys.info.version", "sys.info.dmruuid", "sys.info.radioId",
    "sys.power", "sys.audio.volume", "sys.audio.mute", "sys.caps.volumeSteps", "sys.mode",
    "play.status", "play.position", "play.caps", "play.info.name", "play.info.text",
    "play.info.artist", "play.info.album", "play.info.duration", "play.info.graphicUri",
    "multiroom.group.state", "multiroom.group.id", "multiroom.group.name",
    "multiroom.group.streamable", "multiroom.group.attachedClients",
    "multiroom.caps.protocolVersion", "multiroom.device.clientStatus", "multiroom.device.serverStatus",
})
WRITE = frozenset({
    "sys.power", "sys.audio.volume", "sys.audio.mute", "sys.mode", "play.control",
    "multiroom.group.create", "multiroom.group.destroy", "multiroom.group.addClient",
    "multiroom.group.removeClient", "multiroom.group.state",
})
LIST = frozenset({"sys.caps.validModes", "multiroom.device.listAll"})
UNSUPPORTED = {"FS_NODE_DOES_NOT_EXIST", "FS_NODE_BLOCKED", "FS_NODE_NOT_IMPLEMENTED", "FS_NOT_IMPLEMENTED"}


class FSError(Exception):
    """The device rejected or did not complete an FSAPI operation."""


def private_ip(value: str) -> str:
    ip = IPv4Address(value)
    if not any(ip in network for network in NETWORKS):
        raise ValueError("Expected private IPv4 address")
    return str(ip)


def endpoint_host(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.username or parts.password or not parts.hostname:
        raise ValueError("Expected local HTTP device description")
    return private_ip(parts.hostname)


def decode_value(element: ET.Element | None) -> str | int | None:
    if element is None or len(element) != 1:
        return None
    item = element[0]
    if item.tag in ("c8", "c8_array"):
        return item.text or ""
    if item.tag in ("u8", "u16", "u32", "s8", "s16", "s32", "e8", "e16", "e32"):
        try:
            return int(item.text or "")
        except ValueError:
            return None
    return None


def parse(payload: bytes) -> ET.Element:
    if len(payload) > MAX_XML or b"<!" in payload:
        raise FSError("Invalid FSAPI response")
    try:
        root = ET.fromstring(payload)
    except ET.ParseError:
        raise FSError("Malformed FSAPI response") from None
    if root.tag != "fsapiResponse" or not root.findtext("status"):
        raise FSError("Invalid FSAPI response")
    return root


def decode_list(root: ET.Element) -> list[dict[str, str | int | None]]:
    return [
        {"key": item.get("key"), **{
            field.get("name", "").lower(): decode_value(field)
            for field in item.findall("field")
        }}
        for item in root.findall("item")
    ]


class FSAPI:
    """Access only the documented control, metadata and group nodes."""

    def __init__(self, session, ip: str, pin: str) -> None:
        self.ip = private_ip(ip)
        if not isinstance(pin, str) or len(pin) != 4 or not pin.isascii() or not pin.isdigit():
            raise ValueError("Expected four-digit network PIN")
        self._session = session
        self._pin = pin
        self._lock = asyncio.Lock()

    async def get(self, node: str) -> str | int | None:
        if node not in READ:
            raise ValueError("Node is not in the read allowlist")
        root = await self._request("GET", node)
        if root.findtext("status") in UNSUPPORTED:
            return None
        self._check(root, node)
        return decode_value(root.find("value"))

    async def set(self, node: str, value: str | int) -> None:
        if node not in WRITE:
            raise ValueError("Node is not in the write allowlist")
        root = await self._request("SET", node, {"value": str(value)})
        self._check(root, node)

    async def list(self, node: str) -> list[dict[str, str | int | None]]:
        if node not in LIST:
            raise ValueError("Node is not in the list allowlist")
        root = await self._request("LIST_GET_NEXT", node + "/-1", {"maxItems": "100"})
        if root.findtext("status") in UNSUPPORTED:
            return []
        self._check(root, node)
        rows = decode_list(root)
        if len(rows) >= 100 and root.find("listend") is None:
            raise FSError("Incomplete FSAPI device list")
        return rows

    @staticmethod
    def _check(root: ET.Element, node: str) -> None:
        status = root.findtext("status")
        if status != "FS_OK":
            raise FSError(f"{node}: {status}")

    async def _request(self, method: str, node: str, extra: dict | None = None) -> ET.Element:
        params = {"pin": self._pin, **(extra or {})}
        async with self._lock:
            try:
                async with self._session.get(
                    f"http://{self.ip}/fsapi/{method}/netRemote.{node}",
                    params=params, timeout=ClientTimeout(total=3), allow_redirects=False,
                ) as response:
                    if response.status != 200:
                        raise FSError(f"FSAPI HTTP {response.status}")
                    body = bytearray()
                    async for chunk in response.content.iter_chunked(4096):
                        body.extend(chunk)
                        if len(body) > MAX_XML:
                            raise FSError("Oversized FSAPI response")
                    return parse(bytes(body))
            except (ClientError, TimeoutError, OSError):
                raise FSError("FSAPI device did not respond") from None
