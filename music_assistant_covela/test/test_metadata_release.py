"""Check actual release's DLNA metadata independently of transport."""

from dataclasses import replace
from unittest.mock import MagicMock
from xml.etree import ElementTree as ET

from music_assistant_models.enums import MediaType
from music_assistant_models.player import PlayerMedia
from music_assistant_models.streamdetails import StreamMetadata
from music_assistant.helpers.playback_metadata import resolve_playback_metadata, merge_stream_metadata
from music_assistant.helpers.upnp import create_didl_metadata
from music_assistant.providers.dlna.gapless_source import GaplessAudioSource

ns = {"d": "urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/",
      "dc": "http://purl.org/dc/elements/1.1/",
      "upnp": "urn:schemas-upnp-org:metadata-1-0/upnp/"}

def xml(media, **kwargs):
    return ET.fromstring(create_didl_metadata(media, include_stream_metadata=True, **kwargs))

def check(media, duration, media_class, flags):
    root = xml(media)
    item = root.find("d:item", ns)
    assert item.find("dc:title", ns).text == "Titre & Song"
    assert item.find("upnp:artist", ns).text == "Artist"
    assert item.find("upnp:album", ns).text == "Album"
    assert item.find("upnp:albumArtURI", ns).text == "http://server/cover.jpg"
    res = item.find("d:res", ns)
    assert res.get("duration") == duration
    assert flags in res.get("protocolInfo")
    assert item.find("upnp:class", ns).text == media_class

base = PlayerMedia(uri="http://server/track.flac", media_type=MediaType.TRACK,
                   title="Titre & Song", artist="Artist", album="Album",
                   image_url="http://server/cover.jpg", duration=240,
                   queue_item_id="item", source_id="queue")
for _ in ("Tidal", "NFS"):
    check(base, "00:04:00", "object.item.audioItem.musicTrack", "015000000")
    check(replace(base, stream_duration=10), "00:00:10",
          "object.item.audioItem.musicTrack", "015000000")

source = PlayerMedia(uri="http://server/live.flac", media_type=MediaType.AUDIO_SOURCE,
                     source_id="player", queue_session_id="session")
metadata = StreamMetadata(title=base.title, artist=base.artist, album=base.album,
                           image_url=base.image_url, duration=240, elapsed_time=30,
                           elapsed_time_last_updated=123)
mass = MagicMock()
session = mass.players.get_audio_source_session.return_value
session.playback_session_id = "session"
session.stream_metadata = metadata
snapshot = resolve_playback_metadata(mass, source)
assert snapshot.duration == 240 and snapshot.stream_duration == 210
assert snapshot.elapsed_time == 30 and snapshot.elapsed_time_last_updated == 123
assert snapshot.uri == source.uri and snapshot.media_type == source.media_type
check(snapshot, "00:03:30", "object.item.audioItem.audioBroadcast", "017000000")
check(replace(snapshot, media_type=MediaType.FLOW_STREAM), "00:03:30",
      "object.item.audioItem.audioBroadcast", "017000000")
radio = replace(base, media_type=MediaType.RADIO, duration=None, stream_duration=None)
check(radio, None, "object.item.audioItem.audioBroadcast", "017000000")
assert xml(snapshot, live_track_id="segment").find("d:item/d:res", ns).get("duration") == "00:03:30"

gapless = object.__new__(GaplessAudioSource)
gapless.media = source
snap = gapless._source_media(metadata)
assert snap.duration == 240 and snap.stream_duration == 210 and snap.elapsed_time == 30
print("PASS: known durations, position, display fields, live/track flags and gapless snapshots.")

# The original UNDOK profile identifies finite songs as musicTrack, even where
# we continue to use our existing streaming flags and HTTP resource.
old_item = xml(snapshot).find("d:item", ns)
new_item = xml(snapshot, frontier_single_track=True).find("d:item", ns)
assert new_item.find("upnp:class", ns).text == "object.item.audioItem.musicTrack"
assert new_item.find("upnp:artist", ns).get("role") == "Performer"
assert new_item.find("upnp:artist", ns).text == old_item.find("upnp:artist", ns).text
assert new_item.find("d:res", ns).attrib == old_item.find("d:res", ns).attrib
assert new_item.find("d:res", ns).text == old_item.find("d:res", ns).text
assert xml(radio, frontier_single_track=True).find("d:item/upnp:class", ns).text == "object.item.audioItem.audioBroadcast"
assert xml(source, frontier_single_track=True).find("d:item/upnp:class", ns).text == "object.item.audioItem.audioBroadcast"
assert xml(base, frontier_single_track=True).find("d:item/d:res", ns).attrib == xml(base).find("d:item/d:res", ns).attrib
assert xml(snapshot, live_track_id="segment", frontier_single_track=True).find("d:item/d:res", ns).attrib == xml(snapshot, live_track_id="segment").find("d:item/d:res", ns).attrib

from music_assistant.providers.dlna.player import DLNAPlayer
renderer = MagicMock()
renderer._frontier_power_client = object()
renderer.protocol_parent_id = "player"
renderer.player_id = "dlna"
assert DLNAPlayer._use_frontier_single_track_metadata(renderer, snapshot)
assert not DLNAPlayer._use_frontier_single_track_metadata(renderer, replace(snapshot, source_id="ugp-group"))
assert not DLNAPlayer._use_frontier_single_track_metadata(renderer, replace(snapshot, custom_data={"ugp_player_id": "group"}))
renderer._frontier_power_client = None
assert not DLNAPlayer._use_frontier_single_track_metadata(renderer, snapshot)
print("PASS: UNDOK-style single Frontier song metadata without transport or group changes.")
