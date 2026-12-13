"""Covela universal group: reuse Stable UGP with a dynamically anchored FLAC format."""

from __future__ import annotations

from copy import deepcopy
from time import time
from typing import TYPE_CHECKING
from urllib.parse import urlencode
from uuid import uuid4

from aiohttp import HttpVersion11, web
from music_assistant_models.enums import ContentType, MediaType, PlaybackState
from music_assistant_models.media_items import AudioFormat

from music_assistant.constants import (
    CONF_ENTRY_FLOW_MODE_SAMPLE_RATE,
    CONF_HTTP_PROFILE,
    DEFAULT_STREAM_HEADERS,
    DLNA_CONTENT_FEATURES_REALTIME,
    FLOW_MODE_SAMPLE_RATE_BIT_PERFECT,
)
from music_assistant.controllers.streams.audio_processing import get_media_session_id
from music_assistant.helpers.audio import get_mime_type
from music_assistant.helpers.util import TaskManager
from music_assistant.models.player import PlayerMedia
from music_assistant.providers.universal_group.constants import CONF_UGP_OUTPUT_FORMAT
from music_assistant.providers.universal_group.player import UniversalGroupPlayer
from music_assistant.providers.universal_group.ugp_stream import UGPStream

if TYPE_CHECKING:
    from music_assistant_models.config_entries import ConfigEntry


