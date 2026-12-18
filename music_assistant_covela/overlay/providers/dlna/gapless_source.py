"""Experimental DLNA handoff for live sources and universal group members."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from copy import copy
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from aiohttp import web
from async_upnp_client.exceptions import UpnpError
from music_assistant_models.enums import ContentType, MediaType
from music_assistant_models.player import PlayerMedia

from music_assistant.constants import (
    CONF_HTTP_PROFILE,
    DEFAULT_STREAM_HEADERS,
    DLNA_CONTENT_FEATURES_REALTIME,
)
from music_assistant.controllers.players.constants import PlayerLockPurpose
from music_assistant.controllers.streams.constants import PacingProfile, output_pacing_args
from music_assistant.helpers.audio import calculate_content_length, pcm_container_bit_depth
from music_assistant.helpers.ffmpeg import get_ffmpeg_stream
from music_assistant.helpers.playback_metadata import display_title, resolve_playback_metadata
from music_assistant.helpers.upnp import create_didl_metadata
from music_assistant.models.plugin import PluginProvider

from .constants import (
    CONF_COMBINE_ARTIST_TITLE,
    CONF_EXPERIMENTAL_GAPLESS_PRECUE,
    CONF_EXPERIMENTAL_GAPLESS_SOURCE,
)

if TYPE_CHECKING:
    from music_assistant_models.media_items import AudioFormat
    from music_assistant_models.streamdetails import StreamDetails, StreamMetadata

    from music_assistant.controllers.players.audio_sources import AudioSourceSession
    from music_assistant.helpers.dsp import ComplexFilter

    from music_assistant.providers.universal_group.player import UniversalGroupPlayer
    from music_assistant.providers.universal_group.ugp_stream import UGPStream

    from .player import DLNAPlayer

# The upstream reader is paced by StreamsController. Keep only a small bounded
# amount of PCM in memory (normally 100 * 24 ms) during renderer handoffs.
QUEUE_CHUNKS = 100
# Only a small number of encoded chunks may be waiting for the renderer.
ENCODED_QUEUE_CHUNKS = 8
HANDOFF_TIMEOUT = 15
NEXT_READY_TIMEOUT = 0.75
GROUP_MIN_SEGMENT_SECONDS = 5
PRECUE_LEAD_SECONDS = 3


@dataclass(slots=True)
class _Segment:
    url: str
    media: PlayerMedia
    item_id: str
    source_track_uri: str | None = None
    precued: bool = False
    precue_attempted: bool = False
    confirmed: asyncio.Event = field(default_factory=asyncio.Event)
    discarded: bool = False
    queue: asyncio.Queue[bytes | None] = field(
        default_factory=lambda: asyncio.Queue(maxsize=QUEUE_CHUNKS)
    )
    encoded_queue: asyncio.Queue[bytes | None] = field(
        default_factory=lambda: asyncio.Queue(maxsize=ENCODED_QUEUE_CHUNKS)
    )
    encoder_task: asyncio.Task[None] | None = None
    encoded_ready: asyncio.Event = field(default_factory=asyncio.Event)
    encoding_failed: bool = False
    successor: _Segment | None = None
    requested: bool = False
    first_write_at: float | None = None
    finished: asyncio.Event = field(default_factory=asyncio.Event)


class GaplessAudioSource:
    """Keep one upstream audio source claim across successive HTTP FLAC streams."""

    def __init__(
        self,
        player: DLNAPlayer,
        media: PlayerMedia,
        session: AudioSourceSession | None,
        details: StreamDetails | None,
        pcm: AudioFormat,
        output: AudioFormat,
        filter_params: Sequence[str | ComplexFilter],
        *,
        group: UniversalGroupPlayer | None = None,
        group_stream: UGPStream | None = None,
    ) -> None:
        """Register a session-scoped route for the renderer."""
        self.player = player
        self.mass = player.mass
        self.media = media
        self.session = session
        self.details = details
        self.pcm = pcm
        self.output = output
        self.filter_params = filter_params
        self.group = group
        self.group_stream = group_stream
        self._group_positions: dict[str, int] = {}
        self.closed = False
        self.ready = asyncio.Event()
        self._producer: asyncio.Task[None] | None = None
        self._stage_task: asyncio.Task[bool] | None = None
        self._handlers: set[asyncio.Task] = set()
        self._segments: dict[str, _Segment] = {}
        self._prefix = f"/dlna_live/{uuid4().hex}/"
        self._remove_route = self.mass.streams.register_dynamic_route(
            f"{self._prefix}*", self._serve
        )
        metadata = self._source_metadata()
        initial = (
            self._source_media(metadata)
            if metadata is not None and metadata.title
            else resolve_playback_metadata(self.mass, media)
        )
        self.first = self._new_segment(
            replace(
                initial,
                queue_item_id=(media.custom_data or {}).get("ugp_queue_item_id")
                if group is not None and session is None else initial.queue_item_id,
            ),
            metadata.uri if metadata is not None and metadata.title else None,
        )
        if group is not None:
            self._group_positions[self.first.url] = 0
        self._last_group_media = self.first.media
        self._last_group_item_id = (media.custom_data or {}).get("ugp_queue_item_id")
        self._group_initial_item_seen = False
        self._staging_failed = False
        self._observed_metadata: tuple[
            str, str | None, str | None, str | None, str | None
        ] | None = None

    @classmethod
    async def create(
        cls, player: DLNAPlayer, media: PlayerMedia, normal_url: str
    ) -> GaplessAudioSource | None:
        """Set up the experiment for a direct source or opted-in group member."""
        if media.media_type == MediaType.FLOW_STREAM:
            # Only the group can grant a session-wide opt-in.
            if (media.custom_data or {}).get("ugp_gapless_initial") is not True:
                return None
            return await cls._create_group_member(player, media, normal_url)
        if (
            media.media_type != MediaType.AUDIO_SOURCE
            or not player.get_config_value(CONF_EXPERIMENTAL_GAPLESS_SOURCE, False)
            or not normal_url.endswith(".flac")
            or not media.source_id
            or not media.queue_session_id
            or media.source_id != (player.protocol_parent_id or player.player_id)
        ):
            return None
        session = player.mass.players.get_audio_source_session(media.source_id)
        owner = player.mass.players.get_player(media.source_id)
        if (
            session is None
            or session.playback_session_id != media.queue_session_id
            or owner is None
            or any(member != owner.player_id for member in owner.state.group_members)
        ):
            return None
        provider = player.mass.get_provider(session.provider_instance_id)
        if not isinstance(provider, PluginProvider) or provider.domain != "spotify_connect":
            return None
        try:
            details = session.streamdetails or await provider.get_stream_details(
                session.source_id, MediaType.AUDIO_SOURCE
            )
            streams = player.mass.streams
            pcm = await streams.audio.select_pcm_format(
                player=player, streamdetails=details, crossfade_enabled=False
            )
            output = await streams.audio.get_output_format(
                output_format_str="flac",
                player=player,
                content_sample_rate=pcm.sample_rate,
                content_bit_depth=pcm.bit_depth,
                media_type=MediaType.AUDIO_SOURCE,
            )
            if output.content_type != ContentType.FLAC or output.bit_depth != 24:
                return None
            params = streams.audio.get_player_output_plan(
                player_id=player.player_id,
                input_format=pcm,
                output_format=output,
                shared_player_ids=player.state.group_members,
                queue_id=session.player_id,
                session_id=session.playback_session_id,
            ).filter_params
            if player.mass.players.get_audio_source_session(media.source_id) is not session:
                return None
            return cls(player, media, session, details, pcm, output, params)
        except Exception:
            player.logger.exception("DLNA gapless source setup failed; using normal playback")
            return None

    @classmethod
    async def _create_group_member(
        cls, player: DLNAPlayer, media: PlayerMedia, normal_url: str
    ) -> GaplessAudioSource | None:
        """Use the existing group multiplexer, never open a second source claim."""
        from music_assistant.providers.universal_group.player import UniversalGroupPlayer

        # Only members started together qualify. Late joins keep normal group playback.
        custom = media.custom_data or {}
        group_id = custom.get("ugp_player_id")
        if (
            not group_id
            or custom.get("ugp_gapless_initial") is not True
            or group_id != media.source_id
        ):
            return None
        group = player.mass.players.get_player(group_id)
        member_id = player.protocol_parent_id or player.player_id
        if not isinstance(group, UniversalGroupPlayer) or member_id not in group.group_members:
            return None
        stream = group.stream
        if stream is None or stream.done or stream.session_id != media.queue_session_id:
            return None
        parts = urlsplit(normal_url)
        query = parse_qs(parts.query)
        if (
            parts.path != f"/ugp/{group_id}.flac"
            or query.get("player_id") != [member_id]
        ):
            return None
        output, _ = group.get_session_output_format()
        if output.content_type != ContentType.FLAC or output.bit_depth != 24:
            return None
        profile = player.get_config_value(
            CONF_HTTP_PROFILE, group.get_config_value(CONF_HTTP_PROFILE, "chunked")
        )
        if profile != "forced_content_length":
            return None
        session = player.mass.players.get_audio_source_session(group_id)
        if session is not None:
            provider = player.mass.get_provider(session.provider_instance_id)
            if (
                not isinstance(provider, PluginProvider)
                or provider.domain != "spotify_connect"
                or session.playback_session_id != stream.session_id
            ):
                return None
        elif (
            not stream.queue_id
            or not custom.get("ugp_queue_item_id")
            or not player.mass.player_queues.get(stream.queue_id)
        ):
            return None
        try:
            plan = player.mass.streams.audio.get_player_output_plan(
                member_id,
                stream.input_format,
                output,
                queue_id=stream.queue_id,
                session_id=stream.session_id,
            )
            if group.stream is not stream:
                return None
            return cls(
                player,
                media,
                session,
                None,
                stream.base_pcm_format,
                output,
                plan.filter_params,
                group=group,
                group_stream=stream,
            )
        except Exception:
            player.logger.exception("DLNA group handoff setup failed; using normal playback")
            return None

    def group_elapsed_time(self, uri: str, position: float) -> float:
        """Preserve the cumulative group clock across renderer segment changes."""
        return position + self._group_positions.get(uri, 0) / self.output.sample_rate

    def close(self) -> None:
        """Cancel the producer and consumers, forget routes and discard buffered PCM."""
        if self.closed:
            return
        self.closed = True
        self._remove_route()
        current = asyncio.current_task()
        segments = [self.first, *self._segments.values()]
        for task in [
            self._producer,
            self._stage_task,
            *self._handlers,
            *(segment.encoder_task for segment in segments),
        ]:
            if task is not None and task is not current and not task.done():
                task.cancel()
        for segment in segments:
            segment.confirmed.set()
            for queue in (segment.queue, segment.encoded_queue):
                while not queue.empty():
                    queue.get_nowait()
        self._segments.clear()

    def _new_segment(
        self,
        media: PlayerMedia,
        source_track_uri: str | None = None,
        *,
        precued: bool = False,
    ) -> _Segment:
        item_id = uuid4().hex
        path = f"{self._prefix}{item_id}.flac"
        segment = _Segment(
            f"{self.mass.streams.base_url}{path}",
            media,
            item_id,
            source_track_uri,
            precued=precued,
        )
        if not precued:
            segment.confirmed.set()
        self._segments[path] = segment
        return segment

    def observe_renderer(
        self,
        uri: str,
        title: str | None,
        artist: str | None,
        album: str | None,
        image_url: str | None = None,
    ) -> None:
        """Log metadata actually reported by the renderer during the experiment."""
        if not uri.startswith(f"{self.mass.streams.base_url}{self._prefix}"):
            return
        observed = (uri, title, artist, album, image_url)
        if observed != self._observed_metadata:
            self._observed_metadata = observed
            self.player.logger.debug(
                "DLNA gapless renderer metadata: uri=%s title=%r, artist=%r, album=%r, cover=%s",
                uri,
                title,
                artist,
                album,
                bool(image_url),
            )

    def _active(self) -> bool:
        if self.closed:
            return False
        if self.group is not None:
            return (
                self.group.stream is self.group_stream
                and (self.session is None or self.mass.players.get_audio_source_session(
                    self.group.player_id
                ) is self.session)
                and (self.player.protocol_parent_id or self.player.player_id)
                in self.group.group_members
            )
        return (
            self.session is not None
            and self.mass.players.get_audio_source_session(self.session.player_id) is self.session
        )

    def _source_metadata(self) -> StreamMetadata | None:
        if self.session is None:
            return None
        if self.session.stream_metadata is not None:
            return self.session.stream_metadata
        provider = self.mass.get_provider(self.session.provider_instance_id)
        if isinstance(provider, PluginProvider):
            return provider.get_cached_audio_source_metadata(self.session.source_id)
        return None

    def _source_media(self, metadata: StreamMetadata) -> PlayerMedia:
        return replace(
            self.media,
            title=metadata.title,
            artist=metadata.artist,
            album=metadata.album,
            image_url=metadata.image_url,
            duration=metadata.duration,
            elapsed_time=metadata.elapsed_time,
            elapsed_time_last_updated=metadata.elapsed_time_last_updated,
            stream_duration=self._remaining_duration(metadata),
        )

    def _metadata(self) -> tuple[PlayerMedia, str | None] | None:
        if self.group is not None and self.session is None:
            current = self.group.state.current_media
            if (
                current is not None
                and current.title
                and self.group_stream is not None
                and current.source_id == self.group_stream.queue_id
                and current.queue_item_id
            ):
                # Queue state adds a version suffix (e.g. Radio Edit) to its title.
                # That is not a new audio item. Do not cut the brand-new renderer
                # stream when its displayed metadata disagrees with that snapshot.
                if current.queue_item_id == self._last_group_item_id:
                    self._group_initial_item_seen = True
                    return self._last_group_media, None
                if not self._group_initial_item_seen:
                    return self._last_group_media, None
                self._last_group_item_id = current.queue_item_id
                remaining = (
                    max(0, int(current.duration - (current.elapsed_time or 0)))
                    if current.duration else None
                )
                self._last_group_media = replace(
                    self.media,
                    title=current.title,
                    artist=current.artist,
                    album=current.album,
                    image_url=current.image_url,
                    queue_item_id=current.queue_item_id,
                    duration=current.duration,
                    elapsed_time=current.elapsed_time,
                    elapsed_time_last_updated=current.elapsed_time_last_updated,
                    stream_duration=remaining or None,
                )
            return self._last_group_media, None
        metadata = self._source_metadata()
        if metadata is None or not metadata.title:
            return None
        return self._source_media(metadata), metadata.uri

    @staticmethod
    def _remaining_duration(metadata: StreamMetadata | None) -> int | None:
        """Return the known remaining track duration when the source reports it."""
        if metadata is None or not metadata.duration:
            return None
        remaining = int(metadata.duration - max(0, metadata.elapsed_time or 0))
        return remaining if remaining > 0 else None

    def _flac_tags(self, media: PlayerMedia) -> list[str]:
        """Pass the same display metadata as DIDL into the FLAC comment block."""
        args: list[str] = []
        combine = self.player.get_config_value(CONF_COMBINE_ARTIST_TITLE, False)
        for key, value in (
            ("title", display_title(media, combine)),
            ("artist", media.artist),
            ("album", media.album),
        ):
            if value:
                args.extend(("-metadata", f"{key}={value.replace(chr(0), '')}"))
        return args

    @staticmethod
    def _identity(media: PlayerMedia) -> tuple[str | None, str | None, str | None]:
        return media.title, media.artist, media.album

    def _track_changed(
        self, segment: _Segment, metadata: PlayerMedia, source_track_uri: str | None
    ) -> bool:
        if self.group is not None and self.session is None:
            return (
                metadata.queue_item_id is not None
                and metadata.queue_item_id != segment.media.queue_item_id
            )
        # Spotify can play different tracks with identical display fields. Conversely,
        # a correction to those fields must not cut an already playing track.
        if segment.source_track_uri:
            return bool(source_track_uri and source_track_uri != segment.source_track_uri)
        changed = self._identity(metadata) != self._identity(segment.media)
        if not changed and source_track_uri:
            segment.source_track_uri = source_track_uri
        return changed

    def _precue_metadata(self, segment: _Segment) -> StreamMetadata | None:
        """Get the next known Spotify track shortly before its predicted boundary."""
        if (
            self.session is None
            or segment.precue_attempted
            or not segment.source_track_uri
            or not (
                (self.media.custom_data or {}).get("ugp_gapless_precue") is True
                if self.group is not None
                else self.player.get_config_value(CONF_EXPERIMENTAL_GAPLESS_PRECUE, False)
            )
        ):
            return None
        from music_assistant.providers.spotify_connect.provider import SpotifyConnectProvider

        provider = self.mass.get_provider(self.session.provider_instance_id)
        if not isinstance(provider, SpotifyConnectProvider):
            return None
        upcoming = provider.get_cached_next_track_metadata(
            self.session.source_id, segment.source_track_uri
        )
        current = self._source_metadata()
        if (
            upcoming is None
            or not upcoming.uri
            or upcoming.uri == segment.source_track_uri
            or not upcoming.title
            or not upcoming.artist
            or not upcoming.album
            or not upcoming.image_url
            or current is None
            or current.uri != segment.source_track_uri
            or not current.duration
            or current.elapsed_time is None
            or not current.elapsed_time_last_updated
        ):
            return None
        elapsed = current.elapsed_time + max(0, time.time() - current.elapsed_time_last_updated)
        remaining = current.duration - elapsed
        if not 0 < remaining <= PRECUE_LEAD_SECONDS:
            return None
        # The candidate is never used for PCM until the backend actually reports
        # its track URI. No speculative track audio is pulled from Spotify.
        return upcoming

    def _confirm_precue(self, current: _Segment, candidate: _Segment) -> bool | None:
        """Confirm the pre-cued target against the real source transition."""
        actual = self._metadata()
        if actual is None or not self._track_changed(current, *actual):
            return None
        if actual[1] != candidate.source_track_uri:
            return False
        candidate.media = actual[0]
        candidate.confirmed.set()
        return True

    def _discard_segment(self, segment: _Segment) -> None:
        segment.discarded = True
        segment.confirmed.set()
        self._segments.pop(segment.url.removeprefix(self.mass.streams.base_url), None)

    async def _stage_next(self, current: _Segment, next_segment: _Segment) -> bool:
        await self.ready.wait()
        lock_id = self.player.protocol_parent_id or self.player.player_id
        async with self.mass.players.get_player_lock(lock_id, PlayerLockPurpose.PLAYBACK):
            device = self.player.device
            if not self._active() or not device or device.current_track_uri != current.url:
                return False
            # A running group uses its frozen session policy; a settings change
            # takes effect on the next group start, not on just one renderer.
            if self.group is None and not self.player.get_config_value(
                CONF_EXPERIMENTAL_GAPLESS_SOURCE, False
            ):
                self._staging_failed = True
                return False
            combine = self.player.get_config_value(CONF_COMBINE_ARTIST_TITLE, False)
            metadata = next_segment.media
            didl = create_didl_metadata(
                metadata,
                next_segment.url,
                combine_artist=combine,
                include_stream_metadata=True,
                unicode_text=True,
                live_track_id=next_segment.item_id,
            )
            title = display_title(metadata, combine) or next_segment.url
            try:
                async with asyncio.timeout(HANDOFF_TIMEOUT):
                    await device.async_set_next_transport_uri(next_segment.url, title, didl)
            except (UpnpError, TimeoutError, OSError):
                if not next_segment.precued:
                    self._staging_failed = True
                self.player.logger.warning(
                    "DLNA gapless source: SetNext failed; keeping current stream", exc_info=True
                )
                return False
            self.player.logger.info(
                "DLNA gapless source: prepared next title %r artist=%r album=%r cover=%s "
                "duration=%s remaining=%s position=%s",
                title,
                metadata.artist,
                metadata.album,
                bool(metadata.image_url),
                metadata.duration,
                metadata.stream_duration,
                metadata.elapsed_time,
            )
            return True

    async def _put(self, segment: _Segment, chunk: bytes | None) -> None:
        async with asyncio.timeout(HANDOFF_TIMEOUT):
            await segment.queue.put(chunk)

    async def _produce(self) -> None:
        segment = self.first
        last_check = 0.0
        successor: _Segment | None = None
        frame_bytes = self.pcm.channels * (pcm_container_bit_depth(self.pcm.bit_depth) // 8)
        tail = b""
        frames = 0
        try:
            # One PCM generator/Spotify claim survives every downstream FLAC EOF.
            if self.group_stream is not None:
                source = self.group_stream.subscribe_raw()
            else:
                assert self.session is not None
                source = self.mass.streams.get_stream(
                    self.media, self.pcm, self.session.player_id
                )
            async with aclosing(source):
                async for chunk in source:
                    if not self._active():
                        return
                    # Source chunks are time-based, not necessarily aligned to a
                    # complete interleaved PCM frame. An encoder must never end or
                    # start between channel samples (e.g. 8467 bytes for s32le stereo).
                    data = tail + chunk
                    size = len(data) - len(data) % frame_bytes
                    chunk, tail = data[:size], data[size:]
                    if not chunk:
                        continue
                    now = time.monotonic()
                    # Keep feeding the current encoder during the SOAP round trip.
                    # A pre-cued URI is committed only at the actual metadata boundary.
                    if successor is not None and self._stage_task and self._stage_task.done():
                        try:
                            staged = self._stage_task.result()
                        except Exception:
                            if not successor.precued:
                                self._staging_failed = True
                            self.player.logger.exception("DLNA next URI preparation failed")
                            staged = False
                        waiting = False
                        if staged and successor.precued:
                            confirmed = self._confirm_precue(segment, successor)
                            if confirmed is None:
                                waiting = True
                            elif not confirmed:
                                # Skip/reorder: replace speculative NextURI with the
                                # actually playing track using the normal handoff.
                                self.player.logger.debug(
                                    "DLNA pre-cue superseded by a different track"
                                )
                                staged = False
                                last_check = 0.0
                            else:
                                self.player.logger.debug(
                                    "DLNA pre-cue confirmed for %r", successor.media.title
                                )
                        if not waiting:
                            if staged:
                                segment.successor = successor
                                if self.group is not None:
                                    self._group_positions[successor.url] = frames
                                self._start_encoder(successor)
                                await self._put(segment, None)
                                segment = successor
                            else:
                                self._discard_segment(successor)
                            successor = None
                            self._stage_task = None
                    if (
                        successor is None
                        and self.ready.is_set()
                        and not self._staging_failed
                        and now - last_check >= 0.25
                    ):
                        last_check = now
                        snapshot = self._metadata()
                        group_ready = self.group is None or (
                            segment.first_write_at is not None
                            and now - segment.first_write_at >= GROUP_MIN_SEGMENT_SECONDS
                        )
                        if group_ready and snapshot is not None:
                            metadata, source_track_uri = snapshot
                            if self._track_changed(segment, metadata, source_track_uri):
                                successor = self._new_segment(metadata, source_track_uri)
                                self._stage_task = asyncio.create_task(
                                    self._stage_next(segment, successor)
                                )
                            elif upcoming := self._precue_metadata(segment):
                                segment.precue_attempted = True
                                successor = self._new_segment(
                                    self._source_media(upcoming), upcoming.uri, precued=True
                                )
                                self._stage_task = asyncio.create_task(
                                    self._stage_next(segment, successor)
                                )
                                self.player.logger.debug(
                                    "DLNA pre-cue: registering %r before track change",
                                    successor.media.title,
                                )
                    await self._put(segment, chunk)
                    frames += len(chunk) // frame_bytes
                if self._stage_task and not self._stage_task.done():
                    self._stage_task.cancel()
                if successor is not None:
                    self._discard_segment(successor)
                if tail:
                    self.player.logger.debug(
                        "DLNA gapless source: discarded %s trailing incomplete PCM bytes",
                        len(tail),
                    )
                await self._put(segment, None)
                async with asyncio.timeout(HANDOFF_TIMEOUT):
                    await segment.finished.wait()
        except asyncio.CancelledError:
            raise
        except Exception:
            self.player.logger.exception("DLNA gapless source stopped unexpectedly")
        finally:
            self.close()

    async def _segment_pcm(self, segment: _Segment) -> AsyncGenerator[bytes]:
        while self._active():
            chunk = await segment.queue.get()
            if chunk is None:
                return
            yield chunk

    def _start_encoder(self, segment: _Segment) -> None:
        """Start the one encoder for this segment, even before its HTTP GET."""
        if segment.encoder_task is None:
            segment.encoder_task = asyncio.create_task(self._encode(segment))

    async def _encode(self, segment: _Segment) -> None:
        started = time.monotonic()
        try:
            encoded = get_ffmpeg_stream(
                audio_input=self._segment_pcm(segment),
                input_format=copy(self.pcm),
                output_format=copy(self.output),
                filter_params=self.filter_params,
                # The shared group runner can deliver a ten-second burst. Cap the
                # per-renderer readrate too, as in the tested direct DLNA stream.
                extra_input_args=output_pacing_args(PacingProfile.LOW_LATENCY),
                extra_output_args=self._flac_tags(segment.media),
            )
            async with aclosing(encoded):
                async for chunk in encoded:
                    async with asyncio.timeout(HANDOFF_TIMEOUT):
                        await segment.encoded_queue.put(chunk)
                    if not segment.encoded_ready.is_set():
                        segment.encoded_ready.set()
                        self.player.logger.debug(
                            "DLNA gapless source: encoder ready for %r after %.3fs",
                            segment.media.title,
                            time.monotonic() - started,
                        )
            async with asyncio.timeout(HANDOFF_TIMEOUT):
                await segment.encoded_queue.put(None)
        except asyncio.CancelledError:
            raise
        except Exception:
            segment.encoding_failed = True
            self.player.logger.exception("DLNA FLAC encoder failed for %r", segment.media.title)
            self.close()
        finally:
            segment.encoded_ready.set()

    def _create_response(self) -> web.StreamResponse:
        """Use the same configured HTTP profile for HEAD and GET."""
        response = web.StreamResponse(
            headers={
                **DEFAULT_STREAM_HEADERS,
                "Content-Type": "audio/flac",
                "contentFeatures.dlna.org": DLNA_CONTENT_FEATURES_REALTIME,
            }
        )
        fallback = (
            self.group.get_config_value(CONF_HTTP_PROFILE, "chunked") if self.group else "default"
        )
        profile = self.player.get_config_value(CONF_HTTP_PROFILE, fallback)
        if profile == "forced_content_length":
            # Use the normal live-stream compatibility length. It is not the
            # actual encoded size; each segment must close the HTTP connection
            # at EOF so the tested renderer can advance to its staged URI.
            response.content_length = calculate_content_length(self.output, 12 * 3600)
            response.force_close()
        elif profile == "chunked":
            response.enable_chunked_encoding()
        return response

    async def _serve(self, request: web.Request) -> web.StreamResponse:
        segment = self._segments.get(request.path)
        if segment is None or not self._active():
            raise web.HTTPNotFound()
        if request.method not in ("GET", "HEAD"):
            raise web.HTTPMethodNotAllowed(request.method, ["GET", "HEAD"])
        response = self._create_response()
        if request.method == "HEAD":
            await response.prepare(request)
            return response
        if segment.precued and not segment.confirmed.is_set():
            self.player.logger.debug("DLNA pre-cue: early GET for %r", segment.media.title)
            try:
                async with asyncio.timeout(HANDOFF_TIMEOUT):
                    await segment.confirmed.wait()
            except TimeoutError as err:
                raise web.HTTPServiceUnavailable(reason="Next track not confirmed") from err
        if segment.discarded or not self._active():
            raise web.HTTPNotFound()
        # A second reader of a live segment would steal samples from the first.
        if segment.requested:
            raise web.HTTPConflict(reason="Live segment already requested")
        if self._producer is None and segment is not self.first:
            raise web.HTTPNotFound()
        segment.requested = True
        task = asyncio.current_task()
        if task:
            self._handlers.add(task)
        completed = False
        try:
            await response.prepare(request)
            self.player.logger.debug(
                "DLNA gapless source: GET %r (duration=%s, content_length=%s, chunked=%s)",
                segment.media.title,
                segment.media.stream_duration,
                response.content_length,
                response.chunked,
            )
            if self._producer is None:
                # The first GET is the point at which the source becomes live;
                # a HEAD probe must not claim or start upstream playback.
                if (
                    self.group_stream is None and self.session is not None
                    and self.details is not None and self.session.streamdetails is None
                ):
                    self.session.attach_streamdetails(self.details)
                self._producer = asyncio.create_task(self._produce())
            started = time.monotonic()
            self._start_encoder(segment)
            sent = 0
            max_gap = 0.0
            last_write = started
            while self._active():
                chunk = await segment.encoded_queue.get()
                if chunk is None:
                    break
                now = time.monotonic()
                max_gap = max(max_gap, now - last_write)
                if sent == 0:
                    segment.first_write_at = now
                    self.player.logger.debug(
                        "DLNA gapless source: first bytes for %r after %.3fs",
                        segment.media.title,
                        now - started,
                    )
                await response.write(chunk)
                sent += len(chunk)
                last_write = now
            if segment.encoding_failed or not self._active():
                return response
            if segment.successor is not None:
                # The next GET normally follows EOF. Give its already-running
                # encoder a short head start, but never block indefinitely.
                try:
                    async with asyncio.timeout(NEXT_READY_TIMEOUT):
                        await segment.successor.encoded_ready.wait()
                except TimeoutError:
                    self.player.logger.debug("DLNA gapless source: next encoder still warming up")
            await response.write_eof()
            elapsed = max(time.monotonic() - started, 0.001)
            self.player.logger.debug(
                "DLNA gapless source: sent %s bytes in %.2fs (%.0f kbit/s), "
                "max interval %.3fs",
                sent,
                elapsed,
                sent * 8 / elapsed / 1000,
                max_gap,
            )
            self.player.logger.debug("DLNA gapless source: EOF %r", segment.media.title)
            completed = True
            return response
        except (BrokenPipeError, ConnectionResetError, ConnectionError):
            self.player.logger.debug(
                "DLNA gapless source: renderer disconnected during %r", segment.media.title
            )
            return response
        finally:
            segment.finished.set()
            if task:
                self._handlers.discard(task)
            if not completed:
                # Close before removing the failed segment, so its encoder task
                # is included in session cancellation.
                self.close()
            else:
                self._segments.pop(request.path, None)
