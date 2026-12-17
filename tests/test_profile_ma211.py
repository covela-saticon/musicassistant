"""Test the effective profile on the real MA 2.11 classes."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, AsyncMock, patch
from music_assistant_models.enums import ContentType, ConfigEntryType
from music_assistant_models.config_entries import ConfigEntry
from music_assistant.models.player_protocol import PlayerProtocol
from music_assistant.providers.dlna.player import DLNAPlayer
from music_assistant.providers.frontier_silicon.provider import FrontierProvider
from music_assistant.providers.frontier_silicon.playback import frontier_provider
from music_assistant.providers.covela_universal_group.player import CovelaUniversalGroupPlayer
from music_assistant.providers.universal_group.player import UniversalGroupPlayer


def renderer():
    provider = Mock(domain="frontier_silicon")
    mass = Mock()
    mass.get_provider.return_value = provider
    return SimpleNamespace(
        provider=SimpleNamespace(domain="dlna"),
        player=SimpleNamespace(own_protocol=None),
        mass=mass,
        device=SimpleNamespace(model_name="VR-120", manufacturer="Block", has_stop=True),
        listed_formats=["audio/flac", "audio/mpeg"],
    )


class ProfileTests(unittest.IsolatedAsyncioTestCase):
    def test_profile_independent_of_native_power(self):
        r = renderer()
        self.assertIs(frontier_provider(r), r.mass.get_provider.return_value)
        self.assertEqual(PlayerProtocol.output_codec.fget(r), ContentType.FLAC)
        self.assertEqual(PlayerProtocol._live_source_codec(r), ContentType.FLAC)
        self.assertEqual(PlayerProtocol._radio_codec(r, False), ContentType.MP3)
        self.assertTrue(DLNAPlayer.stops_on_pause.fget(r))
        self.assertTrue(DLNAPlayer.declares_supported_sample_rates.fget(r))
        formats = DLNAPlayer.playable_formats.fget(r)
        self.assertEqual(next(f for f in formats if f.codec == ContentType.FLAC).bit_depths, (24,))

    def test_disabled_provider_or_unrelated_device_unchanged(self):
        r = renderer()
        r.mass.get_provider.return_value = None
        self.assertIsNone(frontier_provider(r))
        r = renderer()
        r.device = SimpleNamespace(model_name="Other", manufacturer="Sonos")
        self.assertIsNone(frontier_provider(r))

    async def test_no_profile_actions_and_stable_names(self):
        provider = object.__new__(FrontierProvider)
        entries = await provider.get_config_entries()
        keys = {entry.key: entry for entry in entries}
        self.assertNotIn("apply_block_profile", keys)
        self.assertNotIn("force_flac24", keys)
        self.assertNotIn("automatic_output_codec", keys)
        self.assertEqual(keys["gapless_source"].label, "Spotify Connect: Titelwechsel ohne Unterbrechung")
        self.assertEqual(keys["gapless_group"].label, "Universal-Gruppe: Titelwechsel ohne Unterbrechung")

    async def test_group_settings_labelled(self):
        entry = ConfigEntry(key="group_members", type=ConfigEntryType.STRING)
        group = object.__new__(CovelaUniversalGroupPlayer)
        with patch.object(UniversalGroupPlayer, "get_config_entries", AsyncMock(return_value=[entry])):
            result = await group.get_config_entries()
        self.assertEqual(result[0].label, "Gruppenmitglieder")
        self.assertTrue(group.stops_on_pause)
