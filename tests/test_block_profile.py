"""Regression tests for fixed Frontier identity recognition."""
import unittest
from types import SimpleNamespace
from music_assistant.providers.frontier_silicon.profile import (
    is_validated_block, is_frontier_identity, renderer_identity, FIXED_PROFILE_KEYS,
)


class BlockProfileTests(unittest.TestCase):
    def test_validated_families(self):
        for model, firmware in (
            ("BlockC", None), ("VR-120", None),
            (None, "ir-mmi-FS2026-0500-0792"),
            (None, "ir-mmi-FS2026-0500-0668"),
        ):
            self.assertTrue(is_validated_block(model, firmware))
        self.assertFalse(is_validated_block("Other", "ir-mmi-FS2026-0500-1234"))

    def test_frontier_identity(self):
        self.assertTrue(is_frontier_identity("Frontier Silicon Ltd", None, None))
        self.assertTrue(is_frontier_identity(None, None, "ir-mmi-FS2026-0500-1234"))
        self.assertFalse(is_frontier_identity("Sonos", "Other", None))

    def test_raw_description(self):
        renderer = SimpleNamespace(device=SimpleNamespace(
            model_name="Radio", manufacturer="Unknown",
            device=SimpleNamespace(model_description="ir-mmi-FS2026-0500-0792"),
        ))
        self.assertTrue(is_frontier_identity(*renderer_identity(renderer)))
        self.assertFalse(is_frontier_identity(*renderer_identity(SimpleNamespace(device=None))))

    def test_fixed_profile_keys(self):
        self.assertEqual(len(FIXED_PROFILE_KEYS), 5)
