"""Exercise the actual MA action/manifest APIs in the official build."""

import logging
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from music_assistant.controllers.community_catalog.loader import ProviderLoader
from music_assistant.models.player_provider import PlayerProvider
from music_assistant_models.config_entries import ConfigEntry, ConfigValueOption
from music_assistant_models.enums import ConfigEntryType, PlaybackState

from frontier_block_profile.profile import APPLY_RADIO
from frontier_block_profile.provider import BlockProfileProvider, eligible


def renderer():
    own = SimpleNamespace(provider=SimpleNamespace(domain="frontier_silicon"), powered=True)
    player = SimpleNamespace(
        player_id="block", own_protocol=own, playback_state=PlaybackState.IDLE,
        active_group=None, synced_to=None,
    )
    return SimpleNamespace(
        available=True, player=player, protocol_id="uuid:block",
        name="Block", playback_state=PlaybackState.IDLE,
        device=SimpleNamespace(model_name="BlockC", model_description=None),
    )


class ProfileTests(unittest.IsolatedAsyncioTestCase):
    async def test_loader_recognizes_both_manifests(self):
        mass = Mock(dev_mode=True, dev_providers_paths=("/opt/covela-providers",))
        mass.get_provider_manifests.return_value = []
        store = SimpleNamespace(state=SimpleNamespace(installed={}))
        loader = ProviderLoader(mass, logging.getLogger("test"), store, Mock(), {})
        manifests = await loader.dev_providers()
        self.assertEqual(
            {manifest.domain for manifest in manifests.values()},
            {"frontier_silicon", "frontier_block_profile"},
        )

    def test_idle_only(self):
        r = renderer()
        self.assertTrue(eligible(r))
        r.player.active_group = "group"
        self.assertFalse(eligible(r))
        r.player.active_group = None
        r.player.own_protocol.powered = None
        self.assertFalse(eligible(r))

    async def test_profile_uses_normal_config_api_only(self):
        r = renderer()
        unrelated = renderer()
        unrelated.device.model_name = "Other"
        dlna = Mock(spec=PlayerProvider)
        dlna.protocols = [r, unrelated]
        mass = Mock()
        mass.get_provider.return_value = dlna
        key = "uuid:block||protocol||radio_playback_quality"
        entry = ConfigEntry(
            key=key, type=ConfigEntryType.STRING,
            options=[ConfigValueOption("compressed")],
        )
        mass.config.get_player_config = AsyncMock(return_value=SimpleNamespace(values={key: entry}))
        mass.config.save_player_config = AsyncMock()
        provider = object.__new__(BlockProfileProvider)
        provider.mass = mass
        provider.logger = logging.getLogger("test")
        entries = await provider.get_config_entries()
        self.assertEqual(len(entries), 4)
        result = await provider.handle_config_action(APPLY_RADIO)
        self.assertIn("1 Block renderer", result.message)
        mass.config.save_player_config.assert_awaited_once_with("block", {key: "compressed"})

    async def test_unsupported_setting_not_written(self):
        dlna = Mock(spec=PlayerProvider)
        dlna.protocols = [renderer()]
        mass = Mock()
        mass.get_provider.return_value = dlna
        mass.config.get_player_config = AsyncMock(return_value=SimpleNamespace(values={}))
        mass.config.save_player_config = AsyncMock()
        provider = object.__new__(BlockProfileProvider)
        provider.mass = mass
        provider.logger = logging.getLogger("test")
        await provider.handle_config_action(APPLY_RADIO)
        mass.config.save_player_config.assert_not_awaited()
