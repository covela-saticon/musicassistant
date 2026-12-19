"""Offline regression checks for actual native group transactions and DIDL."""

import asyncio
import time
from dataclasses import dataclass
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock
from xml.etree import ElementTree as ET

from music_assistant.providers.frontier_silicon.fsapi import parse, decode_value, decode_list, FSAPI, FSError
from music_assistant.providers.frontier_silicon.groups import GroupState, change_members, native_udn, read_group
from music_assistant.providers.frontier_silicon.metadata import didl, spotify_start_snapshot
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

    async def test_native_spotify_paused_group_join(self):
        states = {"sys.mode": 7, "play.status": 3}
        player = SimpleNamespace(
            _command_lock=asyncio.Lock(), _ma_media=None,
            radio_name="kitchen", logger=Mock(), update_state=Mock(),
            api=SimpleNamespace(list=AsyncMock(return_value=[
                {"key":"7","id":"Spotify","label":"Spotify"},
                {"key":"0","id":"IR","label":"Internet Radio"}])),
            _optional=AsyncMock(side_effect=lambda node: states[node]),
            _stop_locked=AsyncMock(),
        )
        player._native_spotify_paused = lambda: FrontierPlayer._native_spotify_paused(player)
        await FrontierPlayer.stop_for_group(player)
        player._stop_locked.assert_not_awaited()
        # A paused non-Spotify source must still use the existing stop.
        states["sys.mode"] = 0
        await FrontierPlayer.stop_for_group(player)
        self.assertEqual(player._stop_locked.await_count, 1)
        # Native Spotify actually playing also needs the existing stop.
        states.update({"sys.mode":7, "play.status":2})
        await FrontierPlayer.stop_for_group(player)
        self.assertEqual(player._stop_locked.await_count, 2)
        # MA-owned playback never takes the native Spotify exception.
        states["play.status"] = 3
        player._ma_media = object()
        await FrontierPlayer.stop_for_group(player)
        self.assertEqual(player._stop_locked.await_count, 3)
        player._ma_media = None
        # Unknown capabilities must fail closed to the existing stop.
        player.api.list.side_effect = FSError("unavailable")
        await FrontierPlayer.stop_for_group(player)
        self.assertEqual(player._stop_locked.await_count, 4)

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
        wav=ET.fromstring(didl(media,"http://example.test/t.wav","wav",size=6615044))
        self.assertEqual(wav.find(".//d:res",ns).get("size"),"6615044")
        self.assertEqual(wav.find(".//d:res",ns).get("protocolInfo"),"http-get:*:audio/x-wav:*")

    def test_spotify_start_metadata_preserves_live_transport(self):
        from music_assistant_models.enums import MediaType
        from music_assistant_models.player import PlayerMedia
        media = PlayerMedia(uri="spotify_connect://source", media_type=MediaType.AUDIO_SOURCE,
                            source_id="owner", queue_session_id="session", title="Spotify Connect")
        meta = SimpleNamespace(uri="spotify:track:abc", title="Title & <More>", artist="Artist",
                               album="Album", image_url="http://example.test/cover.jpg",
                               duration=215, elapsed_time_last_updated=int(time.time()))
        source = SimpleNamespace(playback_session_id="session", provider_instance_id="spotify",
                                 source_id="daemon", stream_metadata=meta)
        daemon = SimpleNamespace(playing=True, spotify_session_active=True, stop_called=False,
                                 active_player_id="owner", in_use_by_player=None, stream_metadata=meta)
        provider = SimpleNamespace(domain="spotify_connect", _daemons={"daemon": daemon})
        mass = SimpleNamespace(players=SimpleNamespace(get_audio_source_session=Mock(return_value=source)),
                               get_provider=Mock(return_value=provider))
        out, origin, duration = spotify_start_snapshot(mass, media)
        self.assertEqual((origin, duration), ("session", 215))
        self.assertEqual((out.title, out.artist, out.album, out.image_url),
                         (meta.title, meta.artist, meta.album, meta.image_url))
        self.assertEqual((out.uri, out.media_type, out.source_id, out.queue_session_id, out.duration),
                         (media.uri, media.media_type, media.source_id, media.queue_session_id, media.duration))
        self.assertEqual(media.title, "Spotify Connect")
        ns = {"u":"urn:schemas-upnp-org:metadata-1-0/upnp/", "d":"urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"}
        url = "http://ma.test/frontier-wav/token.wav"
        before = ET.fromstring(didl(media, url, "wav", live=True, size=635040044))
        after = ET.fromstring(didl(out, url, "wav", live=True, size=635040044))
        self.assertEqual(before.find(".//d:res", ns).attrib, after.find(".//d:res", ns).attrib)
        self.assertEqual(after.find(".//d:res", ns).text, url)
        self.assertEqual(after.find(".//u:class", ns).text, "object.item.audioItem.audioBroadcast")
        self.assertIsNone(after.find(".//d:res", ns).get("duration"))
        self.assertEqual(after.find(".//u:artist", ns).text, meta.artist)
        self.assertEqual(after.find(".//u:albumArtURI", ns).text, meta.image_url)
        # New selection before MA has attached reported metadata.
        source.stream_metadata = None
        self.assertEqual(spotify_start_snapshot(mass, media)[1], "active daemon cache")
        daemon.active_player_id = "other"
        self.assertIs(spotify_start_snapshot(mass, media)[0], media)
        daemon.active_player_id = "owner"
        meta.elapsed_time_last_updated -= 300
        self.assertIs(spotify_start_snapshot(mass, media)[0], media)
        source.playback_session_id = "different"
        self.assertIs(spotify_start_snapshot(mass, media)[0], media)
        source.playback_session_id = "session"
        source.stream_metadata = meta
        provider.domain = "airplay"
        self.assertIs(spotify_start_snapshot(mass, media)[0], media)

    async def test_spotify_cue_is_opt_in_and_session_scoped(self):
        from music_assistant_models.enums import MediaType
        from music_assistant_models.player import PlayerMedia
        media = PlayerMedia(uri="http://ma.test/old.wav", media_type=MediaType.AUDIO_SOURCE,
                            source_id="owner", queue_session_id="session", title="Spotify")
        meta = SimpleNamespace(uri="spotify:track:b", title="Second", artist="Artist",
                               album="Album", image_url="http://example.test/cover.jpg",
                               duration=215, elapsed_time_last_updated=int(time.time()))
        session = SimpleNamespace(playback_session_id="session", provider_instance_id="spotify",
                                  source_id="daemon", stream_metadata=meta)
        source = SimpleNamespace(domain="spotify_connect")
        current = SimpleNamespace(url=media.uri, upstream="http://ma.test/source.pcm",
                                  rate=44100, bits=16, closed=False)
        new = SimpleNamespace(url="http://ma.test/new.wav", producer=None, live=True, size=635040044)
        manager = SimpleNamespace(create=Mock(return_value=new), discard=Mock(), get=lambda _:new)
        renderer = SimpleNamespace(async_set_next_transport_uri=AsyncMock())
        enabled = False
        p = SimpleNamespace(
            mass=SimpleNamespace(players=SimpleNamespace(get_audio_source_session=lambda _:session),
                                 get_provider=lambda _:source),
            _command_lock=asyncio.Lock(), _ma_media=media, _next_media=None,
            player_id="master", api=SimpleNamespace(ip="192.168.7.40"),
            provider=SimpleNamespace(wav_relays=manager), logger=Mock(),
            get_config_value=lambda *_:enabled,
        )
        p._transport_metadata=lambda *args: FrontierPlayer._transport_metadata(p,*args)
        cue=FrontierPlayer._spotify_transition(p, media, "spotify:track:a", renderer)
        self.assertIsNone(await cue(current))
        manager.create.assert_not_called()
        enabled=True
        session.playback_session_id="other"
        self.assertIsNone(await cue(current))
        manager.create.assert_not_called()
        session.playback_session_id="session"
        self.assertIs(await cue(current),new)
        renderer.async_set_next_transport_uri.assert_awaited_once()
        self.assertEqual(renderer.async_set_next_transport_uri.await_args.args[:2],
                         (new.url,"Second"))
        self.assertIn("Artist",renderer.async_set_next_transport_uri.await_args.args[2])
        self.assertEqual(p._next_media.uri,new.url)
        self.assertEqual(p._next_media.queue_session_id,media.queue_session_id)
        self.assertIsNone(await cue(current))
        # A refused cue must not end the current stream or retry every PCM chunk.
        p._next_media=None
        renderer.async_set_next_transport_uri.reset_mock()
        renderer.async_set_next_transport_uri.side_effect=TimeoutError()
        cue=FrontierPlayer._spotify_transition(p,media,"spotify:track:a",renderer)
        self.assertIsNone(await cue(current))
        manager.discard.assert_called_once_with(new.url)
        self.assertIsNone(p._next_media)
        self.assertIsNone(await cue(current))
        renderer.async_set_next_transport_uri.assert_awaited_once()

    async def test_codec_selection(self):
        from music_assistant_models.enums import ContentType, MediaType
        base = "http://ma.test:8097"
        media = SimpleNamespace(media_type=MediaType.TRACK, source_id="queue", queue_item_id="track",
                                duration=123, stream_duration=123)
        fmt = SimpleNamespace(codec_type=ContentType.FLAC, content_type=ContentType.FLAC, sample_rate=44100)
        values = {"frontier_codec": "auto"}
        relay = SimpleNamespace(url=base + "/frontier-wav/token.wav", live=False, size=32545844)
        create = Mock(return_value=relay)
        p = SimpleNamespace(
            mass=SimpleNamespace(streams=SimpleNamespace(base_url=base, resolve_stream_url=AsyncMock()),
                                 player_queues=SimpleNamespace(get_item=lambda *_: SimpleNamespace(
                                     streamdetails=SimpleNamespace(audio_format=fmt)))),
            player_id="player", radio_name="Radio", logger=SimpleNamespace(debug=lambda *a: None, info=lambda *a: None),
            group=GroupState(0, None), api=SimpleNamespace(ip="192.168.7.40"),
            provider=SimpleNamespace(wav_relays=SimpleNamespace(create=create, get=lambda _: relay)),
            get_config_value=lambda key, default=None: values.get(key, default),
        )
        p._legacy_codec = lambda: FrontierPlayer._legacy_codec(p)
        p._is_live = FrontierPlayer._is_live
        single = base + "/single/session/queue/track/player"
        p.mass.streams.resolve_stream_url.return_value = single + ".flac?x=1"
        async def resolve():
            return await FrontierPlayer._resolve_url(p, media)
        self.assertEqual(await resolve(), (single + ".flac?x=1", "flac"))
        p.group = GroupState(2, "group", attached=1)
        self.assertEqual(await resolve(), (relay.url, "wav"))
        create.assert_called_with("player", p.api.ip, single + ".pcm;frontier_rate=44100;frontier_bits=16?x=1", 44100, 123, 16)
        fmt.sample_rate = 48000
        self.assertEqual((await resolve())[1], "wav")
        create.assert_called_with("player", p.api.ip, single + ".pcm;frontier_rate=48000;frontier_bits=16?x=1", 48000, 123, 16)
        for source in (ContentType.AAC, ContentType.MP4A, ContentType.MP3):
            fmt.codec_type = source
            self.assertEqual(await resolve(), (single + ".mp3?x=1", "mp3"))
        fmt.codec_type = ContentType.FLAC
        media.media_type = MediaType.RADIO
        self.assertEqual((await resolve())[1], "wav")
        create.assert_called_with("player", p.api.ip, single + ".pcm;frontier_rate=48000;frontier_bits=16?x=1", 48000, None, 16)
        p.group = GroupState(0, None)
        self.assertEqual((await resolve())[1], "flac")
        values["frontier_codec"] = "wav"
        self.assertEqual((await resolve())[1], "wav")
        create.assert_called_with("player", p.api.ip, single + ".pcm;frontier_rate=48000?x=1",
                                  48000, None, 24)
        values["frontier_codec"] = "auto"
        fmt.codec_type = ContentType.UNKNOWN
        fmt.content_type = ContentType.UNKNOWN
        self.assertEqual((await resolve())[1], "mp3")
        values["frontier_codec"] = "aac"
        self.assertEqual((await resolve())[1], "mp3")
        media.media_type = MediaType.FLOW_STREAM
        p.mass.streams.resolve_stream_url.return_value = base + "/flow/session/queue/player.flac"
        values["frontier_codec"] = "mp3"
        self.assertEqual(await resolve(), (base + "/flow/session/queue/player.mp3", "mp3"))
        p.mass.streams.resolve_stream_url.return_value = "http://other.test/audio.flac"
        self.assertEqual(await resolve(), ("http://other.test/audio.flac", None))
        entries = await FrontierPlayer.get_config_entries(p)
        entry = next(e for e in entries if e.key == "frontier_codec")
        self.assertFalse(entry.advanced)
        self.assertEqual([o.value for o in entry.options], ["auto", "flac", "mp3", "wav"])
        del values["frontier_codec"]
        values.update(automatic_codec=False, output_codec="aac")
        self.assertEqual(p._legacy_codec(), "mp3")

    async def test_patched_audio_format(self):
        from music_assistant.controllers.streams.audio import StreamsAudio
        from music_assistant_models.enums import ContentType, MediaType
        audio = object.__new__(StreamsAudio)
        audio._get_output_channels = lambda *a: "stereo"
        p = SimpleNamespace(provider=SimpleNamespace(domain="frontier_silicon"), player_id="radio",
                            get_supported_sample_rates=lambda: [(44100, 24), (48000, 24)])
        for rate in (44100, 48000):
            fmt = await audio.get_output_format(
                f"pcm;frontier_rate={rate}", p, 44100, 16, MediaType.RADIO)
            self.assertTrue(fmt.content_type.is_pcm())
            self.assertEqual((fmt.sample_rate, fmt.bit_depth, fmt.channels), (rate, 24, 2))
            for source_bits in (16, 24):
                fmt = await audio.get_output_format(
                    f"pcm;frontier_rate={rate};frontier_bits=16", p, 48000, source_bits, MediaType.TRACK)
                self.assertEqual(fmt.content_type, ContentType.from_bit_depth(16))
                self.assertEqual((fmt.sample_rate, fmt.bit_depth, fmt.channels), (rate, 16, 2))
        fmt = await audio.get_output_format("flac", p, 44100, 16, MediaType.RADIO)
        self.assertEqual(fmt.bit_depth, 24)
        p.provider.domain = "dlna"
        fmt = await audio.get_output_format("flac", p, 44100, 16, MediaType.TRACK)
        self.assertEqual(fmt.bit_depth, 16)

    def test_frontier_burst_scope(self):
        # Exercise the actual patched condition from the pinned MA controller,
        # not a copy of the selection logic.
        import ast
        import inspect
        import textwrap
        from music_assistant.controllers.streams.controller import StreamsController
        from music_assistant_models.enums import MediaType
        tree = ast.parse(textwrap.dedent(inspect.getsource(StreamsController.serve_queue_item_stream)))
        conditions = [node.test for node in ast.walk(tree) if isinstance(node, ast.If)
                      and "pcm;frontier_rate=44100" in ast.unparse(node.test)
                      and "needs_gapless_burst" in ast.unparse(node.test)]
        self.assertEqual(len(conditions), 1)
        expr = compile(ast.Expression(conditions[0]), "<pacing_scope>", "eval")
        player = SimpleNamespace(provider=SimpleNamespace(domain="frontier_silicon"),
                                 needs_gapless_burst=False)
        queue_item = SimpleNamespace(media_type=MediaType.TRACK,
                                     streamdetails=SimpleNamespace(is_realtime=False))
        request = SimpleNamespace(match_info={"fmt": "pcm;frontier_rate=44100"})
        def selected():
            return eval(expr, {}, dict(player=player, queue_item=queue_item, request=request,
                                      MediaType=MediaType))
        self.assertTrue(selected())
        request.match_info["fmt"] = "pcm;frontier_rate=48000"
        self.assertTrue(selected())
        for rate in (44100, 48000):
            request.match_info["fmt"] = f"pcm;frontier_rate={rate};frontier_bits=16"
            self.assertTrue(selected())
        request.match_info["fmt"] = "mp3"
        self.assertFalse(selected())
        request.match_info["fmt"] = "pcm;frontier_rate=44100"
        queue_item.streamdetails.is_realtime = True
        self.assertFalse(selected())
        queue_item.streamdetails.is_realtime = False
        queue_item.media_type = MediaType.RADIO
        self.assertFalse(selected())
        queue_item.media_type = MediaType.TRACK
        player.provider.domain = "dlna"
        self.assertFalse(selected())
        player.needs_gapless_burst = True
        self.assertTrue(selected())  # preserve MA's existing behavior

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
