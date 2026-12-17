"""Contract coverage for the ported group format and segmented source."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, AsyncMock
from xml.etree import ElementTree

from music_assistant_models.enums import ContentType, MediaType, PlayerType
from music_assistant_models.media_items import AudioFormat
from music_assistant.models.player import PlayerMedia
from music_assistant.models.player_protocol import Delivery, PlayableFormat
from music_assistant.providers.covela_universal_group.player import CovelaUniversalGroupPlayer
from music_assistant.providers.frontier_silicon.gapless_source import GaplessAudioSource
from music_assistant.providers.frontier_silicon.playback import segment_metadata
from music_assistant.providers.frontier_silicon.output_policy import source_codec
from music_assistant.providers.spotify_connect.models import BackendQueueEntry, QueueEntrySource


def protocol(codecs, rates):
    return SimpleNamespace(
        playable_formats=[PlayableFormat(codec, (44100,48000), (16,24), (Delivery.STREAM,)) for codec in codecs],
        get_supported_sample_rates=lambda codec: rates,
        deliveries_for=lambda codec: (Delivery.STREAM,),
    )


class GroupPortTests(unittest.TestCase):
    def group(self, outputs, details):
        mass = Mock()
        mass.players.iter_group_members.return_value = [
            SimpleNamespace(type=PlayerType.PLAYER, resolve_output_protocol=lambda p=p:p)
            for p in outputs
        ]
        mass.player_queues.get_item.return_value = SimpleNamespace(streamdetails=details)
        return SimpleNamespace(mass=mass, _group_player=Mock())

    def test_lossless_rate_and_depth_shared(self):
        details = SimpleNamespace(audio_format=AudioFormat(content_type=ContentType.FLAC, sample_rate=48000, bit_depth=16))
        g = self.group([protocol([ContentType.FLAC],[(44100,24),(48000,24)])]*2,details)
        media = PlayerMedia(uri="test", media_type=MediaType.TRACK, source_id="q",queue_item_id="i")
        result = CovelaUniversalGroupPlayer._choose_output(g, media)
        self.assertEqual((result.content_type,result.sample_rate,result.bit_depth),(ContentType.FLAC,48000,24))

    def test_radio_not_lossless(self):
        details = SimpleNamespace(audio_format=AudioFormat(content_type=ContentType.AAC, sample_rate=44100, bit_depth=16))
        g = self.group([protocol([ContentType.MP3],[(44100,24)])]*2,details)
        media = PlayerMedia(uri="test", media_type=MediaType.RADIO,source_id="q",queue_item_id="i")
        self.assertEqual(CovelaUniversalGroupPlayer._choose_output(g, media).content_type,ContentType.MP3)
        self.assertEqual(source_codec(MediaType.TRACK,details,ContentType.FLAC),ContentType.AAC)

    def test_incompatible_group_stays_official(self):
        g = self.group([protocol([ContentType.FLAC],[(44100,24)]),protocol([ContentType.MP3],[(44100,16)])],None)
        media = PlayerMedia(uri="test",media_type=MediaType.TRACK)
        self.assertIsNone(CovelaUniversalGroupPlayer._choose_output(g,media))

    def test_mixed_power_and_unknown(self):
        group = SimpleNamespace(_native_power_members=lambda: [SimpleNamespace(powered=True),SimpleNamespace(powered=False)])
        self.assertIs(CovelaUniversalGroupPlayer.powered.fget(group),False)
        group._native_power_members=lambda:[SimpleNamespace(powered=True),SimpleNamespace(powered=None)]
        self.assertIsNone(CovelaUniversalGroupPlayer.powered.fget(group))
        group._native_power_members=lambda:[SimpleNamespace(powered=True),SimpleNamespace(powered=True)]
        self.assertIs(CovelaUniversalGroupPlayer.powered.fget(group),True)

    def test_segment_didl_keeps_legacy_flags_and_remaining_duration(self):
        media=PlayerMedia(uri="test", title="Tïtle", artist="Ärtist",album="A&B",duration=120,stream_duration=10)
        xml=segment_metadata(media,"http://example.test/segment.flac","unique-id")
        root=ElementTree.fromstring(xml)
        res=root.find(".//{*}res")
        self.assertEqual(res.get("duration"),"00:00:10")
        self.assertIn("DLNA.ORG_FLAGS=01700000000000000000000000000000",res.get("protocolInfo"))
        self.assertEqual(root.find(".//{*}title").text,"Ärtist - Tïtle")

    def test_spotify_queue_entry_accepts_metadata(self):
        # BackendQueueEntry remains backward compatible with existing constructors.
        self.assertIn("metadata", BackendQueueEntry.__dataclass_fields__)


class GaplessPortTests(unittest.IsolatedAsyncioTestCase):
    async def test_unverified_renderer_never_enters_gapless(self):
        protocol=SimpleNamespace(player=SimpleNamespace(own_protocol=None))
        media=PlayerMedia(uri="test",media_type=MediaType.AUDIO_SOURCE)
        self.assertIsNone(await GaplessAudioSource.create(protocol,media,"http://example.test/source.flac"))
