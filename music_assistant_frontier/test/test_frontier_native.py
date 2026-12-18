"""Offline regression checks for actual native group transactions and DIDL."""

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock
from xml.etree import ElementTree as ET

from music_assistant.providers.frontier_silicon.fsapi import parse, decode_value, decode_list, FSAPI, FSError
from music_assistant.providers.frontier_silicon.groups import GroupState, change_members, native_udn, read_group
from music_assistant.providers.frontier_silicon.metadata import didl
from music_assistant.providers.frontier_silicon.player import FrontierPlayer
from music_assistant.providers.frontier_silicon.provider import FrontierProvider

UDN = "12345678-1234-1234-1234-123456789abc"

class Radio:
    def __init__(self, ip):
        self.radio_name = ip
        self.group = GroupState(0, None)
        self.api = SimpleNamespace(ip=ip, set=AsyncMock(), list=AsyncMock())
        self.ensure_power = AsyncMock()
        self.refresh_group = AsyncMock()
        self.stop_for_group = AsyncMock()
        self.playback_state_is_active = False
        self.logger = SimpleNamespace(warning=lambda *a: None)


class NativeTests(unittest.IsolatedAsyncioTestCase):
    def test_xml(self):
        xml = parse(b"<fsapiResponse><status>FS_OK</status><value><c8_array>Wohnzimmer</c8_array></value></fsapiResponse>")
        self.assertEqual(decode_value(xml.find("value")), "Wohnzimmer")
        xml = parse(b"<fsapiResponse><status>FS_OK</status><value><u32>0</u32></value></fsapiResponse>")
        self.assertEqual(decode_value(xml.find("value")), 0)
        xml = parse(b'<fsapiResponse><status>FS_OK</status><item key="4"><field name="label"><c8_array>DAB</c8_array></field><field name="selectable"><u8>1</u8></field></item><listend/></fsapiResponse>')
        self.assertEqual(decode_list(xml), [{"key":"4","label":"DAB","selectable":1}])
        with self.assertRaises(FSError):
            parse(b'<!DOCTYPE foo><fsapiResponse/>')

    async def test_no_arbitrary_writes(self):
        api = FSAPI(None, "192.168.1.1", "1234")
        with self.assertRaises(ValueError):
            await api.set("play.info.name", "fake title")
        with self.assertRaises(ValueError):
            await api.set("debug.sntpclient.adjustlocaltime", 1)
        with self.assertRaises(ValueError):
            FSAPI(None, "8.8.8.8", "1234")

    async def test_group_create_join_remove_destroy(self):
        a,b = Radio("192.168.1.1"),Radio("192.168.1.2")
        a.api.list.return_value = [{"udn": UDN, "ipaddress": b.api.ip}]
        async def set_(node, value):
            if node.endswith("create"): a.group = GroupState(2,"group",attached=0)
            elif node.endswith("addClient"):
                self.assertEqual(value, UDN)
                a.group = GroupState(2,"group",attached=1)
                b.group = GroupState(1,"group")
            elif node.endswith("removeClient"):
                self.assertEqual(value, UDN)
                a.group = GroupState(2,"group",attached=0)
                b.group = GroupState(0,None)
            elif node.endswith("destroy"): a.group = GroupState(0,None)
        a.api.set.side_effect = set_
        await change_members(a,[b],[])
        self.assertEqual(b.group.role, 1)
        await change_members(a,[],[b])
        self.assertEqual((a.group.role,b.group.role),(0,0))
        self.assertEqual([x.args[0] for x in a.api.set.await_args_list],
                         ["multiroom.group.create","multiroom.group.addClient",
                          "multiroom.group.removeClient","multiroom.group.destroy"])

    async def test_existing_other_group_is_not_changed(self):
        a,b=Radio("192.168.1.1"),Radio("192.168.1.2")
        b.group=GroupState(1,"someone-elses-group")
        with self.assertRaises(FSError):
            await change_members(a,[b],[])
        a.api.set.assert_not_awaited()

    async def test_failed_add_rolls_back_own_group(self):
        a,b=Radio("192.168.1.1"),Radio("192.168.1.2")
        a.api.list.return_value=[{"udn":UDN,"ipaddress":b.api.ip}]
        async def set_(node,value):
            if node.endswith("create"): a.group=GroupState(2,"ours",attached=0)
            elif node.endswith("addClient"): raise FSError("denied")
            elif node.endswith("destroy"): a.group=GroupState(0,None)
        a.api.set.side_effect=set_
        with self.assertRaises(FSError):
            await change_members(a,[b],[])
        self.assertEqual(a.group.role,0)

    def test_udn_not_renderer_id(self):
        rows=[{"ipaddress":"192.168.1.2","udn":UDN}]
        self.assertEqual(native_udn(rows,"192.168.1.2"),UDN)
        with self.assertRaises(FSError):
            native_udn(rows,"192.168.1.3")

    def test_metadata(self):
        media=SimpleNamespace(title="A & B",artist="Ärtist",album="Record",image_url="http://example.test/a?x=1&y=2",
                              duration=257,stream_duration=256.25,queue_item_id="song")
        xml=ET.fromstring(didl(media,"http://example.test/t.flac","flac"))
        ns={"u":"urn:schemas-upnp-org:metadata-1-0/upnp/","d":"urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"}
        self.assertEqual(xml.find(".//u:artist",ns).get("role"),"Performer")
        self.assertEqual(xml.find(".//d:res",ns).get("duration"),"0:04:16.250")
        self.assertEqual(xml.find(".//d:res",ns).get("protocolInfo"),"http-get:*:audio/flac:*")
        live=ET.fromstring(didl(media,"http://example.test/t.flac","flac",live=True))
        self.assertIsNone(live.find(".//d:res",ns).get("duration"))

    async def test_codec_selection(self):
        from music_assistant_models.enums import ContentType, MediaType
        base = "http://ma.test:8097"
        media = SimpleNamespace(media_type=MediaType.TRACK, source_id="queue", queue_item_id="track")
        fmt = SimpleNamespace(codec_type=ContentType.FLAC, content_type=ContentType.FLAC)
        values = {"frontier_codec": "auto"}
        p = SimpleNamespace(
            mass=SimpleNamespace(streams=SimpleNamespace(base_url=base, resolve_stream_url=AsyncMock()),
                                 player_queues=SimpleNamespace(get_item=lambda *_: SimpleNamespace(
                                     streamdetails=SimpleNamespace(audio_format=fmt)))),
            player_id="player", radio_name="Radio", logger=SimpleNamespace(debug=lambda *a: None),
            get_config_value=lambda key, default=None: values.get(key, default),
        )
        p._legacy_codec = lambda: FrontierPlayer._legacy_codec(p)
        p.mass.streams.resolve_stream_url.return_value = base + "/single/session/queue/track/player.flac?x=1"
        async def resolve():
            return await FrontierPlayer._resolve_url(p, media)
        self.assertEqual(await resolve(), (base + "/single/session/queue/track/player.flac?x=1", "flac"))
        for codec in ("mp3", "aac", "wav", "flac"):
            values["frontier_codec"] = codec
            self.assertEqual(await resolve(), (base + f"/single/session/queue/track/player.{codec}?x=1", codec))
        values["frontier_codec"] = "auto"
        media.media_type = MediaType.RADIO
        self.assertEqual((await resolve())[1], "mp3")
        values["frontier_codec"] = "flac"
        self.assertEqual((await resolve())[1], "flac")
        media.media_type = MediaType.FLOW_STREAM
        p.mass.streams.resolve_stream_url.return_value = base + "/flow/session/queue/player.flac"
        values["frontier_codec"] = "mp3"
        self.assertEqual(await resolve(), (base + "/flow/session/queue/player.mp3", "mp3"))
        p.mass.streams.resolve_stream_url.return_value = "http://other.test/audio.flac"
        self.assertEqual(await resolve(), ("http://other.test/audio.flac", None))
        entries = await FrontierPlayer.get_config_entries(p)
        entry = next(e for e in entries if e.key == "frontier_codec")
        self.assertFalse(entry.advanced)
        self.assertEqual([o.value for o in entry.options], ["auto", "flac", "mp3", "aac", "wav"])
        del values["frontier_codec"]
        values.update(automatic_codec=False, output_codec="aac")
        self.assertEqual(p._legacy_codec(), "aac")

    def test_actual_ma_api(self):
        from music_assistant_models.enums import MediaType, PlayerFeature
        from music_assistant_models.config_entries import ConfigEntry
        from music_assistant_models.player import PlayerSource
        self.assertTrue(hasattr(PlayerFeature,"SELECT_SOURCE"))
        self.assertTrue(hasattr(PlayerFeature,"GAPLESS_PLAYBACK"))
        self.assertTrue(hasattr(MediaType,"AUDIO_SOURCE"))
        self.assertTrue(FrontierPlayer.prefer_native_grouping.fget(None))
        self.assertTrue(callable(FrontierProvider.change_group))
        PlayerSource(id="frontier_mode_0", name="Radio", passive=False,
                     can_play_pause=True, can_seek=False, can_next_previous=False)
        from music_assistant_models.enums import ConfigEntryType
        ConfigEntry(key="test", type=ConfigEntryType.BOOLEAN, label="Test", default_value=True)

if __name__ == "__main__":
    unittest.main()
