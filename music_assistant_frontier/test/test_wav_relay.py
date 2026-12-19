"""HTTP and binary regression checks; runs both offline and in the MA image."""
import asyncio
import importlib.util
import logging
from pathlib import Path
import struct
import unittest
from types import SimpleNamespace
import wave
import io

from aiohttp import ClientPayloadError, ClientSession, web

try:
    from music_assistant.providers.frontier_silicon.wav_relay import (
        WavRelayManager, ReplayBuffer, byte_range, wave_header, wave_size,
    )
except ModuleNotFoundError:
    path = Path(__file__).resolve().parents[1] / "overlay/providers/frontier_silicon/wav_relay.py"
    spec = importlib.util.spec_from_file_location("frontier_wav_relay", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    WavRelayManager = module.WavRelayManager
    ReplayBuffer = module.ReplayBuffer
    byte_range = module.byte_range
    wave_header = module.wave_header
    wave_size = module.wave_size


class BinaryTests(unittest.TestCase):
    def test_wave_format(self):
        for rate in (44100, 48000):
            size = wave_size(rate, 25)
            header = wave_header(rate, size)
            self.assertEqual(len(header), 44)
            self.assertEqual(struct.unpack_from("<I", header, 4)[0], size - 8)
            self.assertEqual(struct.unpack_from("<I", header, 40)[0], size - 44)
            with wave.open(io.BytesIO(header)) as w:
                self.assertEqual((w.getframerate(), w.getsampwidth(), w.getnchannels(), w.getnframes()),
                                 (rate, 3, 2, rate * 25))
        self.assertEqual(wave_size(44100, None), 952560044)
        self.assertEqual(wave_size(44100, 25), 6615044)

    def test_wave_16_bit(self):
        for rate in (44100, 48000):
            size = wave_size(rate, 25, 16)
            header = wave_header(rate, size, 16)
            self.assertEqual(size, 44 + 25 * rate * 4)
            self.assertEqual(struct.unpack_from("<I", header, 4)[0], size - 8)
            self.assertEqual(struct.unpack_from("<I", header, 28)[0], rate * 4)
            self.assertEqual(struct.unpack_from("<I", header, 40)[0], size - 44)
            with wave.open(io.BytesIO(header)) as w:
                self.assertEqual((w.getframerate(), w.getsampwidth(), w.getnchannels(),
                                  w.getnframes()), (rate, 2, 2, rate * 25))
            self.assertEqual(wave_size(rate, None, 16), 44 + 3600 * rate * 4)

    def test_ranges(self):
        self.assertEqual(byte_range("bytes=308940-", 952560044), (206, 308940, 952560043))
        self.assertEqual(byte_range("bytes=0-63", 100), (206, 0, 63))
        self.assertEqual(byte_range("bytes=-12", 100), (206, 88, 99))
        self.assertEqual(byte_range(None, 100), (200, 0, 99))
        for bad in ("bytes=100-", "bytes=-0", "bytes=4-2", "bytes=1-2,3-4"):
            with self.assertRaises(ValueError):
                byte_range(bad, 100)

    def test_window(self):
        buffer = ReplayBuffer(b"HEAD", 12)
        buffer.append(b"0123456789")
        buffer.append(b"abcdef")
        self.assertEqual(buffer.start, 8)
        self.assertEqual(buffer.end, 20)
        self.assertEqual(buffer.read(8, 1024), b"456789")
        self.assertEqual(buffer.read(14, 1024), b"abcdef")
        with self.assertRaises(ValueError):
            buffer.read(7, 4)


class HttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = 0
        self.active = 0
        self.max_active = 0
        self.data = bytes(range(251)) * 6325
        self.data = self.data[:len(self.data) // 6 * 6]
        self.routes = {}
        app = web.Application()
        app.router.add_get("/single/a.pcm", self.pcm)
        app.router.add_route("*", "/frontier-wav/{name}", self.route)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.base = "http://127.0.0.1:" + str(site._server.sockets[0].getsockname()[1])
        self.client = ClientSession()
        def register(path, handler):
            self.routes[path] = handler
            return lambda: self.routes.pop(path, None)
        streams = SimpleNamespace(base_url=self.base, register_dynamic_route=register)
        self.manager = WavRelayManager(streams, self.client, logging.getLogger("test"))

    async def asyncTearDown(self):
        await self.manager.close()
        await self.client.close()
        await self.runner.cleanup()

    async def route(self, request):
        if request.path not in self.routes:
            raise web.HTTPNotFound()
        return await self.routes[request.path](request)

    async def pcm(self, request):
        self.calls += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        bits = int(request.query.get("bits", "24"))
        frame_bytes = 2 * (bits // 8)
        payload = self.data[:len(self.data) // frame_bytes * frame_bytes]
        response = web.StreamResponse(headers={"Content-Type": f"audio/pcm;rate=44100;bitrate={bits};channels=2"})
        await response.prepare(request)
        try:
            for i in range(0, len(payload), 16384):
                await response.write(payload[i:i+16384])
                await asyncio.sleep(.001)
        except ConnectionError:
            pass
        finally:
            self.active -= 1
        return response

    def new(self, ip="127.0.0.1"):
        return self.manager.create("radio", ip, self.base + "/single/a.pcm", 44100,
                                   len(self.data) / (44100 * 6))

    async def test_head_then_reconnect(self):
        relay = self.new()
        size = len(self.data) + 44
        async with self.client.head(relay.url) as r:
            self.assertEqual(r.headers["Content-Length"], str(size))
            self.assertEqual(r.headers["Content-Type"], "audio/x-wav")
            self.assertEqual(r.status, 200)
        self.assertEqual(self.calls, 0)
        async with self.client.get(relay.url, headers={"Range": "bytes=0-400000"}) as r:
            self.assertEqual(r.status, 206)
            self.assertEqual(r.headers["Content-Range"], f"bytes 0-400000/{size}")
            first = await r.read()
        full = wave_header(44100, size) + self.data
        self.assertEqual(first, full[:400001])
        async with self.client.get(relay.url, headers={"Range": "bytes=308940-"}) as r:
            self.assertEqual(r.status, 206)
            self.assertEqual(await asyncio.wait_for(r.read(), 10), full[308940:])
        self.assertEqual(self.calls, 1)
        self.assertFalse(relay.failed)
        async with self.client.get(relay.url, headers={"Range": f"bytes={size}-"}) as r:
            self.assertEqual(r.status, 416)

    async def test_drop_full_connection_and_resume(self):
        relay = self.new()
        r = await self.client.get(relay.url, headers={"Range": "bytes=0-"})
        first = await r.content.readexactly(442260)
        r.close()
        async with self.client.get(relay.url, headers={"Range": "bytes=308940-"}) as r:
            self.assertEqual(r.status, 206)
            data = await asyncio.wait_for(r.read(), 10)
        full = wave_header(44100, relay.size) + self.data
        self.assertEqual(first, full[:442260])
        self.assertEqual(data, full[308940:])
        self.assertEqual(self.calls, 1)

    async def test_next_waits_for_current_source(self):
        a, b = self.new(), self.new()
        first = await self.client.get(a.url)
        await first.content.readexactly(1000)
        second = await self.client.get(b.url)
        async def read_b():
            return await second.read()
        pending = asyncio.create_task(read_b())
        await first.read()
        self.assertEqual(await asyncio.wait_for(pending, 10), wave_header(44100, b.size) + self.data)
        self.assertEqual(self.calls, 2)
        self.assertEqual(self.max_active, 1)

    async def test_16_bit_group_http_reconnect(self):
        payload = self.data[:len(self.data) // 4 * 4]
        for rate in (44100, 48000):
            relay = self.manager.create("radio", "127.0.0.1",
                                        self.base + "/single/a.pcm?bits=16", rate,
                                        len(payload) / (rate * 4), 16)
            size = len(payload) + 44
            full = wave_header(rate, size, 16) + payload
            async with self.client.head(relay.url) as r:
                self.assertEqual(r.headers["Content-Length"], str(size))
            before = self.calls
            async with self.client.get(relay.url, headers={"Range": "bytes=0-400000"}) as r:
                self.assertEqual(r.status, 206)
                self.assertEqual(await asyncio.wait_for(r.read(), 10), full[:400001])
            async with self.client.get(relay.url, headers={"Range": "bytes=308940-"}) as r:
                self.assertEqual(r.status, 206)
                self.assertEqual(await asyncio.wait_for(r.read(), 10), full[308940:])
            self.assertEqual(self.calls, before + 1)
            self.assertFalse(relay.failed)
            self.assertEqual(relay.byte_rate, rate * 4)
            self.manager.discard(relay.url)

    async def test_byte_backpressure_no_two_second_ceiling(self):
        relay = self.new()
        # Smaller capacity for a deterministic check; source is not opened.
        relay.prefetch_bytes = 4 * 44100 * 6
        relay.reader = asyncio.current_task()
        relay.cursor = 44
        chunk = bytes(64 * 1024)
        limit = relay.prefetch_bytes // len(chunk)
        for _ in range(limit):
            await asyncio.wait_for(relay._append(chunk), 1)
        self.assertGreater(relay.buffer.end - relay.cursor, 3 * 44100 * 6)
        pending = asyncio.create_task(relay._append(chunk))
        await asyncio.sleep(.01)
        self.assertFalse(pending.done(), "Memory limit must apply real backpressure")
        async with relay.changed:
            relay.cursor += len(chunk)
            relay.changed.notify_all()
        await asyncio.wait_for(pending, 1)
        self.assertLessEqual(relay.buffer.end - relay.cursor, relay.prefetch_bytes)
        # Reconnect behind the old cursor while a read is in flight: wait
        # until the new reader catches up rather than dropping unread data.
        async with relay.changed:
            relay.cursor = 44
            relay.changed.notify_all()
        pending = asyncio.create_task(relay._append(chunk))
        await asyncio.sleep(.01)
        self.assertFalse(pending.done())
        self.assertEqual(relay.buffer.read(44, len(chunk)), chunk)
        async with relay.changed:
            relay.cursor += 2 * len(chunk)
            relay.changed.notify_all()
        await asyncio.wait_for(pending, 1)
        relay.reader = None

    async def test_live_initial_reserve_and_range(self):
        relay = self.manager.create("radio", "127.0.0.1",
                                    self.base + "/single/a.pcm", 44100, None)
        target = 44 + 44100 * 6 * 3
        end = target + 65535
        async with self.client.get(relay.url, headers={"Range": f"bytes=0-{end}"}) as r:
            header = await asyncio.wait_for(r.content.readexactly(44), 8)
            self.assertGreaterEqual(relay.buffer.end, target)
            rest = await asyncio.wait_for(r.read(), 8)
        self.assertEqual(header, wave_header(44100, relay.size))
        self.assertEqual(rest, self.data[:end + 1 - 44])
        async with self.client.get(relay.url, headers={"Range": "bytes=308940-374475"}) as r:
            self.assertEqual(await asyncio.wait_for(r.read(), 8),
                             (header + self.data)[308940:374476])
        self.assertEqual(self.calls, 1)

    async def test_live_16_bit_initial_reserve(self):
        relay = self.manager.create("radio", "127.0.0.1",
                                    self.base + "/single/a.pcm?bits=16", 48000, None, 16)
        target = 44 + 48000 * 4 * 3
        end = target + 65535
        async with self.client.get(relay.url, headers={"Range": f"bytes=0-{end}"}) as r:
            header = await asyncio.wait_for(r.content.readexactly(44), 8)
            self.assertGreaterEqual(relay.buffer.end, target)
            rest = await asyncio.wait_for(r.read(), 8)
        self.assertEqual(header, wave_header(48000, relay.size, 16))
        self.assertEqual(rest, self.data[:end + 1 - 44])
        self.assertEqual(self.calls, 1)

    async def test_spotify_segment_preserves_one_pcm_request(self):
        payload = self.data[:len(self.data)//4*4]
        a = self.manager.create("radio", "127.0.0.1",
                                self.base + "/single/a.pcm?bits=16", 44100, None, 16)
        staged = asyncio.Event()
        next_relay = None

        async def transition(current):
            nonlocal next_relay
            if next_relay is not None or current.high_water <= 44:
                return None
            next_relay = self.manager.create("radio", "127.0.0.1", current.upstream,
                                             current.rate, None, current.bits)
            next_relay.producer = asyncio.current_task()
            staged.set()
            return next_relay

        a.transition = transition

        async def read_until_early_eof(response):
            chunks = []
            try:
                async for chunk in response.content.iter_chunked(16384):
                    chunks.append(chunk)
            except ClientPayloadError:
                pass  # The hardware-tested one-hour header intentionally ends early.
            return b"".join(chunks)

        async with self.client.get(a.url) as first:
            read_a = asyncio.create_task(read_until_early_eof(first))
            await asyncio.wait_for(staged.wait(), 10)
            async with self.client.get(next_relay.url) as second:
                data_a = await asyncio.wait_for(read_a, 10)
                # Mirror a confirmed TrackURI switch: remove the previous
                # item while the single source is still serving the new one.
                self.manager.discard(a.url)
                data_b = await asyncio.wait_for(read_until_early_eof(second), 10)
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.max_active, 1)
        self.assertEqual(data_a[:44], wave_header(44100, a.size, 16))
        self.assertEqual(data_b[:44], wave_header(44100, next_relay.size, 16))
        self.assertEqual(len(data_a[44:]) % 4, 0)
        self.assertEqual(data_a[44:] + data_b[44:], payload)
        self.assertFalse(next_relay.failed)

    async def test_wrong_ip_forbidden(self):
        relay = self.new("192.168.7.40")
        async with self.client.get(relay.url) as r:
            self.assertEqual(r.status, 403)
        self.assertEqual(self.calls, 0)
        self.manager.discard(relay.url)
        async with self.client.get(relay.url) as r:
            self.assertEqual(r.status, 404)


if __name__ == "__main__":
    unittest.main()
