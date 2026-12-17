"""Test the effective profile on the real MA 2.11 classes."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, AsyncMock, patch
from music_assistant_models.enums import ContentType, ConfigEntryType
from music_assistant_models.config_entries import ConfigEntry
from music_assistant.models.player_protocol import PlayerProtocol
from music_assistant.providers.dlna.player import DLNAPlayer
from music_assistant.providers.frontier_silicon.provider import FrontierProvider
from music_assistant.providers.frontier_silicon.playback import frontier_provider, profile_value
from music_assistant.providers.frontier_silicon.profile import PROFILE_DEFAULTS, SOURCE_AUTOMATIC, apply_profile_defaults
from music_assistant.providers.frontier_silicon.output_policy import select_renderer_codec, group_member_codec
from music_assistant.constants import (
    CONF_PLAYBACK_QUALITY, CONF_RADIO_PLAYBACK_QUALITY, CONF_LIVE_SOURCE_PLAYBACK_QUALITY,
    CONF_SAMPLE_RATES, CONF_ENTRY_SAMPLE_RATES, PlaybackQuality,
)
from music_assistant.controllers.config.players import (
    create_playback_quality_config_entry, _create_radio_quality_config_entry,
    _create_live_source_quality_config_entry,
)
from music_assistant_models.enums import MediaType
from music_assistant.models.player import PlayerMedia
from music_assistant.providers.dlna.constants import PLAYER_CONFIG_ENTRIES
from music_assistant.providers.covela_universal_group.player import CovelaUniversalGroupPlayer
from music_assistant.providers.universal_group.player import UniversalGroupPlayer


def renderer():
    provider = Mock(domain="frontier_silicon")
    mass = Mock()
    mass.get_provider.return_value = provider
    values = {}
    mass.config.get_protocol_value.side_effect = lambda pid, key: values.get(key)
    codecs = {PlaybackQuality.LOSSLESS_COMPRESSED: ContentType.FLAC,
              PlaybackQuality.LOSSLESS_UNCOMPRESSED: ContentType.WAV,
              PlaybackQuality.COMPRESSED: ContentType.MP3}
    return SimpleNamespace(
        protocol_id="test", values=values, config=Mock(),
        playback_quality_codecs=codecs, live_source_codecs=codecs,
        default_playback_quality=PlaybackQuality.LOSSLESS_COMPRESSED,
        default_live_source_quality=None, live_sources_can_follow_playback_quality=True,
        output_codec=ContentType.FLAC,
        _codec_following_source=lambda lossy: ContentType.MP3 if lossy else ContentType.FLAC,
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
        self.assertEqual(profile_value(r, CONF_SAMPLE_RATES), PROFILE_DEFAULTS[CONF_SAMPLE_RATES])

    def test_explicit_choices_are_respected(self):
        r = renderer()
        r.values.update({
            CONF_PLAYBACK_QUALITY: PlaybackQuality.LOSSLESS_UNCOMPRESSED.value,
            CONF_LIVE_SOURCE_PLAYBACK_QUALITY: PlaybackQuality.COMPRESSED.value,
            CONF_RADIO_PLAYBACK_QUALITY: PlaybackQuality.LOSSLESS_COMPRESSED.value,
            CONF_SAMPLE_RATES: ["custom"],
            "replace_pause_with_stop": False,
        })
        self.assertEqual(PlayerProtocol.output_codec.fget(r), ContentType.WAV)
        self.assertEqual(PlayerProtocol._live_source_codec(r), ContentType.MP3)
        self.assertEqual(PlayerProtocol._radio_codec(r, True), ContentType.FLAC)
        self.assertFalse(DLNAPlayer.stops_on_pause.fget(r))
        self.assertEqual(profile_value(r, CONF_SAMPLE_RATES), ["custom"])
        media = PlayerMedia(uri="test", media_type=MediaType.TRACK)
        self.assertEqual(select_renderer_codec(r, media, ContentType.WAV, False), ContentType.WAV)
        r.output_codec_for = lambda kind, lossy: ContentType.WAV
        self.assertEqual(group_member_codec(r, media, None, ContentType.FLAC), ContentType.WAV)
        radio = PlayerMedia(uri="test", media_type=MediaType.RADIO)
        r.output_codec_for = lambda kind, lossy: ContentType.FLAC
        self.assertEqual(group_member_codec(r, radio, None, ContentType.MP3), ContentType.FLAC)

    def test_visible_standard_settings_keep_all_original_choices(self):
        r = renderer()
        original = [create_playback_quality_config_entry(r),
                    _create_radio_quality_config_entry(r),
                    _create_live_source_quality_config_entry(r), *PLAYER_CONFIG_ENTRIES]
        updated = apply_profile_defaults(original)
        before = {e.key: e for e in original}
        after = {e.key: e for e in updated}
        self.assertEqual(before.keys(), after.keys())
        for key in PROFILE_DEFAULTS:
            self.assertEqual(after[key].default_value, PROFILE_DEFAULTS[key])
            self.assertFalse(after[key].hidden)
            self.assertTrue(set(o.value for o in before[key].options or []) <=
                            set(o.value for o in after[key].options or []))
        self.assertEqual(after[CONF_PLAYBACK_QUALITY].options[0].value, SOURCE_AUTOMATIC)
        self.assertFalse(before["replace_pause_with_stop"].default_value)

    def test_disabled_provider_or_unrelated_device_unchanged(self):
        r = renderer()
        r.mass.get_provider.return_value = None
        self.assertIsNone(frontier_provider(r))
        r = renderer()
        r.device = SimpleNamespace(model_name="Other", manufacturer="Sonos")
        self.assertIsNone(frontier_provider(r))
        r.config.get_value.return_value = False
        self.assertFalse(profile_value(r, "replace_pause_with_stop"))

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
