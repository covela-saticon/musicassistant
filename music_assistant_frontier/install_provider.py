"""Install only the isolated Frontier provider over the exact upstream release."""

from pathlib import Path
import importlib.metadata
import py_compile
import shutil
import sysconfig

root = Path(sysconfig.get_path("purelib")) / "music_assistant"
if importlib.metadata.version("music-assistant") != "2.10.16":
    raise RuntimeError("Unexpected Music Assistant base")
source = Path("/tmp/frontier-overlay/providers/frontier_silicon")
dest = root / "providers/frontier_silicon"
if dest.exists():
    raise RuntimeError("Frontier provider already exists in base image")
shutil.copytree(source, dest)
for path in dest.rglob("*.py"):
    py_compile.compile(str(path), doraise=True)

# MA's standard encoder caps bit depth at the input bit depth, even when a
# Frontier player only supports 24-bit FLAC. Narrow exception for this native
# provider only. This is format conversion, not gain/DSP or fake hi-res audio.
audio = root / "controllers/streams/audio.py"
original = audio.read_text()
fmt_anchor = '        content_type: ContentType = ContentType.try_parse(output_format_str)\n'
fmt_prefix = """        frontier_pcm_rate = None
        frontier_pcm_bits = 24
        if player.provider.domain == "frontier_silicon" and output_format_str in (
            "pcm;frontier_rate=44100", "pcm;frontier_rate=48000",
            "pcm;frontier_rate=44100;frontier_bits=16",
            "pcm;frontier_rate=48000;frontier_bits=16",
        ):
            frontier_pcm_rate = int(output_format_str.split(";")[1].split("=")[1])
            if output_format_str.endswith(";frontier_bits=16"):
                frontier_pcm_bits = 16
            output_format_str = "pcm"
"""
if original.count(fmt_anchor) != 1:
    raise RuntimeError("Unexpected upstream format parser; stop build")
original = original.replace(fmt_anchor, fmt_prefix + fmt_anchor, 1)
anchor = '        if output_format_str == "pcm":\n'
addition = """        if (
            player.provider.domain == "frontier_silicon"
            and content_type == ContentType.FLAC
            and 24 in bit_depths_for_rate
        ):
            output_bit_depth = 24
        if frontier_pcm_rate is not None:
            output_sample_rate = frontier_pcm_rate
            output_bit_depth = frontier_pcm_bits
"""
if original.count(anchor) != 1:
    raise RuntimeError("Unexpected upstream audio format selection; stop build")
original = original.replace(anchor, addition + anchor, 1)
channels_anchor = '            channels=1 if output_channels_str != "stereo" else 2,\n'
if original.count(channels_anchor) != 1:
    raise RuntimeError("Unexpected output channel selection; stop build")
audio.write_text(original.replace(
    channels_anchor,
    '            channels=2 if frontier_pcm_rate is not None else (1 if output_channels_str != "stereo" else 2),\n',
    1,
))
py_compile.compile(str(audio), doraise=True)

# Use MA's existing large startup burst for finite Frontier WAV tracks.
# Do not remove the upstream rate controls or alter provider-side pacing:
# they protect real-time sources and the single-stream lifecycle. In
# particular, live, radio, Flow Mode and non-Frontier codecs are unchanged.
controller = root / "controllers/streams/controller.py"
original = controller.read_text()
pacing_anchor = "                elif not queue_item.streamdetails.is_realtime and player.needs_gapless_burst:\n"
pacing_replacement = """                elif not queue_item.streamdetails.is_realtime and (
                    player.needs_gapless_burst
                    or (
                        player.provider.domain == "frontier_silicon"
                        and queue_item.media_type == MediaType.TRACK
                        and request.match_info["fmt"] in (
                            "pcm;frontier_rate=44100", "pcm;frontier_rate=48000",
                            "pcm;frontier_rate=44100;frontier_bits=16",
                            "pcm;frontier_rate=48000;frontier_bits=16",
                        )
                    )
                ):
"""
if original.count(pacing_anchor) != 1:
    raise RuntimeError("Unexpected upstream playback pacing selection; stop build")
controller.write_text(original.replace(pacing_anchor, pacing_replacement, 1))
py_compile.compile(str(controller), doraise=True)

