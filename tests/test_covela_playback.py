"""Regression tests in the pinned official image."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from xml.etree import ElementTree

from music_assistant_models.enums import MediaType, ContentType
from music_assistant.models.player import PlayerMedia
from music_assistant.helpers.upnp import create_didl_metadata
from music_assistant.providers.frontier_silicon.playback import renderer_metadata, force_flac24
from music_assistant.providers.covela_universal_group.player import CovelaUniversalGroupPlayer
from music_assistant.providers.universal_group.player import UniversalGroupPlayer


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.provider = Mock(domain="frontier_silicon")
        self.provider.get_config_value.side_effect = lambda key, default: default
        self.protocol = SimpleNamespace(
            player=SimpleNamespace(own_protocol=SimpleNamespace(provider=self.provider)),
            provider=SimpleNamespace(domain="dlna"),
            mass=Mock(),
            device=SimpleNamespace(model_name="BlockC", model_description=None))
        self.media = PlayerMedia(uri="http://example.test/flow.flac", media_type=MediaType.FLOW_STREAM,
                                 title="Tïtle & more", artist="Ärtist", album="Album", duration=123)
    def test_preserve_transport_and_attach_metadata(self):
        original = create_didl_metadata(self.media, self.media.uri, False)
        result, title = renderer_metadata(self.protocol, self.media, self.media.uri, False)
        self.assertIn("Ärtist - Tïtle", title)
        self.assertIn('duration="00:02:03"', result)
        self.assertIn("<upnp:album>Album</upnp:album>", result)
        self.assertIn("DLNA.ORG_OP=00", result)
        root = ElementTree.fromstring(result)
        old = ElementTree.fromstring(original)
        self.assertEqual(root.find(".//{*}res").get("protocolInfo"), old.find(".//{*}res").get("protocolInfo"))
    def test_other_renderer_unchanged(self):
        self.protocol.player.own_protocol = None
        self.protocol.device = SimpleNamespace(model_name="Other", manufacturer="Sonos")
        result, _ = renderer_metadata(self.protocol, self.media, self.media.uri, False)
        self.assertEqual(result, create_didl_metadata(self.media, self.media.uri, False))
        self.assertFalse(force_flac24(self.protocol, ContentType.FLAC, [16,24]))
    def test_24bit_only_if_supported(self):
        self.assertTrue(force_flac24(self.protocol, ContentType.FLAC, [24]))
        self.assertFalse(force_flac24(self.protocol, ContentType.FLAC, [16,24]))
        self.assertFalse(force_flac24(self.protocol, ContentType.FLAC, [16]))
        self.assertFalse(force_flac24(self.protocol, ContentType.MP3, [16,24]))
    def test_group_is_separate(self):
        self.assertTrue(issubclass(CovelaUniversalGroupPlayer, UniversalGroupPlayer))
        self.assertIsNot(CovelaUniversalGroupPlayer._member_media, UniversalGroupPlayer._member_media)