class CovelaUniversalPlayer(UniversalGroupPlayer):
    """One common format for the whole group, always 24-bit FLAC."""

    _stream_token: str = ""

    @property
    def supported_sample_rates(self) -> list[tuple[int, int]]:
        """Declare exactly the two allowed group output formats."""
        return [(44100, 24), (48000, 24)]

    async def get_config_entries(self) -> list[ConfigEntry]:
        """Use the native group config, but enforce rate-following instead of a fixed format."""
        entries = [
            entry
            for entry in await super().get_config_entries()
            if entry.key != CONF_UGP_OUTPUT_FORMAT
        ]
        rate_entry = deepcopy(CONF_ENTRY_FLOW_MODE_SAMPLE_RATE)
        rate_entry.default_value = FLOW_MODE_SAMPLE_RATE_BIT_PERFECT
        rate_entry.depends_on = None
        rate_entry.hidden = True
        entries.append(rate_entry)
        return entries

    @property
    def is_active_session(self) -> bool:
        """Keep members captured while the physical players drain the finished flow."""
        return self.stream is not None or self._idle_grace_task is not None

    async def stop(self) -> None:
        """Release the group even when its upstream flow already ended."""
        await super().stop()
        self.stream = None
        self._cancel_idle_grace_timer()
        self.update_state()

    async def play_media(self, media: PlayerMedia) -> None:
        """Start one shared flow at the starting track's supported sample rate."""
        # form on play: cancel any pending idle-grace release, then capture the
        # configured members and free them of any conflicting prior allegiance.
        self._cancel_idle_grace_timer()
        await self._capture_members()

        if self.stream and not self.stream.done:
            # stop any existing stream first
            await self.stream.stop()

        start_item = (
            self.mass.player_queues.get_item(media.source_id, media.queue_item_id)
            if media.source_id and media.queue_item_id
            else None
        )
        queue = self.mass.player_queues.get(media.source_id) if media.source_id else None
        selected = await self.mass.streams.audio.select_flow_pcm_format(
            self,
            start_streamdetails=start_item.streamdetails if start_item else None,
            crossfade_enabled=bool(queue and queue.crossfade_enabled),
            fallback_sample_rate=44100,
        )
        # Use Stable's existing flow selector/restart logic. Keep the original UGP
        # F32 pivot and only change its sample rate; encoding is always FLAC 24-bit.
        pivot_format = AudioFormat(
            content_type=ContentType.PCM_F32LE,
            sample_rate=44100 if selected.sample_rate <= 44100 else 48000,
            bit_depth=32,
            channels=2,
        )
        self._stream_token = uuid4().hex
        self.logger.info("Covela group output: FLAC %s Hz / 24-bit", pivot_format.sample_rate)
        audio_source = self.mass.streams.get_stream(media, pivot_format, self.player_id)
        self.stream = UGPStream(
            audio_source=audio_source,
            audio_format=pivot_format,
            base_pcm_format=pivot_format,
            queue_id=media.source_id,
            session_id=get_media_session_id(media),
        )
        base_url = f"{self.mass.streams.base_url}/ugp/{self.player_id}.flac"

        # set the state optimistically
        self._attr_current_media = deepcopy(media)
        self._attr_elapsed_time = 0
        self._attr_elapsed_time_last_updated = time() - 1
        self._attr_playback_state = PlaybackState.PLAYING
        self.update_state()

        # forward to downstream play_media commands
        async with TaskManager(self.mass) as tg:
            for member in self.mass.players.iter_group_members(self, only_powered=True):
                # Use internal handler to get protocol selection and avoid redirect
                tg.create_task(
                    self._play_media_on_member(
                        member.player_id,
                        PlayerMedia(
                            uri=f"{base_url}?player_id={member.player_id}",
                            media_type=MediaType.FLOW_STREAM,
                            title=self.display_name,
                            source_id=self.player_id,
                            queue_session_id=self.stream.session_id,
                            custom_data={
                                "ugp_player_id": self.player_id,
                            },
                        ),
                    )
                )

    async def _play_media_on_member(self, player_id: str, media: PlayerMedia) -> None:
        """Use the same session and FLAC format for initial and dynamic members."""
        query = urlencode({"player_id": player_id, "session": self._stream_token})
        media.uri = f"{self.mass.streams.base_url}/ugp/{self.player_id}.flac?{query}"
        await super()._play_media_on_member(player_id, media)

    def _set_attributes(self) -> None:
        """Keep the group playing until every captured member has drained the flow."""
        previous_state = self._attr_playback_state
        members = list(self.mass.players.iter_group_members(self, active_only=True))
        member = next(
            (
                item
                for item in members
                if item.state.playback_state in (PlaybackState.PLAYING, PlaybackState.PAUSED)
            ),
            members[0] if members else None,
        )
        self._attr_playback_state = member.state.playback_state if member else PlaybackState.IDLE
        if (
            member is not None
            and member.state.elapsed_time is not None
            and member.state.elapsed_time_last_updated is not None
        ):
            self._attr_elapsed_time = member.state.elapsed_time
            self._attr_elapsed_time_last_updated = member.state.elapsed_time_last_updated
        if self._attr_playback_state in (PlaybackState.PLAYING, PlaybackState.PAUSED):
            self._cancel_idle_grace_timer()
        elif (
            previous_state in (PlaybackState.PLAYING, PlaybackState.PAUSED)
            and self.stream is not None
            and self._attr_powered is not True
        ):
            self._schedule_idle_grace_timer()
        self.update_state()

    async def _idle_grace_runner(self) -> None:
        """Release the completed session after Stable's grace interval."""
        stream = self.stream
        await super()._idle_grace_runner()
        if (
            stream is not None
            and self.stream is stream
            and stream.done
            and self._idle_grace_task is None
            and self._attr_powered is not True
            and self._attr_playback_state == PlaybackState.IDLE
        ):
            self.stream = None
            self.update_state()

    async def _serve_ugp_stream(self, request: web.Request) -> web.StreamResponse:
        """Serve the UGP (multi-client) flow stream audio to a player."""
        # Bind each request to its own session. A late reconnect must not
        # accidentally subscribe to the next track's different-rate stream.
        stream = self.stream
        if stream is None or stream.done or request.query.get("session") != self._stream_token:
            raise web.HTTPNotFound(reason="No matching active Covela group stream")
        child_player_id = request.query.get("player_id")
        output_format = AudioFormat(
            content_type=ContentType.FLAC,
            sample_rate=stream.base_pcm_format.sample_rate,
            bit_depth=24,
            channels=2,
        )
        output_format_str = "flac"
        headers = {
            **DEFAULT_STREAM_HEADERS,
            "contentFeatures.dlna.org": DLNA_CONTENT_FEATURES_REALTIME,
            "Content-Type": get_mime_type(output_format_str),
        }
        resp = web.StreamResponse(status=200, reason="OK", headers=headers)
        http_profile = self.get_config_value(CONF_HTTP_PROFILE, "chunked")
        # prefer the configuration of the player that actually renders the audio
        # (the member's active protocol player when it outputs via a protocol);
        # child player_id may be stale/invalid, then fall back to the group profile
        if child_player_id and (child_player := self.mass.players.get_player(child_player_id)):
            http_profile = child_player.get_output_config_value(CONF_HTTP_PROFILE, http_profile)
        if http_profile == "chunked" and request.version < HttpVersion11:
            # chunked encoding is not allowed on HTTP/1.0; fall back to
            # connection-close streaming to avoid raising in resp.prepare()
            self.logger.debug(
                "Disabling chunked encoding for UGP stream to HTTP/1.0 client %s",
                child_player_id or request.remote,
            )
            http_profile = "no_content_length"
        if http_profile == "forced_content_length":
            # some clients (notably older Chromecast firmware) refuse to play unless
            # they see a Content-Length header up front
            resp.content_length = 4294967296
        elif http_profile == "chunked":
            resp.enable_chunked_encoding()
        await resp.prepare(request)

        # return early if this is not a GET request
        if request.method != "GET" or stream is not self.stream:
            return resp

        self.logger.debug(
            "Start serving UGP flow audio stream for UGP-player %s to %s",
            self.display_name,
            child_player_id or request.remote,
        )

        # Generate filter params for the player specific DSP settings
        output_plan = None
        if child_player_id:
            output_plan = self.mass.streams.audio.get_player_output_plan(
                child_player_id,
                stream.input_format,
                output_format,
                queue_id=stream.queue_id,
                session_id=stream.session_id,
            )

        async for chunk in stream.get_stream(
            output_format,
            filter_params=output_plan.filter_params if output_plan else None,
        ):
            try:
                await resp.write(chunk)
            except ConnectionError, ConnectionResetError:
                break

        return resp