# Exact Spotify handoff-only hunks from Covela Stable .6
# f98e8e0185d69578c8e9ab1bf735ce047e2d6744; no metadata/queue prefetch hunks.
handoff_patches = {
    'providers/spotify_connect/provider.py': (
        ("    # the core's playback session (one selection of the source on a player) last\n    # streamed to; a request for it again is the renderer reopening its stream\n    streamed_playback_session_id: str | None = None\n    # tracks the backend's play/pause state from its 'playing' / 'paused' /\n    # 'inactive' events; gates the resume kick in on_source_selected (skip if\n    # already playing) and the play_media trigger in the event handler.\n    playing: bool = False\n    # True while MA is the active Spotify Connect device (set on 'active',\n    # cleared on 'inactive'); gates get_stream_details and transport commands.\n",
         "    # the core's playback session (one selection of the source on a player) last\n    # streamed to; a request for it again is the renderer reopening its stream\n    streamed_playback_session_id: str | None = None\n    # tracks playback intent from 'playing' / active 'buffering' / 'paused' /\n    # 'inactive' events; gates the resume kick in on_source_selected (skip if\n    # already starting or playing) and the play_media trigger in the event handler.\n    playing: bool = False\n    # True while MA is the active Spotify Connect device (set on 'active',\n    # cleared on 'inactive'); gates get_stream_details and transport commands.\n"),
        ("        # reconnects would otherwise let an old request's late callback clear\n        # the live claim of the new stream.\n        if daemon.active_session_id != stream_session_id:\n            return\n        daemon.active_session_id = None\n        if daemon.in_use_by_player == owner_player_id:\n            daemon.in_use_by_player = None\n",
         '        # reconnects would otherwise let an old request\'s late callback clear\n        # the live claim of the new stream.\n        if daemon.active_session_id != stream_session_id:\n            self.logger.debug(\n                "Spotify handoff [%s]: ignoring stale stream release from %s (owner=%s)",\n                daemon.publish_name,\n                owner_player_id,\n                daemon.in_use_by_player,\n            )\n            return\n        self.logger.debug(\n            "Spotify handoff [%s]: releasing stream from %s (owner=%s, playing=%s)",\n            daemon.publish_name,\n            owner_player_id,\n            daemon.in_use_by_player,\n            daemon.playing,\n        )\n        daemon.active_session_id = None\n        if daemon.in_use_by_player == owner_player_id:\n            daemon.in_use_by_player = None\n'),
        ('        else:\n            self.logger.debug("Player %s stopped after pause", player_id)\n\n    def _schedule_play_media(self, daemon: _PlayerDaemon) -> None:\n        """Schedule playback when Spotify is active and no player owns the source."""\n        if (\n',
         '        else:\n            self.logger.debug("Player %s stopped after pause", player_id)\n\n    def _log_handoff_state(self, daemon: _PlayerDaemon, action: str) -> None:\n        """Log the state that gates an externally triggered playback start."""\n        self.logger.debug(\n            "Spotify handoff [%s]: %s; playing=%s, session_active=%s, "\n            "owner=%s, active_player=%s, stream_claimed=%s, start_pending=%s, "\n            "stop_pending=%s",\n            daemon.publish_name,\n            action,\n            daemon.playing,\n            daemon.spotify_session_active,\n            daemon.in_use_by_player,\n            daemon.active_player_id,\n            daemon.active_session_id is not None,\n            daemon.pending_play_media_task is not None\n            and not daemon.pending_play_media_task.done(),\n            daemon.pending_pause_stop_task is not None\n            and not daemon.pending_pause_stop_task.done(),\n        )\n\n    def _log_handoff_event(self, daemon: _PlayerDaemon, event: BackendEvent) -> None:\n        """Log playback and session transitions before applying them."""\n        if event.type in (\n            BackendEventType.SESSION_ACTIVE,\n            BackendEventType.SESSION_INACTIVE,\n            BackendEventType.PLAYING,\n            BackendEventType.BUFFERING,\n            BackendEventType.PAUSED,\n            BackendEventType.STOPPED,\n            BackendEventType.CONNECTION_LOST,\n        ):\n            self._log_handoff_state(daemon, f"event {event.type.value}")\n\n    def _schedule_play_media(self, daemon: _PlayerDaemon) -> None:\n        """Schedule playback when Spotify is active and no player owns the source."""\n        if (\n'),
        ('                and not daemon.pending_play_media_task.done()\n            )\n        ):\n            return\n        daemon.pending_play_media_task = self.mass.create_task(\n            self._deferred_play_media_fire(daemon)\n        )\n',
         '                and not daemon.pending_play_media_task.done()\n            )\n        ):\n            self._log_handoff_state(daemon, "start skipped")\n            return\n        self._log_handoff_state(daemon, "start scheduled")\n        daemon.pending_play_media_task = self.mass.create_task(\n            self._deferred_play_media_fire(daemon)\n        )\n'),
        ('        """Cancel any pending deferred play_media trigger."""\n        task = daemon.pending_play_media_task\n        if task is not None and not task.done():\n            task.cancel()\n        daemon.pending_play_media_task = None\n\n',
         '        """Cancel any pending deferred play_media trigger."""\n        task = daemon.pending_play_media_task\n        if task is not None and not task.done():\n            self._log_handoff_state(daemon, "cancelling pending start")\n            task.cancel()\n        daemon.pending_play_media_task = None\n\n'),
        ('        # the stop may have reached the player even when it was cancelled, so the stream can\n        # still end after the resume: without its claim that does not release the session\n        if daemon.active_session_id and daemon.active_session_id == daemon.stopped_session_id:\n            daemon.active_session_id = None\n            daemon.in_use_by_player = None\n\n',
         '        # the stop may have reached the player even when it was cancelled, so the stream can\n        # still end after the resume: without its claim that does not release the session\n        if daemon.active_session_id and daemon.active_session_id == daemon.stopped_session_id:\n            self._log_handoff_state(daemon, "dropping stopped stream claim")\n            daemon.active_session_id = None\n            daemon.in_use_by_player = None\n\n'),
        ("        try:\n            await asyncio.sleep(PLAY_MEDIA_DEBOUNCE_S)\n        except asyncio.CancelledError:\n            return\n        if not daemon.playing or daemon.in_use_by_player:\n            return\n        # an explicitly selected player wins, else the daemon's own connected player\n        target_player_id = daemon.active_player_id or daemon.player_id\n        self.logger.info(\n",
         '        try:\n            await asyncio.sleep(PLAY_MEDIA_DEBOUNCE_S)\n        except asyncio.CancelledError:\n            self._log_handoff_state(daemon, "deferred start cancelled")\n            return\n        if not daemon.playing or not daemon.spotify_session_active or daemon.in_use_by_player:\n            self._log_handoff_state(daemon, "deferred start skipped")\n            return\n        self._log_handoff_state(daemon, "deferred start firing")\n        # an explicitly selected player wins, else the daemon\'s own connected player\n        target_player_id = daemon.active_player_id or daemon.player_id\n        self.logger.info(\n'),
        ('\n    def _clear_active_player(self, daemon: _PlayerDaemon) -> None:\n        """Clear the active player and reset playback state when a session ends."""\n        prev_player_id = daemon.active_player_id\n        source_session = (\n            self.mass.players.get_audio_source_session(prev_player_id) if prev_player_id else None\n',
         '\n    def _clear_active_player(self, daemon: _PlayerDaemon) -> None:\n        """Clear the active player and reset playback state when a session ends."""\n        self._log_handoff_state(daemon, "clearing active player")\n        prev_player_id = daemon.active_player_id\n        source_session = (\n            self.mass.players.get_audio_source_session(prev_player_id) if prev_player_id else None\n'),
        ('\n    async def _handle_backend_event(self, daemon: _PlayerDaemon, event: BackendEvent) -> None:\n        """Dispatch a single normalized event received from a daemon\'s backend."""\n        if daemon.stop_called:\n            # a deliberately stopped daemon (unload, rename restart, player removal)\n            # must not schedule new work or tear down the whole provider from a\n',
         '\n    async def _handle_backend_event(self, daemon: _PlayerDaemon, event: BackendEvent) -> None:\n        """Dispatch a single normalized event received from a daemon\'s backend."""\n        self._log_handoff_event(daemon, event)\n        if daemon.stop_called:\n            # a deliberately stopped daemon (unload, rename restart, player removal)\n            # must not schedule new work or tear down the whole provider from a\n'),
        ("            daemon.spotify_session_active = False\n            # stale options must not outlive the session they belong to\n            daemon.last_playback_options = None\n            prev_player_id = daemon.active_player_id\n            self._clear_active_player(daemon)\n            if prev_player_id:\n                self._schedule_pause_stop(daemon, prev_player_id)\n            return\n        elif event.type is BackendEventType.PLAYING:\n            daemon.playing = True\n            # A resume can arrive while the pause-stop is still in flight on a\n            # slow player; cancel it so it doesn't kill the restarted stream.\n",
         "            daemon.spotify_session_active = False\n            # stale options must not outlive the session they belong to\n            daemon.last_playback_options = None\n            prev_player_id = daemon.active_player_id\n            self._clear_active_player(daemon)\n            if prev_player_id:\n                self._schedule_pause_stop(daemon, prev_player_id)\n            return\n        elif event.type is BackendEventType.PLAYING or (\n            event.type is BackendEventType.BUFFERING and daemon.spotify_session_active\n        ):\n            # Soloist can report buffering until MA opens the audio stream. An\n            # active buffering session therefore already has playback intent;\n            # do not send resume or wait for PLAYING before attaching its consumer.\n            # Ignore buffering on inactive devices: they can receive the same\n            # account-wide playback updates and must not cancel an outgoing stop.\n            daemon.playing = True\n            # A resume can arrive while the pause-stop is still in flight on a\n            # slow player; cancel it so it doesn't kill the restarted stream.\n"),
    ),
    'providers/spotify_connect/soloist/backend.py': (
        ('                    options=_backend_options(event.data.options),\n                )\n            )\n        await self._event_callback(self._translate_event(event))\n\n    async def _handle_volume_changed(self, volume: int) -> None:\n        """\n',
         '                    options=_backend_options(event.data.options),\n                )\n            )\n        normalized_event = self._translate_event(event)\n        await self._event_callback(normalized_event)\n        if normalized_event.type is BackendEventType.SESSION_ACTIVE and self._client is not None:\n            # A Connect transfer can activate the device without publishing the\n            # buffering-to-playing transition. Request the authoritative snapshot\n            # after marking the session active, rather than guessing that it is\n            # playing (a user may deliberately have transferred a paused track).\n            # get_state is fire-and-forget; its reply uses this same event loop.\n            self.logger.debug(\n                "Spotify handoff [%s]: requesting playback state on activation", self.name\n            )\n            try:\n                await self._client.get_state()\n            except (TimeoutError, OSError, ClientError, SoloistError) as err:\n                self.logger.debug(\n                    "Spotify handoff [%s]: playback state request failed: %s", self.name, err\n                )\n\n    async def _handle_volume_changed(self, volume: int) -> None:\n        """\n'),
        ('        if isinstance(data, SoloistPlaybackState):\n            # covers both the playback_state snapshot and the playback_changed delta\n            self._cache_uris(track=data.item, context=data.context)\n            return self._make_event(_STATUS_EVENTS.get(data.status, BackendEventType.OTHER))\n        if isinstance(data, SoloistTrackChanged) and data.item is not None:\n            self._cache_uris(track=data.item)\n            return self._make_event(BackendEventType.METADATA, metadata=_entity_metadata(data.item))\n',
         '        if isinstance(data, SoloistPlaybackState):\n            # covers both the playback_state snapshot and the playback_changed delta\n            self._cache_uris(track=data.item, context=data.context)\n            event_type = _STATUS_EVENTS.get(data.status, BackendEventType.OTHER)\n            self.logger.debug(\n                "Spotify handoff [%s]: Soloist playback status=%s -> %s",\n                self.name,\n                data.status,\n                event_type.value,\n            )\n            return self._make_event(event_type)\n        if isinstance(data, SoloistTrackChanged) and data.item is not None:\n            self._cache_uris(track=data.item)\n            return self._make_event(BackendEventType.METADATA, metadata=_entity_metadata(data.item))\n'),
    ),
}
for relative_path, edits in handoff_patches.items():
    path = root / relative_path
    original = path.read_text()
    for before, after in edits:
        if original.count(before) != 1:
            raise RuntimeError(f"Unexpected upstream Spotify handoff code: {relative_path}")
        original = original.replace(before, after, 1)
    compile(original, str(path), "exec")
    path.write_text(original)
    py_compile.compile(str(path), doraise=True)
