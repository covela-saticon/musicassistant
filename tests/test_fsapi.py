"""Regression tests of the external native-power module without network or MA."""

import unittest
from unittest.mock import AsyncMock, Mock, patch

from music_assistant.providers.frontier_silicon.fsapi import (
    FrontierPowerClient, FrontierPowerError, parse_response, validate_ip, validate_pin,
)


def response(state=None):
    value = "" if state is None else f"<value><u8>{state}</u8></value>"
    return f"<fsapiResponse><status>FS_OK</status>{value}</fsapiResponse>".encode()


class FsapiTests(unittest.TestCase):
    def test_device_fields(self):
        session = Mock()
        url = "http://192.168.7.31:8080/dd.xml"
        for vendor, model, firmware in (
            ("Frontier Silicon Ltd", "", "ir-mmi-FS2026-0500-0792"),
            ("", "BLOCKC", ""),
            ("", "", "ir-mmi-FS2026-0500-0668"),
            ("Frontier Smart Technologies", "", ""),
        ):
            self.assertIsNotNone(FrontierPowerClient.from_renderer(
                session, vendor, url, model=model, model_description=firmware
            ))
        self.assertIsNone(FrontierPowerClient.from_renderer(session, "Unrelated", url))

    def test_rejects_non_lan_and_non_http(self):
        for url in (
            "http://8.8.8.8/dd.xml", "http://127.0.0.1/dd.xml",
            "http://169.254.169.254/dd.xml", "http://device.local/dd.xml",
            "ftp://192.168.7.31/dd.xml", "http://user@192.168.7.31/dd.xml",
            "http://[::1]/dd.xml",
        ):
            with self.subTest(url=url):
                self.assertIsNone(FrontierPowerClient.from_renderer(Mock(), "Frontier Silicon", url))

    def test_private_ip(self):
        for ip in ("10.1.2.3", "172.16.0.2", "192.168.7.31"):
            self.assertEqual(validate_ip(ip), ip)
        for ip in ("127.0.0.1", "169.254.169.254", "8.8.8.8"):
            with self.assertRaises(ValueError):
                validate_ip(ip)

    def test_pin(self):
        self.assertEqual(validate_pin("0001"), "0001")
        for value in ("123", "12345", "abcd", "１２３４", 1234, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_pin(value)
        client = FrontierPowerClient.from_renderer(
            Mock(), "Frontier Silicon", "http://192.168.7.31/dd.xml", pin="6789"
        )
        self.assertIsNotNone(client)
        self.assertEqual(client.ip, "192.168.7.31")

    def test_state(self):
        for state in (0, 1):
            self.assertIs(parse_response(response(state), read_state=True), bool(state))
        self.assertIsNone(parse_response(response(), read_state=False))
        for payload in (
            b"<broken", b"<fsapiResponse><status>FS_FAIL</status></fsapiResponse>",
            response(2), response(), b"<!DOCTYPE fsapiResponse>" + response(1),
            b"x" * 4097,
        ):
            with self.subTest(payload=payload[:50]), self.assertRaises(FrontierPowerError):
                parse_response(payload, read_state=True)


class PowerTests(unittest.IsolatedAsyncioTestCase):
    async def test_wake_requires_confirmation_and_only_one_set(self):
        client = FrontierPowerClient(Mock(), "192.168.7.31", "1234")
        client._request = AsyncMock(side_effect=[None, False, FrontierPowerError(), True])
        with patch("music_assistant.providers.frontier_silicon.fsapi.asyncio.sleep", new=AsyncMock()):
            self.assertTrue(await client.set_power(True))
        self.assertEqual(client._request.await_args_list[0].args, (True,))
        self.assertTrue(all(not call.args for call in client._request.await_args_list[1:]))

    async def test_standby_unconfirmed_is_not_off(self):
        client = FrontierPowerClient(Mock(), "192.168.7.31", "1234")
        client._request = AsyncMock(side_effect=[None] + [FrontierPowerError()] * 5)
        with patch("music_assistant.providers.frontier_silicon.fsapi.asyncio.sleep", new=AsyncMock()):
            with self.assertRaises(FrontierPowerError):
                await client.set_power(False)
        self.assertEqual(client._request.await_count, 6)

    async def test_standby_confirmed(self):
        client = FrontierPowerClient(Mock(), "192.168.7.31", "1234")
        client._request = AsyncMock(side_effect=[None, False])
        with patch("music_assistant.providers.frontier_silicon.fsapi.asyncio.sleep", new=AsyncMock()):
            self.assertIs(await client.set_power(False), False)

    async def test_request_constraints(self):
        async def chunks():
            yield response(1)

        session = Mock()
        result = Mock(status=200)
        result.content.iter_chunked.return_value = chunks()
        session.get.return_value.__aenter__ = AsyncMock(return_value=result)
        session.get.return_value.__aexit__ = AsyncMock(return_value=False)
        client = FrontierPowerClient(session, "192.168.7.31", "6789")
        self.assertTrue(await client.get_power())
        _, kwargs = session.get.call_args
        self.assertEqual(kwargs["params"], {"pin": "6789"})
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["timeout"].total, 5)


if __name__ == "__main__":
    unittest.main()
