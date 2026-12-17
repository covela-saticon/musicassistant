"""Minimal FSAPI client. Only the power node is supported."""

from __future__ import annotations

import asyncio
import re
from ipaddress import IPv4Address, IPv4Network
from typing import TYPE_CHECKING
from urllib.parse import urlparse
from xml.etree import ElementTree

from aiohttp import ClientError, ClientTimeout

if TYPE_CHECKING:
    from aiohttp import ClientSession

MAX_XML_BYTES = 4096
POWER_PATH = "netRemote.sys.power"
DEFAULT_PIN = "1234"
POWER_POLL_INTERVAL = 15
LOCAL_NETWORKS = tuple(IPv4Network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


class FrontierPowerError(Exception):
    """The device did not return a valid power response."""


def validate_ip(value: str) -> str:
    """Accept an explicit private IPv4 address, not a URL or arbitrary host."""
    address = IPv4Address(value.strip())
    if not any(address in network for network in LOCAL_NETWORKS):
        raise ValueError("Enter the private IPv4 address of the Frontier Silicon device.")
    return str(address)


def validate_pin(value: str) -> str:
    """Validate the device's four-digit FSAPI PIN."""
    if not isinstance(value, str) or len(value) != 4 or not value.isascii() or not value.isdigit():
        raise ValueError("Enter the four-digit FSAPI PIN.")
    return value


def parse_response(payload: bytes, *, read_state: bool) -> bool | None:
    """Validate status and decode the documented 0/1 power state."""
    if len(payload) > MAX_XML_BYTES or b"<!" in payload:
        raise FrontierPowerError("Invalid FSAPI response.")
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError:
        raise FrontierPowerError("Invalid FSAPI response.") from None
    if root.tag != "fsapiResponse" or root.findtext("status") != "FS_OK":
        raise FrontierPowerError("The device rejected the FSAPI power request.")
    if not read_state:
        return None
    state = root.findtext("value/u8")
    if state not in ("0", "1"):
        raise FrontierPowerError("The device returned an unknown power state.")
    return state == "1"


class FrontierPowerClient:
    """Read or set only native power through the documented local FSAPI endpoint."""

    def __init__(self, session: ClientSession, ip: str, pin: str) -> None:
        """Store verified connection parameters."""
        self._session = session
        self.ip = validate_ip(ip)
        self._pin = validate_pin(pin)

    @classmethod
    def from_renderer(
        cls,
        session: ClientSession,
        manufacturer: str | None,
        description_url: str,
        *,
        model: str | None = None,
        model_description: str | None = None,
        pin: str = DEFAULT_PIN,
    ) -> FrontierPowerClient | None:
        """Create a client only for an identified Frontier renderer on a private IPv4."""
        vendor = (manufacturer or "").casefold()
        is_frontier = any(
            name in vendor for name in ("frontier silicon", "frontier smart technologies")
        )
        is_block_c = (model or "").strip().casefold() == "blockc"
        is_frontier_firmware = bool(
            re.match(r"ir-mmi-fs[0-9]{4}-", (model_description or "").strip(), re.IGNORECASE)
        )
        if not (is_frontier or is_block_c or is_frontier_firmware):
            return None
        try:
            parsed = urlparse(description_url)
            if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
                return None
            return cls(session, parsed.hostname, pin) if parsed.hostname else None
        except ValueError:
            return None

    async def _request(self, powered: bool | None = None) -> bool | None:
        method = "GET" if powered is None else "SET"
        params = {"pin": self._pin}
        if powered is not None:
            params["value"] = "1" if powered else "0"
        try:
            async with self._session.get(
                f"http://{self.ip}/fsapi/{method}/{POWER_PATH}",
                params=params,
                timeout=ClientTimeout(total=5),
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise FrontierPowerError("The device returned an HTTP error.")
                payload = bytearray()
                async for chunk in response.content.iter_chunked(1024):
                    payload.extend(chunk)
                    if len(payload) > MAX_XML_BYTES:
                        raise FrontierPowerError("Invalid FSAPI response.")
                return parse_response(bytes(payload), read_state=powered is None)
        except (ClientError, TimeoutError, OSError):
            # In particular, do not log the request URL containing the device PIN.
            raise FrontierPowerError("The Frontier Silicon device did not respond.") from None

    async def get_power(self) -> bool:
        """Query the actual device state."""
        result = await self._request()
        assert result is not None
        return result

    async def set_power(self, powered: bool) -> bool:
        """Send a single command and verify the resulting physical state."""
        await self._request(powered)
        for _ in range(5):
            await asyncio.sleep(0.5)
            try:
                state = await self.get_power()
            except FrontierPowerError:
                continue
            if state == powered:
                return state
        raise FrontierPowerError("The device did not confirm the requested power state.")
