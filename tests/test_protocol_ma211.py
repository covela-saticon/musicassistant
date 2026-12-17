"""Run in the actual MA 2.11 image, not with stubbed MA classes."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from music_assistant_models.enums import PlayerFeature, ProtocolRole
from music_assistant_models.errors import PlayerCommandFailed
from music_assistant.models.player_protocol import PlayerProtocol

from music_assistant.providers.frontier_silicon.fsapi import FrontierPowerError
from music_assistant.providers.frontier_silicon.protocol import FrontierControlProtocol, frontier_protocol_id
from music_assistant.providers.frontier_silicon.provider import FrontierProvider, valid_pin


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.renderer = Mock(spec=PlayerProtocol)
        self.renderer.protocol_id = "uuid:test"
        self.renderer.name = "Block"
        self.renderer.provider = SimpleNamespace(domain="dlna")
        self.renderer.description_url = "http://192.168.7.31/dd.xml"
        self.renderer.device = None
        self.renderer.device_info = Mock()
        provider = Mock(spec=FrontierProvider)
        provider.mass = Mock()
        provider.logger = Mock()
        provider.instance_id = "frontier_silicon"
        provider.mass.players.get_protocol.return_value = self.renderer
        self.client = Mock()
        self.client.get_power = AsyncMock(return_value=True)
        self.client.set_power = AsyncMock(return_value=False)
        self.protocol = FrontierControlProtocol(provider, self.renderer, self.client, True)

    async def test_role_and_standby(self):
        self.assertIs(self.protocol.role, ProtocolRole.CONTROL)
        self.assertEqual(self.protocol.default_output_protocol_domain, "dlna")
        self.assertIn(PlayerFeature.POWER, self.protocol.supported_features)
        await self.protocol.power(False)
        self.assertIs(self.protocol.powered, False)

    async def test_unknown_not_off(self):
        self.client.get_power.side_effect = FrontierPowerError("unreachable")
        await self.protocol.poll()
        self.assertIsNone(self.protocol.powered)
        self.assertFalse(self.protocol.available)

    async def test_changed_address_without_confirmation(self):
        self.renderer.description_url = "http://192.168.7.32/dd.xml"
        with self.assertRaises(PlayerCommandFailed):
            await self.protocol.power(False)
        self.client.set_power.assert_not_awaited()
        self.assertIsNone(self.protocol.powered)

    async def test_missing_renderer_does_not_send_command(self):
        self.protocol.mass.players.get_protocol.return_value = None
        with self.assertRaises(PlayerCommandFailed):
            await self.protocol.power(True)
        self.client.set_power.assert_not_awaited()

    def test_pin_validation_and_id(self):
        self.assertTrue(valid_pin("1234"))
        self.assertFalse(valid_pin("abcd"))
        self.assertEqual(frontier_protocol_id("UUID:Test"), "frontier_test")


if __name__ == "__main__":
    unittest.main()
