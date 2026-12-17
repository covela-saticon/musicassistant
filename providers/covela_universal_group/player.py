"""Covela-specific behavior; the official universal group remains unchanged."""
from __future__ import annotations

from dataclasses import replace
from copy import deepcopy
from time import time
from urllib.parse import urlparse
from aiohttp import web
from music_assistant.constants import DEFAULT_STREAM_HEADERS, DLNA_CONTENT_FEATURES_REALTIME
from music_assistant.helpers.audio import get_mime_type, get_bit_rate
from music_assistant_models.enums import ContentType, MediaType, PlaybackState, PlayerFeature
from music_assistant_models.media_items import AudioFormat
from music_assistant_models.errors import PlayerUnavailableError
from contextlib import suppress
from music_assistant_models.constants import PLAYER_CONTROL_NONE
from music_assistant.controllers.streams.audio_processing import get_media_session_id
from music_assistant.controllers.streams.constants import pacing_profile
from music_assistant.helpers.config_entries import PLAYBACK_TARGET_TYPES
from music_assistant.helpers.util import TaskManager
from music_assistant.models.player import PlayerMedia
from music_assistant.models.player_protocol import PlayableFormat
from music_assistant.providers.universal_group.constants import UGP_SAMPLE_RATE
from music_assistant.providers.universal_group.ugp_stream import UGPStream
from music_assistant.providers.frontier_silicon.output_policy import source_codec, source_details, supports_stream, group_member_codec

from music_assistant.providers.universal_group.player import UniversalGroupPlayer
from music_assistant.providers.frontier_silicon.metadata import resolve_playback_metadata
from music_assistant.providers.frontier_silicon.playback import frontier_provider


