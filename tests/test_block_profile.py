"""Regression tests for the portable Block profile selection."""

import unittest
from music_assistant.providers.frontier_silicon.profile import (
    APPLY_ALL, APPLY_FLAC, APPLY_RADIO, APPLY_PAUSE, add_protocol_prefix,
    is_validated_block, profile_values,
)


class BlockProfileTests(unittest.TestCase):
    def test_validated_families_only(self):
        for model, firmware in (
            ("BlockC", None), (None, "ir-mmi-FS2026-0500-0792"),
            (None, "ir-mmi-FS2026-0500-0668"),
        ):
            self.assertTrue(is_validated_block(model, firmware))
        self.assertFalse(is_validated_block("Other", "ir-mmi-FS2026-0500-1234"))

    def test_radio_does_not_change_music(self):
        self.assertEqual(profile_values(APPLY_RADIO), {"radio_playback_quality": "compressed"})

    def test_flac_pairs(self):
        values = profile_values(APPLY_FLAC)
        self.assertEqual(values["playback_quality"], "lossless_compressed")
        self.assertEqual(values["live_source_playback_quality"], "lossless_compressed")
        self.assertEqual(values["sample_rates"], ["44100||24", "48000||24"])
        self.assertNotIn("radio_playback_quality", values)

    def test_combined_and_pause(self):
        self.assertEqual(profile_values(APPLY_PAUSE), {"replace_pause_with_stop": True})
        self.assertEqual(len(profile_values(APPLY_ALL)), 5)

    def test_isolated_action_values(self):
        values = profile_values(APPLY_FLAC)
        values["sample_rates"].clear()
        self.assertEqual(len(profile_values(APPLY_FLAC)["sample_rates"]), 2)

    def test_prefix(self):
        self.assertEqual(
            add_protocol_prefix("uuid:block", "||protocol||", profile_values(APPLY_RADIO)),
            {"uuid:block||protocol||radio_playback_quality": "compressed"},
        )
