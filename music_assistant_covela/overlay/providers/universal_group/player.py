"""Group Player implementation."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import replace
from time import time
from typing import TYPE_CHECKING, cast
from uuid import uuid4

from aiohttp import HttpVersion11, web
from music_assistant_models.config_entries import ConfigEntry, ConfigValueOption
from music_assistant_models.constants import (
    PLAYER_CONTROL_FAKE,
    PLAYER_CONTROL_NATIVE,
    PLAYER_CONTROL_NONE,
)
from music_assistant_models.enums import (
    ConfigEntryType,
    ContentType,
    MediaType,
    PlaybackState,
    PlayerFeature,
    PlayerType,
)
from music_assistant_models.errors import PlayerCommandFailed, UnsupportedFeaturedException
from music_assistant_models.media_items import AudioFormat
from propcache import under_cached_property as cached_property

from music_assistant.constants import (
    CONF_DYNAMIC_GROUP_MEMBERS,
    CONF_ENTRY_HTTP_PROFILE_DEFAULT_1,
    CONF_FLOW_MODE_SAMPLE_RATE,
    CONF_GROUP_MEMBERS,
    CONF_HTTP_PROFILE,
    CONF_POWER_CONTROL,
    DEFAULT_STREAM_HEADERS,
    DLNA_CONTENT_FEATURES_REALTIME,
    FLOW_MODE_SAMPLE_RATE_BIT_PERFECT,
)
from music_assistant.controllers.players.constants import PlayerLockPurpose
from music_assistant.controllers.streams.audio_processing import get_media_session_id
from music_assistant.controllers.streams.output_policy import get_output_policy, get_source_format
from music_assistant.helpers.audio import get_mime_type
from music_assistant.helpers.playback_metadata import resolve_playback_metadata
from music_assistant.helpers.util import TaskManager
from music_assistant.models.player import DeviceInfo, Player, PlayerMedia
from music_assistant.providers.dlna.constants import (
    CONF_EXPERIMENTAL_GAPLESS_GROUP,
    CONF_EXPERIMENTAL_GAPLESS_PRECUE,
    CONF_EXPERIMENTAL_GAPLESS_SOURCE,
)

from .constants import (
    CONF_ENTRY_UGP_OUTPUT_FORMAT,
    CONF_UGP_OUTPUT_FORMAT,
    CONF_UGP_DLNA_GAPLESS,
    CONFIG_ENTRY_UGP_NOTE,
    EXTRA_FEATURES_FROM_MEMBERS,
    IDLE_GRACE_SECONDS,
    UGP_OUTPUT_AAC,
    UGP_OUTPUT_FLAC_DYNAMIC_24,
    UGP_OUTPUT_MP3,
    resolve_ugp_output_format,
)
from .ugp_stream import UGPStream

if TYPE_CHECKING:
    from .provider import UniversalGroupProvider

# The features the group carries on its own. Everything else is resolved per read in
# the supported_features property: native member POWER or explicit Fake power control,
# SET_MEMBERS for dynamic groups, and EXTRA_FEATURES_FROM_MEMBERS from the members.
# PlayerFeature.POWER is intentionally not a base feature: the lifecycle (form on
# play, dissolve on stop, debounced idle deform) governs whether the group captures
# its members.
BASE_FEATURES = {
    PlayerFeature.PLAY_MEDIA,
    PlayerFeature.MULTI_DEVICE_DSP,
}


class UniversalGroupPlayer(Player):
    """Universal Group Player implementation."""

    _attr_type: PlayerType = PlayerType.GROUP

    def __init__(
        self,
        provider: UniversalGroupProvider,
        player_id: str,
    ) -> None:
        """Initialize UniversalGroupPlayer instance."""
        super().__init__(provider, player_id)
        self.stream: UGPStream | None = None
        self._stream_token = ""
        self._active_output_format: tuple[AudioFormat, str] | None = None
        self._source_based_session = False
        # the default name, not the custom one: display_name already prefers the
        # custom name, while update_state persists this one as the default name
        self._attr_name = (
            self.config.default_name or self.config.name or f"Universal Group {player_id}"
        )
        self._attr_available = True
        # See SyncGroupPlayer: groups have no opinion on power by default; the
        # session lifecycle is what governs activity. Fake power control is the
        # opt-in mechanism for explicit on/off semantics.
        self._attr_powered = None
        self._attr_device_info = DeviceInfo(model="Universal Group", manufacturer=provider.name)
        self._attr_needs_poll = True
        self._attr_poll_interval = 30
        # task that releases members after the idle grace window expires
        self._idle_grace_task: asyncio.Task[None] | None = None
        # Register a route for every codec served by the group.
        self._on_unload_callbacks.append(
            self.mass.streams.register_dynamic_route(
                f"/ugp/{self.player_id}.flac", self._serve_ugp_stream
            )
        )
        self._on_unload_callbacks.append(
            self.mass.streams.register_dynamic_route(
                f"/ugp/{self.player_id}.mp3", self._serve_ugp_stream
            )
        )
        self._on_unload_callbacks.append(
            self.mass.streams.register_dynamic_route(
                f"/ugp/{self.player_id}.aac", self._serve_ugp_stream
            )
        )
        self._set_attributes()

    @property
    def supported_features(self) -> set[PlayerFeature]:
        """Return the supported features of the player."""
        features = {*BASE_FEATURES}
        # The raw config value is read here to avoid recursion via the power_control
        # property (which itself may inspect supported features).
        raw_power_conf = self.mass.config.get_raw_player_config_value(
            self.player_id, CONF_POWER_CONTROL
        )
        if raw_power_conf == PLAYER_CONTROL_FAKE or self._supports_native_group_power():
            features.add(PlayerFeature.POWER)
        if self.is_dynamic:
            features.add(PlayerFeature.SET_MEMBERS)
        # derive the fanned-out features from all (configured) members, so volume and
        # mute are advertised whether or not the group currently has a live session.
        for member_id in self._attr_group_members:
            member_player = self.mass.players.get_player(member_id)
            if member_player and member_player.state.available:
                for feature in EXTRA_FEATURES_FROM_MEMBERS:
                    if feature in member_player.state.supported_features:
                        features.add(feature)
        return features

    @property
    def physical_group_power(self) -> bool:
        """Native group power controls devices independently of playback capture."""
        return self._supports_native_group_power() and self.power_control == PLAYER_CONTROL_NATIVE

    @property
    def powered(self) -> bool | None:
        """Report on only when every configured or current member is confirmed on."""
        if not self.physical_group_power:
            return self._attr_powered
        return all(
            (member := self.mass.players.get_player(member_id)) is not None
            and member.state.available
            and member.state.enabled
            and member.state.powered is True
            for member_id in self._power_member_ids()
        )

    def _power_member_ids(self) -> list[str]:
        """Include static members even if unavailable and current dynamic members."""
        return [
            member_id
            for member_id in dict.fromkeys(
                self._attr_static_group_members + self._attr_group_members
            )
            if member_id != self.player_id
        ]

    def _supports_native_group_power(self) -> bool:
        """Require native power on every known member, never fake or nested groups."""
        found = False
        for member_id in self._power_member_ids():
            member = self.mass.players.get_player(member_id)
            if member is None:
                # A missing device can never count as powered; retain the control
                # if other known members establish native capability.
                continue
            if (
                member.type == PlayerType.GROUP
                or member.state.power_control != PLAYER_CONTROL_NATIVE
                or PlayerFeature.POWER not in member.state.supported_features
            ):
                return False
            found = True
        return found

    @property
    def requires_flow_mode(self) -> bool:
        """Return if the player requires flow mode."""
        return True

    @property
    def synced_to(self) -> str | None:
        """Return the id of the player this player is synced to (sync leader)."""
        # groups can't be synced
        return None

    @property
    def is_active_session(self) -> bool:
        """
        Return whether this group currently has captured members.

        The session is considered active while the multicast stream is live or
        while the idle grace timer is still pending. ``__final_active_group``
        reads this to decide whether the configured members should be marked
        as ``active_group`` for this group.
        """
        if self.stream is not None and (not self.stream.done or self._dynamic_session):
            return True
        return self._idle_grace_task is not None

    @property
    def can_group_with(self) -> set[str]:
        """Return the id's of players this player can group with."""
        if not self.is_dynamic:
            # in case of static members,
            # we can only group with the players defined in the config, so we return those directly
            return set(self._attr_static_group_members)
        # allow grouping with all providers, except the ugp provider itself
        return {
            x.instance_id
            for x in self.mass.players.providers
            if x.instance_id != self.provider.instance_id
        }

    @property
    def supported_sample_rates(self) -> list[tuple[int, int]] | None:
        """Return the (sample_rate, bit_depth) pair the UGP serves to its members."""
        if self._dynamic_output or get_output_policy(self.mass, ContentType.FLAC).automatic:
            return [(44100, 24), (48000, 24)]
        # UGP delivers the same encoded stream to every member, so its only natively
        # supported rate is whatever the configured output format produces. Returning a
        # single-rate list keeps the upstream MA flow stream pinned and prevents
        # smart/bit-perfect modes from triggering needless restarts.
        output_format, _ = resolve_ugp_output_format(
            cast("str", self.config.get_value(CONF_UGP_OUTPUT_FORMAT, UGP_OUTPUT_MP3))
        )
        return [(output_format.sample_rate, output_format.bit_depth)]

    async def on_config_updated(self) -> None:
        """Handle logic when the PlayerConfig is first loaded or updated."""
        static_members = cast("list[str]", self.config.get_value(CONF_GROUP_MEMBERS, []))
        self._attr_static_group_members = static_members.copy()
        if self.physical_group_power:
            self._attr_powered = None
        if not self.is_active_session:
            # only realign members to the configured static set when the group
            # is dormant — otherwise we would lose any dynamic adds mid-session.
            self._attr_group_members = static_members.copy()

    @cached_property
    def is_dynamic(self) -> bool:
        """Return if the player is a dynamic group player."""
        return bool(self.config.get_value(CONF_DYNAMIC_GROUP_MEMBERS, False))

    async def get_config_entries(self) -> list[ConfigEntry]:
        """Return all (provider/player specific) Config Entries for the given player (if any)."""
        return [
            # add universal group specific entries
            CONFIG_ENTRY_UGP_NOTE,
            ConfigEntry(
                key=CONF_GROUP_MEMBERS,
                type=ConfigEntryType.STRING,
                multi_value=True,
                default_value=[],
                required=False,  # needed for dynamic members (which allows empty members list)
                options=[
                    ConfigValueOption(x.player_id, title=x.display_name)
                    for x in self.mass.players.all_players(True, False)
                    if x.type not in (PlayerType.GROUP, PlayerType.UNKNOWN, PlayerType.SOURCE)
                ],
            ),
            ConfigEntry(
                key=CONF_DYNAMIC_GROUP_MEMBERS,
                type=ConfigEntryType.BOOLEAN,
                default_value=False,
                required=False,
            ),
            CONF_ENTRY_UGP_OUTPUT_FORMAT,
            ConfigEntry(
                key=CONF_UGP_DLNA_GAPLESS,
                type=ConfigEntryType.BOOLEAN,
                default_value=False,
                required=False,
                advanced=True,
            ),
            # Stable already restarts a flow on a sample-rate change in bit-perfect mode.
            # The fixed output options still advertise just one rate.
            ConfigEntry(
                key=CONF_FLOW_MODE_SAMPLE_RATE,
                type=ConfigEntryType.STRING,
                default_value=FLOW_MODE_SAMPLE_RATE_BIT_PERFECT,
                options=[ConfigValueOption(FLOW_MODE_SAMPLE_RATE_BIT_PERFECT)],
                hidden=True,
            ),
            CONF_ENTRY_HTTP_PROFILE_DEFAULT_1,
        ]

    async def stop(self) -> None:
        """
        Handle STOP command.

        An explicit stop releases the captured members immediately so they
        return to individual control. The idle grace timer is only used for
        natural end-of-queue transitions (see :meth:`_set_attributes`). Users
        who want the group to stay 'active' across stops can assign Fake
        power control and use that to pin the group.
        """
        # an explicit stop overrides any pending idle-grace release
        self._cancel_idle_grace_timer()
        async with TaskManager(self.mass) as tg:
            for member in self.mass.players.iter_group_members(self, active_only=True):
                # Use internal handler to get protocol selection and avoid redirect
                tg.create_task(self.mass.players._handle_cmd_stop(member.player_id))
        # abort the stream session — this drops is_active_session to False so
        # the (former) members will see active_group=None on their next state
        # update and accept direct playback commands again.
        if self.stream and not self.stream.done:
            await self.stream.stop()
            self.stream = None
        elif self._dynamic_session:
            self.stream = None
        # snap group_members back to the configured static set so we don't
        # keep stale dynamic adds around once the session has ended.
        if self._attr_powered is not True:
            self._attr_group_members = self._attr_static_group_members.copy()
        self._set_attributes()

    async def power(self, powered: bool) -> None:
        """
        Handle POWER command to group player.

        Only called when the user has assigned a power control (native or fake)
        to the group. Powering ON prepares the members so the group is
        considered 'active' immediately (matching the legacy behaviour for
        users who opt in). Powering OFF stops any playback and releases the
        captured members.

        :param powered: True to power on (capture members), False to power off (release).
        """
        if self.physical_group_power:
            await self._set_native_group_power(powered)
            return
        # any pending idle-grace release is moot — we're on an explicit transition
        self._cancel_idle_grace_timer()

        # always stop at power off
        if not powered and self._attr_playback_state in (
            PlaybackState.PLAYING,
            PlaybackState.PAUSED,
        ):
            await self.stop()

        prev_power = self._attr_powered
        self._attr_powered = powered

        if powered:
            await self._capture_members()
        elif prev_power:
            # handle TURN_OFF of the group player by turning off all members
            for member in self.mass.players.iter_group_members(
                self, only_powered=True, active_only=True
            ):
                if member.powered and member.power_control != PLAYER_CONTROL_NONE:
                    await self.mass.players.cmd_power(member.player_id, False)

        if not powered:
            # reset the original group members when powered off
            self._attr_group_members = self._attr_static_group_members.copy()
        self.update_state()

    async def _set_native_group_power(self, powered: bool) -> None:
        """Switch each member through its existing power command, without forming a session."""
        member_ids = self._power_member_ids()
        self._attr_powered = None
        if not powered:
            self._cancel_idle_grace_timer()
            if self.state.playback_state in (PlaybackState.PLAYING, PlaybackState.PAUSED):
                await self.mass.players._stop_player_or_its_queue(self)
            if self.is_active_session:
                await self.stop()
        failed: list[str] = []
        for member_id in member_ids:
            member = self.mass.players.get_player(member_id)
            if (
                member is None
                or not member.state.enabled
                or not member.state.available
                or member.state.power_control != PLAYER_CONTROL_NATIVE
            ):
                failed.append(member_id)
                continue
            if member.state.powered is powered:
                continue
            # The group playback lock is already held by cmd_power. Release
            # capture before switching off and take the individual member lock.
            lock = (
                self.mass.players.get_player_lock(member_id, PlayerLockPurpose.PLAYBACK)
                if powered
                else self.mass.players.get_group_and_player_lock(member_id)
            )
            try:
                async with lock:
                    await self.mass.players._handle_cmd_power(
                        member_id, powered, skip_auto_play=True
                    )
            except Exception:
                self.logger.warning("Could not switch group member %s", member_id)
                failed.append(member_id)
        self.refresh_state()
        if failed:
            raise PlayerCommandFailed(
                "Could not switch all group members: " + ", ".join(failed)
            )

    async def play_media(self, media: PlayerMedia) -> None:
        """Handle PLAY MEDIA on given player."""
        # form on play: cancel any pending idle-grace release, then capture the
        # configured members and free them of any conflicting prior allegiance.
        self._cancel_idle_grace_timer()
        await self._capture_members()

        if self.stream and not self.stream.done:
            # stop any existing stream first
            await self.stream.stop()

        # Select a single output format for this session, using source details that the
        # queue has already loaded. A fixed radio override never affects music tracks.
        output_option = cast("str", self.config.get_value(CONF_UGP_OUTPUT_FORMAT, UGP_OUTPUT_MP3))
        configured_format, _ = resolve_ugp_output_format(output_option)
        policy = get_output_policy(self.mass, configured_format.content_type)
        source_based = policy.uses_source(media.media_type)
        source_format = get_source_format(self.mass, media) if source_based else None
        codec = policy.select(media.media_type, source_format)
        force_radio_mp3 = media.media_type == MediaType.RADIO and policy.radio_mode == "mp3"
        self._source_based_session = source_based
        if source_based:
            output_option = {
                ContentType.FLAC: UGP_OUTPUT_FLAC_DYNAMIC_24,
                ContentType.MP3: UGP_OUTPUT_MP3,
                ContentType.AAC: UGP_OUTPUT_AAC,
            }.get(codec, output_option)
        elif force_radio_mp3:
            output_option = UGP_OUTPUT_MP3
        sample_rate = 44100
        if (self._dynamic_output or source_based) and not force_radio_mp3:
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
            sample_rate = selected.sample_rate
        if self._dynamic_session or force_radio_mp3:
            self._stream_token = uuid4().hex
        else:
            self._stream_token = ""
        output_format, fmt_str = resolve_ugp_output_format(output_option, sample_rate)
        if source_based and output_format.content_type in (ContentType.MP3, ContentType.AAC):
            output_format = replace(output_format, sample_rate=sample_rate)
        self._active_output_format = (output_format, fmt_str)
        if source_based or force_radio_mp3 or self._dynamic_output:
            self.logger.info(
                "Universal group output: %s %s Hz / %s-bit (media=%s, source=%s, auto=%s)",
                fmt_str.upper(),
                output_format.sample_rate,
                output_format.bit_depth,
                media.media_type,
                source_format,
                policy.mode,
            )
        # internal PCM pivot for the multiplexer: F32 at the configured output rate
        # so the per-member encoder doesn't have to resample
        pivot_format = AudioFormat(
            content_type=ContentType.PCM_F32LE,
            sample_rate=output_format.sample_rate,
            bit_depth=32,
            channels=2,
        )
        audio_source = self.mass.streams.get_stream(
            media,
            pivot_format,
            self.player_id,
            output_policy=policy if source_based else None,
            output_codec=output_format.content_type,
        )
        self.stream = UGPStream(
            audio_source=audio_source,
            audio_format=pivot_format,
            base_pcm_format=pivot_format,
            queue_id=media.source_id,
            session_id=get_media_session_id(media),
        )
        base_url = f"{self.mass.streams.base_url}/ugp/{self.player_id}.{fmt_str}"

        # set the state optimistically
        self._attr_current_media = deepcopy(media)
        self._attr_elapsed_time = 0
        self._attr_elapsed_time_last_updated = time() - 1
        self._attr_playback_state = PlaybackState.PLAYING
        self.update_state()

        # forward the same snapshot to every downstream member.
        metadata = resolve_playback_metadata(self.mass, media)
        members = tuple(self.mass.players.iter_group_members(self, only_powered=True))
        gapless, precue = self._group_gapless_policy(members, output_format)
        async with TaskManager(self.mass) as tg:
            for member in members:
                # Use internal handler to get protocol selection and avoid redirect
                tg.create_task(
                    self._play_media_on_member(
                        member.player_id,
                        PlayerMedia(
                            uri=f"{base_url}?player_id={member.player_id}",
                            media_type=MediaType.FLOW_STREAM,
                            title=metadata.title or self.display_name,
                            artist=metadata.artist,
                            album=metadata.album,
                            image_url=metadata.image_url,
                            duration=metadata.duration,
                            stream_duration=metadata.stream_duration,
                            elapsed_time=metadata.elapsed_time,
                            elapsed_time_last_updated=metadata.elapsed_time_last_updated,
                            source_id=self.player_id,
                            queue_session_id=self.stream.session_id,
                            custom_data={
                                "ugp_player_id": self.player_id,
                                "ugp_gapless_initial": gapless,
                                "ugp_gapless_precue": precue,
                                "ugp_queue_item_id": media.queue_item_id,
                            },
                        ),
                    )
                )

    def _group_gapless_policy(
        self, members: tuple[Player, ...], output_format: AudioFormat
    ) -> tuple[bool, bool]:
        """Freeze one fail-closed title handoff policy for an entire group session."""
        raw = self.mass.config.get_raw_player_config_value
        group_opt_in = raw(self.player_id, CONF_UGP_DLNA_GAPLESS, False)
        enabled = (
            group_opt_in is True
            and self.get_config_value(CONF_UGP_DLNA_GAPLESS, False) is True
            and bool(members)
            and not self.is_dynamic
            and output_format.content_type == ContentType.FLAC
            and output_format.bit_depth == 24
        )
        precue = True
        keys = (
            CONF_EXPERIMENTAL_GAPLESS_SOURCE,
            CONF_EXPERIMENTAL_GAPLESS_GROUP,
            CONF_EXPERIMENTAL_GAPLESS_PRECUE,
        )
        for member in members:
            # Match the controller's actual target selection, including a retained
            # active protocol during an existing playback session.
            target = None
            active = member.active_output_protocol
            if (
                member.state.playback_state in (PlaybackState.PLAYING, PlaybackState.PAUSED)
                and active
                and active != "native"
                and member.get_linked_protocol(active) is not None
            ):
                target = self.mass.players.get_player(active)
            if target is None:
                try:
                    target, _ = self.mass.players._select_best_output_protocol(member)
                except PlayerCommandFailed:
                    enabled = False
                    self.logger.debug("UGP gapless: no output for %s", member.display_name)
                    continue
            if target is None or target.provider.domain != "dlna":
                enabled = False
                self.logger.debug("UGP gapless: %s is not a DLNA output", member.display_name)
                continue
            stored = tuple(raw(target.player_id, key, False) for key in keys)
            live = tuple(target.get_config_value(key, False) for key in keys)
            profile = target.get_config_value(
                CONF_HTTP_PROFILE, self.get_config_value(CONF_HTTP_PROFILE, "chunked")
            )
            self.logger.info(
                "UGP gapless config: member=%s protocol=%s stored=%r active=%r http=%s",
                member.display_name, target.player_id, stored, live, profile,
            )
            if (
                not all(value is True for value in (*stored[:2], *live[:2]))
                or profile != "forced_content_length"
            ):
                enabled = False
            if stored[2] is not True or live[2] is not True:
                precue = False
        self.logger.info(
            "UGP gapless policy for %s: %s (group opt-in=%r, pre-cue=%s)",
            self.display_name, "segmented" if enabled else "continuous",
            group_opt_in, enabled and precue,
        )
        return enabled, enabled and precue

    async def set_members(
        self,
        player_ids_to_add: list[str] | None = None,
        player_ids_to_remove: list[str] | None = None,
    ) -> None:
        """Handle SET_MEMBERS command on the player."""
        if not self.is_dynamic:
            raise UnsupportedFeaturedException(
                f"Group {self.display_name} does not allow dynamically adding/removing members!",
                translation_key="group_not_dynamic",
                translation_owner=self.translation_owner,
                translation_args=[self.display_name],
            )
        # handle additions
        for player_id in player_ids_to_add or []:
            if player_id in self._attr_group_members:
                continue
            if player_id == self.player_id:
                raise UnsupportedFeaturedException(
                    f"Cannot add {self.display_name} to itself as a member!",
                    translation_key="cannot_add_group_to_itself",
                    translation_owner=self.translation_owner,
                    translation_args=[self.display_name],
                )
            child_player = self.mass.players.get_player(player_id, True)
            assert child_player  # for type checking
            if child_player.synced_to:
                # This is player is part of a syncgroup - ungroup it first
                await child_player.ungroup()
            self._attr_group_members.append(player_id)
            # let the newly added member join the stream if it's still live —
            # the `self.powered` gate that used to guard this is gone with the
            # session-lifecycle refactor (groups now have `_attr_powered=None`
            # unless the user assigned Fake control).
            if self.stream and not self.stream.done:
                _, fmt_str = self._session_output_format()
                base_url = f"{self.mass.streams.base_url}/ugp/{self.player_id}.{fmt_str}"
                current_media = self.state.current_media or self._attr_current_media
                metadata = (
                    resolve_playback_metadata(self.mass, current_media) if current_media else None
                )
                # Use internal handler to get protocol selection and avoid redirect
                await self._play_media_on_member(
                    player_id,
                    PlayerMedia(
                        uri=f"{base_url}?player_id={player_id}",
                        media_type=MediaType.FLOW_STREAM,
                        title=(metadata.title if metadata else None) or self.display_name,
                        artist=metadata.artist if metadata else None,
                        album=metadata.album if metadata else None,
                        image_url=metadata.image_url if metadata else None,
                        duration=metadata.duration if metadata else None,
                        stream_duration=(
                            max(0, int(metadata.duration - metadata.elapsed_time)) or None
                            if metadata and metadata.duration and metadata.elapsed_time is not None
                            else metadata.stream_duration if metadata else None
                        ),
                        elapsed_time=metadata.elapsed_time if metadata else None,
                        elapsed_time_last_updated=metadata.elapsed_time_last_updated if metadata else None,
                        source_id=self.player_id,
                        queue_session_id=self.stream.session_id,
                        custom_data={
                            "ugp_player_id": self.player_id,
                        },
                    ),
                )
        # handle removals
        for player_id in player_ids_to_remove or []:
            if player_id not in self._attr_group_members:
                continue
            if player_id == self.player_id:
                raise UnsupportedFeaturedException(
                    f"Cannot remove {self.display_name} from itself as a member!",
                    translation_key=(
                        "provider.universal_group.errors.cannot_remove_group_from_itself"
                    ),
                    translation_args=[self.display_name],
                )
            self._attr_group_members.remove(player_id)
            child_player = self.mass.players.get_player(player_id, True)
            assert child_player is not None  # for type checking
            if child_player.playback_state in (
                PlaybackState.PLAYING,
                PlaybackState.PAUSED,
            ):
                # if the child player is playing the group stream, stop it
                # Use internal handler to get protocol selection and avoid redirect
                await self.mass.players._handle_cmd_stop(player_id)
        self.update_state()

    async def poll(self) -> None:
        """Poll player for state updates."""
        self._set_attributes()

    async def on_unload(self) -> None:
        """Handle logic when the player is unloaded from the Player controller."""
        self._cancel_idle_grace_timer()
        await super().on_unload()
        if self.is_active_session or self._attr_powered is True:
            # tear down any in-flight session before unloading
            await self.stop()
            self._attr_powered = False

    @property
    def _dynamic_output(self) -> bool:
        """Return whether the group's output follows the track sample rate."""
        return self.config.get_value(CONF_UGP_OUTPUT_FORMAT, UGP_OUTPUT_MP3) == (
            UGP_OUTPUT_FLAC_DYNAMIC_24
        )

    @property
    def _dynamic_session(self) -> bool:
        """Return whether the current session uses dynamic output/restart rules."""
        return self._dynamic_output or self._source_based_session

    def get_session_output_format(self) -> tuple[AudioFormat, str]:
        """Return the pinned group output for downstream renderers."""
        return self._session_output_format()

    def _session_output_format(self) -> tuple[AudioFormat, str]:
        """Return the format pinned when playback started, for every member."""
        if self._active_output_format is not None:
            return self._active_output_format
        return resolve_ugp_output_format(
            cast("str", self.config.get_value(CONF_UGP_OUTPUT_FORMAT, UGP_OUTPUT_MP3)),
            self.stream.base_pcm_format.sample_rate
            if self.stream and self._dynamic_output
            else 44100,
        )

    async def _play_media_on_member(self, player_id: str, media: PlayerMedia) -> None:
        """Play media directly on a group member under its playback lock."""
        if self._stream_token:
            media.uri += f"&session={self._stream_token}"
        async with self.mass.players.get_player_lock(player_id, PlayerLockPurpose.PLAYBACK):
            await self.mass.players._handle_play_media(player_id, media)

    async def _capture_members(self) -> None:
        """
        Resolve collisions and prepare the configured members for grouping.

        Rebuilds the effective member list from the configured static set,
        powers on each member that has a power control, releases members
        that are currently captured by another group / sync session, and
        leaves the group ready for playback. Idempotent: safe to call on an
        already-prepared group.
        """
        # rebuild the effective member list from the configured static set
        self._attr_group_members = []
        for static_group_member in self._attr_static_group_members:
            if (
                (member_player := self.mass.players.get_player(static_group_member))
                and member_player.available
                and member_player.enabled
            ):
                self._attr_group_members.append(static_group_member)
        # ensure each member is free of any prior group/sync allegiance and ready to play
        for member in self.mass.players.iter_group_members(
            self, only_powered=False, active_only=False
        ):
            if (
                member.playback_state in (PlaybackState.PLAYING, PlaybackState.PAUSED)
                and member.active_source != self.active_source
            ):
                # Use internal handler to get protocol selection and avoid redirect
                await self.mass.players._handle_cmd_stop(member.player_id)
            if (
                member.state.active_group is not None
                and member.state.active_group != self.player_id
            ):
                # collision: child is currently captured by a different group
                if other_group := self.mass.players.get_player(member.state.active_group):
                    if (
                        other_group.supports_feature(PlayerFeature.SET_MEMBERS)
                        and member.player_id not in other_group.static_group_members
                    ):
                        async with self.mass.players.wait_for_player_update(
                            member.player_id, timeout=5
                        ):
                            await other_group.set_members(player_ids_to_remove=[member.player_id])
                    # the other group can't release this member dynamically — stop
                    # it entirely so the member is freed. Route power-off through
                    # the controller so a FAKE-power group also gets its extra_data
                    # updated; calling other_group.power() directly would only set
                    # _attr_powered and leave the cached fake state out of sync.
                    elif (
                        other_group.state.power_control != PLAYER_CONTROL_NONE
                        and other_group.physical_group_power is not True
                    ):
                        async with self.mass.players.wait_for_player_update(
                            member.player_id, timeout=5
                        ):
                            await self.mass.players._handle_cmd_power(other_group.player_id, False)
                    else:
                        async with self.mass.players.wait_for_player_update(
                            member.player_id, timeout=5
                        ):
                            await other_group.stop()
            if member.synced_to:
                # member is part of a syncgroup — release it first
                await member.ungroup()
            if not member.powered and member.power_control != PLAYER_CONTROL_NONE:
                await self.mass.players.cmd_power(member.player_id, True)

    def _set_attributes(self) -> None:
        """Set attributes of the group player."""
        prev_state = self._attr_playback_state
        # grab current media and state from one of the active players
        # use state properties (not raw attributes) to account for protocol player propagation
        members = self.mass.players.iter_group_members(self, active_only=True)
        if self._dynamic_session:
            # Do not restart at a sample-rate boundary before every member has
            # drained the old flow.
            members = iter(
                sorted(
                    members,
                    key=lambda member: (
                        member.state.playback_state
                        not in (PlaybackState.PLAYING, PlaybackState.PAUSED)
                    ),
                )
            )
        for child_player in members:
            self._attr_playback_state = child_player.state.playback_state
            # a position is only meaningful together with the timestamp it was taken at,
            # so the pair is adopted as a whole or not at all. Position 0 is a valid
            # position: members that anchor the group stream once report a fixed 0 and
            # let the timestamp carry both the progression and their own buffer delay.
            if (
                child_player.state.elapsed_time is not None
                and child_player.state.elapsed_time_last_updated is not None
            ):
                self._attr_elapsed_time = child_player.state.elapsed_time
                self._attr_elapsed_time_last_updated = child_player.state.elapsed_time_last_updated
            break
        else:
            self._attr_playback_state = PlaybackState.IDLE
        # idle grace handling: schedule a debounced release when playback
        # naturally transitions to IDLE (e.g. queue ended). Skipped if the
        # user has pinned the group with Fake power control.
        if (
            self._attr_playback_state == PlaybackState.IDLE
            and prev_state in (PlaybackState.PLAYING, PlaybackState.PAUSED)
            and self._attr_powered is not True
            and self.stream is not None
            and (not self.stream.done or self._dynamic_session)
        ):
            self._schedule_idle_grace_timer()
        elif self._attr_playback_state in (PlaybackState.PLAYING, PlaybackState.PAUSED):
            self._cancel_idle_grace_timer()
        self.update_state()

    def _schedule_idle_grace_timer(self) -> None:
        """Schedule a debounced session release after the stream becomes idle."""
        self._cancel_idle_grace_timer()
        self.logger.debug(
            "Scheduling idle-grace release for universal group %s in %ss",
            self.display_name,
            IDLE_GRACE_SECONDS,
        )
        self._idle_grace_task = self.mass.create_task(self._idle_grace_runner())

    def _cancel_idle_grace_timer(self) -> None:
        """Cancel any pending idle-grace release task."""
        if self._idle_grace_task is not None:
            if not self._idle_grace_task.done():
                self._idle_grace_task.cancel()
            self._idle_grace_task = None

    async def _idle_grace_runner(self) -> None:
        """Wait the grace window, then release members if still idle."""
        try:
            await asyncio.sleep(IDLE_GRACE_SECONDS)
        except asyncio.CancelledError:
            return
        # re-check state at fire time — a new play may have arrived, the user
        # may have powered the group on, or another path may have torn down
        # the session already.
        self._idle_grace_task = None
        if self._attr_powered is True:
            return
        if self._attr_playback_state != PlaybackState.IDLE:
            return
        self.logger.info(
            "Idle-grace expired for universal group %s, releasing members",
            self.display_name,
        )
        if self.stream and not self.stream.done:
            await self.stream.stop()
            self.stream = None
        elif self._dynamic_session:
            self.stream = None
        # snap group_members back to the configured static set; this drops
        # is_active_session to False so children see active_group=None.
        self._attr_group_members = self._attr_static_group_members.copy()
        self.update_state()

    async def _serve_ugp_stream(self, request: web.Request) -> web.StreamResponse:
        """Serve the UGP (multi-client) flow stream audio to a player."""
        ugp_player_id = request.path.rsplit(".")[0].rsplit("/")[-1]
        # child_player_id is optional and only used for per-member DSP — never to
        # decide the output codec/rate. The format is pinned for the active session.
        child_player_id = request.query.get("player_id")

        if not (ugp_player := self.mass.players.get_player(ugp_player_id)):
            raise web.HTTPNotFound(reason=f"Unknown UGP player: {ugp_player_id}")
        stream = self.stream
        if not stream or stream.done:
            raise web.HTTPNotFound(body=f"There is no active UGP stream for {ugp_player_id}!")
        if request.query.get("session", "") != self._stream_token:
            raise web.HTTPNotFound(reason="No matching active UGP stream")

        output_format, output_format_str = self._session_output_format()
        if self._active_output_format is not None and not request.path.endswith(
            f".{output_format_str}"
        ):
            raise web.HTTPNotFound(reason="Output codec does not match the active UGP stream")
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
        if request.method != "GET" or self.stream is not stream:
            return resp

        self.logger.debug(
            "Start serving UGP flow audio stream for UGP-player %s to %s",
            ugp_player.display_name,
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
            except (ConnectionError, ConnectionResetError):
                break

        return resp