class CovelaUniversalGroupPlayer(UniversalGroupPlayer):
    """Forward the available display data without changing the shared stream."""

    _session_output = None

    @property
    def stops_on_pause(self):
        return True

    async def get_config_entries(self):
        entries = await super().get_config_entries()
        labels = {
            "ugp_note": "Covela-Gruppe: Die Ausgabe folgt den Einstellungen der Mitglieder. Frontier-Standard: Radio als MP3, verlustfreie Musik als FLAC 24 Bit.",
            "group_members": "Gruppenmitglieder",
            "dynamic_members": "Dynamische Gruppenmitglieder erlauben",
        }
        result = []
        for entry in entries:
            if entry.key in labels:
                entry = deepcopy(entry)
                entry.label = labels[entry.key]
            result.append(entry)
        return result

    @property
    def playable_formats(self):
        return [PlayableFormat(codec, (44100, 48000), (16, 24))
                for codec in (ContentType.WAV, ContentType.FLAC, ContentType.MP3, ContentType.AAC)]

    def _configured_members(self):
        return [self.mass.players.get_player(member_id) for member_id in self._attr_group_members]

    def _native_power_members(self):
        members = self._configured_members()
        if members and all(m is not None and m.power_control != PLAYER_CONTROL_NONE for m in members):
            return members
        return None

    @property
    def supported_features(self):
        features = super().supported_features
        if self._native_power_members():
            features.add(PlayerFeature.POWER)
        return features

    @property
    def powered(self):
        members = self._native_power_members()
        if members is None:
            return super().powered
        values = [m.powered for m in members]
        if False in values:
            return False
        return True if all(value is True for value in values) else None

    async def power(self, powered):
        members = self._native_power_members()
        if members is None:
            await super().power(powered)
            return
        if not powered:
            await self.stop()
        for member in members:
            if member.powered is powered:
                continue
            with suppress(PlayerUnavailableError):
                async with self.mass.players.get_group_and_player_lock(member.player_id):
                    await self.mass.players._handle_cmd_power(member.player_id, powered, skip_auto_play=True)
        self.update_state()

    def _choose_output(self, media):
        """One codec and rate per group session where every member supports it."""
        outputs = [m.resolve_output_protocol() for m in self.mass.players.iter_group_members(
            self._group_player, only_powered=True) if m.type in PLAYBACK_TARGET_TYPES]
        if not outputs or any(p is None for p in outputs):
            return None
        details = source_details(self.mass, media)
        preferred = source_codec(media.media_type, details, ContentType.FLAC)
        choices = {group_member_codec(p, media, details, preferred) for p in outputs}
        if len(choices) != 1:
            return None
        preferred = choices.pop()
        source_rate = details.audio_format.sample_rate if details else 44100
        # Keep a common format only when all members can honor their settings.
        for codec in (preferred,):
            if not all(supports_stream(p, codec) for p in outputs):
                continue
            common = set.intersection(*(set(p.get_supported_sample_rates(codec)) for p in outputs))
            if codec.is_lossless():
                # Prefer the highest common depth at the selected rate.
                rates = sorted({rate for rate, _ in common})
                if rates:
                    rate = max((r for r in rates if r <= source_rate), default=min(rates))
                    depth = max(bd for sr, bd in common if sr == rate)
                    return AudioFormat(content_type=codec, sample_rate=rate, bit_depth=depth, channels=2)
            else:
                rates = sorted({min(rate, 48000) for rate, _ in common if rate <= 48000})
                if rates:
                    rate = max((r for r in rates if r <= source_rate), default=min(rates))
                    return AudioFormat(content_type=codec, sample_rate=rate, bit_depth=16, channels=2)
        return None

    def get_session_output_format(self):
        return self._session_output, self._session_output is not None

    def get_shared_stream_url(self, media, protocol):
        default = super().get_shared_stream_url(media, protocol)
        if not default:
            return default
        output = self._session_output
        if frontier_provider(protocol) and self._attr_current_media:
            details = source_details(self.mass, self._attr_current_media)
            preferred = group_member_codec(protocol, self._attr_current_media, details, protocol.output_codec)
            if not output or output.content_type != preferred:
                if supports_stream(protocol, preferred):
                    return urlparse(default)._replace(path=f"/ugp/{self.protocol_id}.{preferred.value}").geturl()
                return default
        if not output or not supports_stream(protocol, output.content_type):
            return default
        pairs = protocol.get_supported_sample_rates(output.content_type)
        if not any(rate == output.sample_rate and (depth == output.bit_depth or
                   output.content_type != ContentType.FLAC) for rate, depth in pairs):
            return default
        return urlparse(default)._replace(path=f"/ugp/{self.protocol_id}.{output.content_type.value}").geturl()

    def _member_media(self, member):
        media = super()._member_media(member)
        if self._attr_current_media is None:
            return media
        snapshot = resolve_playback_metadata(self.mass, self._attr_current_media)
        return replace(
            media,
            title=snapshot.title or media.title,
            artist=snapshot.artist,
            album=snapshot.album,
            image_url=snapshot.image_url,
            duration=snapshot.duration,
            stream_duration=snapshot.stream_duration,
            custom_data={**(media.custom_data or {}), "ugp_gapless_initial": self._starting,
                         "ugp_queue_item_id": snapshot.queue_item_id},
        )

    async def play_media(self, media: PlayerMedia) -> None:
        """
        Handle PLAY MEDIA on given player.

        :param media: The media to play.
        :raises PlayerUnavailableError: When none of the members can play right now.
        """
        # a display or lighting member follows the playback of the group but cannot play it
        if not any(member.type in PLAYBACK_TARGET_TYPES for member in self._playable_members()):
            raise PlayerUnavailableError(
                f"None of the members of {self.display_name} can play right now",
                translation_key="no_member_can_play",
                translation_owner=self.translation_owner,
                translation_args=[self.display_name],
            )
        # form on play: cancel any pending idle-grace release, then capture the
        # configured members and free them of any conflicting prior allegiance.
        self._cancel_idle_grace_timer()
        await self._capture_members()

        if self.stream and not self.stream.done:
            # stop any existing stream first
            await self.stream.stop()

        # internal PCM pivot for the multiplexer: F32 at the rate of the group, which each
        # member's encoder converts to that member's own format
        self._session_output = self._choose_output(media)
        rate = self._session_output.sample_rate if self._session_output else UGP_SAMPLE_RATE
        pivot_format = AudioFormat(
            content_type=ContentType.PCM_F32LE, sample_rate=rate, bit_depth=32, channels=2,
        )
        audio_source = self.mass.streams.get_stream(media, pivot_format, self.protocol_id)
        self.stream = UGPStream(
            audio_source=audio_source,
            audio_format=pivot_format,
            base_pcm_format=pivot_format,
            queue_id=media.source_id,
            session_id=get_media_session_id(media),
            pacing=pacing_profile(media.media_type),
        )

        # set the state optimistically
        self._attr_current_media = deepcopy(media)
        self._attr_elapsed_time = 0
        self._attr_elapsed_time_last_updated = time() - 1
        self._attr_playback_state = PlaybackState.PLAYING
        # the group plays from here on, while its members get the stream and start it
        self._starting = True
        self.update_state()

        # forward to downstream play_media commands
        held_members: list[tuple[str, PlayerMedia]] = []
        try:
            async with TaskManager(self.mass) as tg:
                for member in self.mass.players.iter_group_members(
                    self._group_player, only_powered=True
                ):
                    member_media = self._member_media(member)
                    if self.mass.players.holds_player_lock(member.player_id):
                        # the command that plays the group holds this member (a play action
                        # on the member's own queue): a task of its own would wait for that
                        # lock
                        held_members.append((member.player_id, member_media))
                        continue
                    # Use internal handler to get protocol selection and avoid redirect
                    tg.create_task(self._play_media_on_member(member.player_id, member_media))
                for member_id, member_media in held_members:
                    try:
                        await self._play_media_on_member(member_id, member_media)
                    except Exception as err:  # noqa: BLE001 - see the comment below
                        # like a member played in a task of its own: one that fails does not
                        # stop the others
                        self.logger.warning(
                            "Could not play %s on member %s: %s",
                            self.display_name,
                            member_id,
                            err,
                        )
        finally:
            self._starting = False
            # the members have the stream now, however long that took them. They get the idle
            # grace to start playing it, and a start that none of them picks up is released.
            if self._members_playback_state(self._stream_members()) == PlaybackState.IDLE:
                self._schedule_idle_grace_timer()


    async def _serve_ugp_stream(self, request: web.Request) -> web.StreamResponse:
        """Serve the UGP (multi-client) flow stream audio to a player."""
        ugp_player_id = request.path.rsplit(".")[0].rsplit("/")[-1]
        # the codec comes from the url, the rest of the format from the member
        output_format_str = request.path.rsplit(".", 1)[-1]
        child_player_id = request.query.get("player_id")

        if not (ugp_player := self.provider.get_protocol(ugp_player_id)):
            raise web.HTTPNotFound(reason=f"Unknown UGP player: {ugp_player_id}")
        if not self.stream or self.stream.done:
            raise web.HTTPNotFound(body=f"There is no active UGP stream for {ugp_player_id}!")

        # ask the player that actually renders the audio
        # (the member's active protocol player when it outputs via a protocol);
        # child player_id may be stale/invalid, then the stream gets the format of the
        # group and no fixed content length is sent
        child_player = self.mass.players.get_player(child_player_id) if child_player_id else None
        output_protocol = child_player.resolve_output_protocol() if child_player else None
        output_format = await self.mass.streams.audio.get_output_format(
            output_format_str=output_format_str,
            player=output_protocol or self,
            content_sample_rate=self.stream.base_pcm_format.sample_rate,
            content_bit_depth=self.stream.base_pcm_format.bit_depth,
            media_type=MediaType.FLOW_STREAM,
        )
        common = self._session_output
        if (common is not None and output_format.content_type == common.content_type
                and output_protocol and supports_stream(output_protocol, common.content_type)
                and any(rate == common.sample_rate and (depth == common.bit_depth or
                        common.content_type != ContentType.FLAC)
                        for rate, depth in output_protocol.get_supported_sample_rates(common.content_type))):
            # Preserve the member's DSP/channel routing while fixing rate and depth.
            output_format = replace(output_format, sample_rate=common.sample_rate, bit_depth=common.bit_depth)
            output_format.bit_rate = get_bit_rate(output_format)
        headers = {
            **DEFAULT_STREAM_HEADERS,
            "contentFeatures.dlna.org": DLNA_CONTENT_FEATURES_REALTIME,
            "Content-Type": get_mime_type(output_format.output_format_str),
        }
        resp = web.StreamResponse(status=200, reason="OK", headers=headers)
        if output_protocol and output_protocol.requires_content_length:
            # some clients refuse to play unless they see a Content-Length header up front
            resp.content_length = 4294967296
        await resp.prepare(request)

        # return early if this is not a GET request
        if request.method != "GET":
            return resp

        self.logger.debug(
            "Start serving UGP flow audio stream for UGP-player %s to %s",
            ugp_player.display_name,
            child_player_id or request.remote,
        )

        # Generate filter params for the player specific DSP settings
        output_plan = None
        if output_protocol:
            output_plan = self.mass.streams.audio.get_player_output_plan(
                output_protocol.protocol_id,
                self.stream.input_format,
                output_format,
                queue_id=self.stream.queue_id,
                session_id=self.stream.session_id,
            )

        # the stream runs at real time: a member that joins late, or a live source the group
        # plays, has no audio ahead of it
        head_start = (
            output_protocol.live_stream_head_start(output_format.content_type)
            if output_protocol
            else 0
        )
        async for chunk in self.stream.get_stream(
            output_format,
            filter_params=output_plan.filter_params if output_plan else None,
            head_start_s=head_start,
            member=self._member_name(child_player_id),
        ):
            try:
                await resp.write(chunk)
            except (ConnectionError, ConnectionResetError):
                break

        return resp
