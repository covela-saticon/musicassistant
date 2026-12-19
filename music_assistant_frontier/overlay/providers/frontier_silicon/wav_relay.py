"""One MA PCM response, one Frontier renderer, resumable canonical RIFF/WAVE.

The firmware distributes the audio. The relay never contacts an individual
group member. MA supplies one ordinary PCM stream; HEAD is side-effect free.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import struct
from collections import deque
from uuid import uuid4

from aiohttp import ClientError, ClientTimeout, web

MIME = "audio/x-wav"
LIVE_SECONDS = 3600  # hardware-tested declaration, not a proven indefinite stream
REPLAY_SECONDS = 60
# Buffer bytes, not a playback-speed throttle. The renderer pulls at its
# own pace; only finite memory and HTTP backpressure limit the relay.
PREFETCH_BYTES = 16 * 1024 * 1024
# A realtime source cannot burst ahead of audio it has not received yet.
# Bank a small jitter reserve once, then serve immediately on demand.
LIVE_START_SECONDS = 3
LIVE_START_TIMEOUT = 6
RECONNECT_SECONDS = 25
CHUNK = 64 * 1024


def wave_size(rate: int, duration: float | None, bits: int = 24) -> int:
    if rate not in (44100, 48000):
        raise ValueError("Unsupported Frontier sample rate")
    if bits not in (16, 24):
        raise ValueError("Unsupported Frontier WAV bit depth")
    frame_bytes = 2 * (bits // 8)
    seconds = LIVE_SECONDS if duration is None else float(duration)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Invalid WAV duration")
    frames = round(seconds * rate)
    if not 0 < frames * frame_bytes <= 0xFFFFFFFF - 36:
        raise ValueError("WAV exceeds the RIFF size limit")
    return 44 + frames * frame_bytes


def wave_header(rate: int, size: int, bits: int = 24) -> bytes:
    if bits not in (16, 24):
        raise ValueError("Unsupported Frontier WAV bit depth")
    frame_bytes = 2 * (bits // 8)
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI", b"RIFF", size - 8, b"WAVE", b"fmt ", 16,
        1, 2, rate, rate * frame_bytes, frame_bytes, bits, b"data", size - 44,
    )


def byte_range(value: str | None, size: int) -> tuple[int, int, int]:
    """Inclusive endpoints; one RFC byte range only."""
    if value is None:
        return 200, 0, size - 1
    match = re.fullmatch(r"bytes=(\d{0,16})-(\d{0,16})", value.strip())
    if not match or not any(match.groups()):
        raise ValueError("Invalid or multiple Range")
    first, last = match.groups()
    if not first:
        suffix = int(last)
        if suffix <= 0:
            raise ValueError("Empty suffix")
        return 206, max(0, size - suffix), size - 1
    start = int(first)
    end = min(int(last), size - 1) if last else size - 1
    if start >= size or end < start:
        raise ValueError("Unsatisfiable Range")
    return 206, start, end


class ReplayBuffer:
    """Absolute byte positions, retaining a bounded window of the PCM body."""

    def __init__(self, header: bytes, capacity: int):
        self.header = header
        self.capacity = capacity
        self.start = self.end = len(header)
        self.chunks: deque[tuple[int, bytes]] = deque()

    def append(self, chunk: bytes):
        if not chunk:
            return
        self.chunks.append((self.end, chunk))
        self.end += len(chunk)
        while self.chunks and self.end - self.chunks[0][0] > self.capacity:
            offset, data = self.chunks.popleft()
            if self.end - offset - len(data) < self.capacity:
                # Trim just the portion outside the window.
                n = self.end - offset - self.capacity
                self.chunks.appendleft((offset + n, data[n:]))
                break
        self.start = self.chunks[0][0] if self.chunks else self.end

    def available(self, offset: int) -> bool:
        return (offset < len(self.header) and self.start == len(self.header)) or offset >= self.start

    def read(self, offset: int, limit: int) -> bytes:
        if offset < len(self.header):
            return self.header[offset:offset + limit]
        if offset < self.start:
            raise ValueError("Requested audio is outside the replay window")
        for start, data in self.chunks:
            if start <= offset < start + len(data):
                idx = offset - start
                return data[idx:idx + limit]
        return b""


class WavRelay:
    def __init__(self, manager, player_id, ip, upstream, rate, duration, bits: int = 24):
        self.manager = manager
        self.player_id = player_id
        self.ip = ip
        self.upstream = upstream
        self.rate = rate
        self.live = duration is None
        self.bits = bits
        self.size = wave_size(rate, duration, bits)
        self.frame_bytes = 2 * (bits // 8)
        self.byte_rate = rate * self.frame_bytes
        # Keep approximately the same audio-duration budget when switching
        # between 16- and 24-bit PCM, rather than increasing latency.
        self.prefetch_bytes = PREFETCH_BYTES * self.frame_bytes // 6
        self.buffer = ReplayBuffer(
            wave_header(rate, self.size, bits),
            self.byte_rate * REPLAY_SECONDS + self.prefetch_bytes
        )
        self.path = "/frontier-wav/" + uuid4().hex + ".wav"
        self.url = manager.streams.base_url + self.path
        self.changed = asyncio.Condition()
        self.reader = None
        self.cursor = 0
        self.high_water = 0
        self.producer = None
        self.expiry = None
        self.done = False
        self.closed = False
        self.failed = False
        self.max_source_wait = 0.0
        self.transition = None  # optional Spotify-only segment callback
        self.unregister = manager.streams.register_dynamic_route(self.path, self.serve)
        self.logger = manager.logger

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.unregister()
        if self.expiry:
            self.expiry.cancel()
            self.expiry = None
        if self.producer and not self.done and not self.producer.done():
            self.producer.cancel()
        # Wake handlers blocked on data even if the task was cancelled before it ran.
        if self.reader:
            self.reader.cancel()
        self.reader = None

    def _expire_reader(self):
        self.expiry = None
        if self.reader is None and not self.done:
            self.logger.debug("Frontier WAV reconnect window expired for %s", self.player_id)
            self.manager.discard(self.url)

    def _has_room(self, size: int) -> bool:
        return self.reader is not None and (
            self.buffer.end - max(self.cursor, len(self.buffer.header)) + size
            <= self.prefetch_bytes
        )

    async def _wait_for_room(self):
        async with self.changed:
            await self.changed.wait_for(lambda: self.closed or self._has_room(CHUNK))

    async def _append(self, data: bytes):
        async with self.changed:
            # Re-check after the async upstream read: a reconnect may have
            # moved the active reader backwards meanwhile. Never overwrite
            # unread PCM even if the request changed during that read.
            await self.changed.wait_for(lambda: self.closed or self._has_room(len(data)))
            if self.closed:
                return
            self.buffer.append(data)
            self.changed.notify_all()

    async def _prime_live(self, start: int, end: int):
        """One short initial reserve for sender-paced live PCM, not a rate limit."""
        target = len(self.buffer.header) + self.byte_rate * LIVE_START_SECONDS
        if not self.live or start != 0 or self.high_water or end + 1 < target:
            return
        loop = asyncio.get_running_loop()
        began = loop.time()
        async with self.changed:
            try:
                await asyncio.wait_for(self.changed.wait_for(
                    lambda: self.closed or self.done or self.buffer.end >= target
                ), LIVE_START_TIMEOUT)
            except TimeoutError:
                pass  # do not indefinitely delay startup if the source is slow
        self.logger.debug("Frontier WAV live opening reserve for %s: %.2fs of audio after %.2fs",
                          self.player_id, (self.buffer.end - len(self.buffer.header)) / (self.byte_rate),
                          loop.time() - began)

    async def _produce(self):
        try:
            # One producer per URL and at most one source HTTP request per radio.
            # A prefetch GET for SetNext cannot start a second source concurrently.
            async with self.manager.locks.setdefault(self.player_id, asyncio.Lock()):
                if self.closed:
                    return
                async with self.manager.http_session.get(
                    self.upstream, allow_redirects=False, auto_decompress=False,
                    timeout=ClientTimeout(total=None, connect=10, sock_read=35),
                    headers={"Accept-Encoding": "identity"},
                ) as source:
                    if source.status != 200:
                        raise ValueError(f"MA PCM response status {source.status}")
                    # The internal endpoint requests raw PCM at exactly the
                    # bit depth advertised in the WAV header. Reject explicitly
                    # mismatched PCM formats and non-PCM responses.
                    if not (source.content_type.startswith("audio/")
                            and ("pcm" in source.content_type or f"s{self.bits}le" in source.content_type)):
                        raise ValueError(f"Unexpected MA PCM content type {source.content_type}")
                    depth = re.search(r"(?:bitrate|bit_depth)=([0-9]+)",
                                      source.headers.get("Content-Type", ""))
                    if depth is not None and int(depth.group(1)) != self.bits:
                        raise ValueError("MA PCM depth does not match Frontier WAV header")
                    while not self.closed:
                        if self.buffer.end < self.size:
                            await self._wait_for_room()
                        if self.closed:
                            break
                        loop = asyncio.get_running_loop()
                        read_started = loop.time()
                        data = await source.content.read(CHUNK)
                        self.max_source_wait = max(self.max_source_wait, loop.time() - read_started)
                        if not data:
                            break
                        remaining = self.size - self.buffer.end
                        if remaining <= 0:
                            self.logger.warning("Frontier WAV exceeded its declared duration for %s", self.player_id)
                            self.failed = True
                            break
                        await self._append(data[:remaining])
                        if len(data) > remaining:
                            self.logger.warning("Frontier WAV exceeded its declared duration for %s", self.player_id)
                            self.failed = True
                            break
                        if self.live and self.buffer.end == self.size:
                            self.logger.info("Frontier WAV live declaration reached its limit for %s", self.player_id)
                            break
                    if not self.closed and not self.live:
                        missing = self.size - self.buffer.end
                        # MA duration is metadata, not necessarily an exact sample count.
                        # Only compensate sub-second rounding at a natural EOF. A
                        # substantial shortfall is an error, not minutes of silence.
                        if 0 < missing <= self.byte_rate and not self.failed:
                            if (self.buffer.end - 44) % self.frame_bytes:
                                raise ValueError("Incomplete PCM sample frame")
                            self.logger.debug("Frontier WAV duration rounding: %d bytes", missing)
                            while missing:
                                await self._wait_for_room()
                                if self.closed:
                                    break
                                n = min(missing, CHUNK)
                                await self._append(bytes(n))
                                missing -= n
                        elif missing > 0:
                            self.failed = True
                            self.logger.warning("Frontier WAV source ended %d bytes early for %s", missing, self.player_id)
        except asyncio.CancelledError:
            raise
        except (ClientError, TimeoutError, ValueError, OSError) as exc:
            self.failed = True
            self.logger.warning("Frontier WAV source failed for %s: %s", self.player_id, type(exc).__name__)
        finally:
            async with self.changed:
                self.done = True
                self.changed.notify_all()

    async def _produce_segmented(self):
        """One upstream request across all Spotify WAV items.

        A successful Next cue is the only operation allowed to end an item.
        The source is not reopened and complete PCM frames are never discarded.
        Metadata events are not sample-accurate boundary markers.
        """
        target = self
        carry = b""
        try:
            async with self.manager.locks.setdefault(self.player_id, asyncio.Lock()):
                async with self.manager.http_session.get(
                    self.upstream, allow_redirects=False, auto_decompress=False,
                    timeout=ClientTimeout(total=None, connect=10, sock_read=35),
                    headers={"Accept-Encoding": "identity"},
                ) as source:
                    if source.status != 200 or not (
                        source.content_type.startswith("audio/")
                        and ("pcm" in source.content_type or f"s{self.bits}le" in source.content_type)
                    ):
                        raise ValueError("Unexpected Spotify PCM response")
                    depth = re.search(r"(?:bitrate|bit_depth)=([0-9]+)",
                                      source.headers.get("Content-Type", ""))
                    if depth is not None and int(depth.group(1)) != self.bits:
                        raise ValueError("Spotify PCM bit depth mismatch")
                    while not target.closed:
                        # Bound the wait for a cued renderer that never opens the next item.
                        await asyncio.wait_for(target._wait_for_room(), RECONNECT_SECONDS)
                        if target.closed:
                            break
                        data = await source.content.read(CHUNK)
                        if not data:
                            break
                        data = carry + data
                        aligned = len(data) // self.frame_bytes * self.frame_bytes
                        carry = data[aligned:]
                        data = data[:aligned]
                        if not data:
                            continue
                        # Do not place an empty cue before the first audio sample.
                        if (self.transition and target.high_water > 44
                                and target.buffer.end > 44):
                            next_relay = await self.transition(target)
                            if next_relay is not None:
                                # Keep the original upstream task alive even if the old
                                # item is discarded on confirmed TrackURI change.
                                next_relay.producer = asyncio.current_task()
                                async with target.changed:
                                    target.done = True
                                    target.changed.notify_all()
                                target = next_relay
                        if target.buffer.end + len(data) > target.size:
                            raise ValueError("Spotify WAV declaration exhausted")
                        await asyncio.wait_for(target._append(data), RECONNECT_SECONDS)
        except asyncio.CancelledError:
            raise
        except (ClientError, TimeoutError, ValueError, OSError) as exc:
            target.failed = True
            self.logger.warning("Frontier Spotify WAV source failed for %s: %s",
                                self.player_id, type(exc).__name__)
        finally:
            async with target.changed:
                target.done = True
                target.changed.notify_all()

    async def serve(self, request: web.Request):
        if self.closed:
            raise web.HTTPNotFound()
        if request.remote != self.ip:
            raise web.HTTPForbidden()
        if request.method not in ("GET", "HEAD"):
            raise web.HTTPMethodNotAllowed(request.method, ["GET", "HEAD"])
        try:
            status, start, end = byte_range(request.headers.get("Range"), self.size)
            if request.method == "GET" and (
                not self.buffer.available(start)
                or start > self.buffer.end
                or (self.done and start >= self.buffer.end)
            ):
                raise ValueError("Range unavailable in replay window")
        except ValueError:
            raise web.HTTPRequestRangeNotSatisfiable(headers={"Content-Range": f"bytes */{self.size}"}) from None
        headers = {
            "Content-Type": MIME, "Content-Length": str(end - start + 1),
            "Accept-Ranges": "bytes", "Cache-Control": "no-store",
            "transferMode.dlna.org": "Streaming",
        }
        if status == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{self.size}"
        if request.method == "HEAD":
            return web.Response(status=status, headers=headers)
        current = asyncio.current_task()
        if self.expiry:
            self.expiry.cancel()
            self.expiry = None
        prior = self.reader
        self.reader = current
        self.cursor = start
        # The newest GET supersedes a stranded previous socket, not the PCM source.
        if prior and prior is not current:
            prior.cancel()
        async with self.changed:
            self.changed.notify_all()
        if self.producer is None:
            self.producer = asyncio.create_task(
                self._produce_segmented() if self.transition else self._produce()
            )
        self.logger.debug("Frontier WAV GET for %s offset=%d replay=%s", self.player_id, start, start < self.high_water)
        resp = web.StreamResponse(status=status, headers=headers)
        pos = start
        loop = asyncio.get_running_loop()
        report_at = loop.time() + 15
        last_report_pos = start
        max_data_wait = max_write_wait = 0.0
        try:
            # Let the renderer see HTTP headers immediately; only live PCM
            # waits for a one-time reserve before the opening body burst.
            await resp.prepare(request)
            await self._prime_live(start, end)
            while pos <= end and not self.closed:
                waiting_since = loop.time()
                async with self.changed:
                    await self.changed.wait_for(lambda: self.closed or self.done or pos < self.buffer.end)
                    if self.closed:
                        break
                    data = self.buffer.read(pos, min(CHUNK, end - pos + 1))
                max_data_wait = max(max_data_wait, loop.time() - waiting_since)
                if not data:
                    break
                write_started = loop.time()
                await resp.write(data)
                max_write_wait = max(max_write_wait, loop.time() - write_started)
                pos += len(data)
                async with self.changed:
                    if self.reader is current:
                        self.cursor = pos
                        self.high_water = max(self.high_water, pos)
                        self.changed.notify_all()
                if loop.time() >= report_at:
                    self.logger.debug(
                        "Frontier WAV delivery %s: offset=%d delivered=%d queued_audio=%.2fs "
                        "source_read_max=%.3fs wait_pcm_max=%.3fs write_max=%.3fs",
                        self.player_id, pos, pos - last_report_pos,
                        max(0, self.buffer.end - pos) / (self.byte_rate),
                        self.max_source_wait, max_data_wait, max_write_wait,
                    )
                    report_at = loop.time() + 15
                    last_report_pos = pos
                    self.max_source_wait = max_data_wait = max_write_wait = 0.0
            if pos <= end:
                resp.force_close()
                if request.transport is not None:
                    request.transport.close()
            return resp
        except (ConnectionError, TimeoutError, ValueError):
            resp.force_close()
            return resp
        except asyncio.CancelledError:
            resp.force_close()
            if request.transport is not None:
                request.transport.close()
            raise
        finally:
            if self.reader is current:
                self.reader = None
                if not self.closed and not self.done:
                    self.expiry = asyncio.get_running_loop().call_later(RECONNECT_SECONDS, self._expire_reader)


class WavRelayManager:
    def __init__(self, streams, http_session, logger: logging.Logger):
        self.streams = streams
        self.http_session = http_session
        self.logger = logger
        self.sessions: dict[str, WavRelay] = {}
        self.locks: dict[str, asyncio.Lock] = {}

    def create(self, player_id, ip, upstream, rate, duration, bits: int = 24):
        if not upstream.startswith(self.streams.base_url + "/"):
            raise ValueError("Only MA-generated internal streams may be relayed")
        relay = WavRelay(self, player_id, ip, upstream, rate, duration, bits)
        self.sessions[relay.url] = relay
        return relay

    def get(self, url):
        return self.sessions.get(url)

    def discard(self, url):
        if relay := self.sessions.pop(url, None):
            relay.close()

    def discard_player(self, player_id):
        for url, relay in list(self.sessions.items()):
            if relay.player_id == player_id:
                self.discard(url)

    async def close(self):
        tasks = [relay.producer for relay in self.sessions.values() if relay.producer]
        for url in list(self.sessions):
            self.discard(url)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
