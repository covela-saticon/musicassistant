"""Regression tests for the exact Stable .6 handoff methods.

Extract the actual installed methods so the test needs no Spotify account,
backend process, or real Music Assistant player.
"""
from __future__ import annotations

import ast
import asyncio
from enum import Enum
from pathlib import Path
import sys
import sysconfig
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

Event = Enum("BackendEventType", "SESSION_ACTIVE SESSION_INACTIVE PLAYING BUFFERING PAUSED STOPPED CONNECTION_LOST FATAL_ERROR ERROR QUEUE_CHANGED OPTIONS_CHANGED METADATA POSITION VOLUME")
root = Path(sysconfig.get_path("purelib")) / "music_assistant"
provider_path = root / "providers/spotify_connect/provider.py"
backend_path = root / "providers/spotify_connect/soloist/backend.py"
if len(sys.argv) == 3:
    provider_path, backend_path = map(Path, sys.argv[1:])
    del sys.argv[1:]


def method(path, cls, name, **extra):
    tree = ast.parse(path.read_text())
    owner = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
    node = next(n for n in owner.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    # Postpone type annotations; the actual method body is not modified.
    source = ast.Module(body=[ast.parse("from __future__ import annotations").body[0], node], type_ignores=[])
    scope = dict(BackendEventType=Event, asyncio=asyncio, PLAY_MEDIA_DEBOUNCE_S=0, **extra)
    exec(compile(source, str(path), "exec"), scope)
    return scope[name]


class HandoffTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_active_buffering_starts(self):
        handle = method(provider_path, "SpotifyConnectProvider", "_handle_backend_event")
        for active in (False, True):
            with self.subTest(active=active):
                p = SimpleNamespace(_log_handoff_event=Mock(), _remember_context_uris=Mock(),
                                    _cancel_pending_pause_stop=Mock(), _drop_stopped_claim=Mock(),
                                    _schedule_play_media=Mock())
                d = SimpleNamespace(stop_called=False, spotify_session_active=active,
                                    playing=False, in_use_by_player=None)
                await handle(p, d, SimpleNamespace(type=Event.BUFFERING))
                self.assertEqual(d.playing, active)
                self.assertEqual(p._schedule_play_media.call_count, int(active))
                self.assertEqual(p._cancel_pending_pause_stop.call_count, int(active))

    async def test_late_start_needs_active_unclaimed_session(self):
        fire = method(provider_path, "SpotifyConnectProvider", "_deferred_play_media_fire")
        for active, owner, expected in ((False, None, False), (True, "owner", False), (True, None, True)):
            with self.subTest(active=active, owner=owner):
                play = AsyncMock()
                p = SimpleNamespace(_log_handoff_state=Mock(), logger=Mock(),
                                    mass=SimpleNamespace(player_queues=SimpleNamespace(play_media=play)))
                d = SimpleNamespace(playing=True, spotify_session_active=active, in_use_by_player=owner,
                                    active_player_id="saved-target", player_id="default", publish_name="test",
                                    audio_source=SimpleNamespace(uri="test:spotify"))
                await fire(p, d)
                if expected:
                    play.assert_awaited_once_with("saved-target", "test:spotify")
                else:
                    play.assert_not_awaited()

    async def test_activation_requests_snapshot_after_callback(self):
        class Volume: pass
        class Playback: pass
        handle = method(backend_path, "SoloistBackend", "_handle_event",
                        SoloistVolumeChanged=Volume, SoloistPlaybackState=Playback,
                        ClientError=OSError, SoloistError=RuntimeError)
        for event_type in (Event.SESSION_ACTIVE, Event.PAUSED):
            order = []
            async def callback(event):
                order.append("callback")
            async def state():
                order.append("snapshot")
            backend = SimpleNamespace(logger=Mock(), name="test", _event_callback=callback,
                                      _translate_event=lambda _: SimpleNamespace(type=event_type),
                                      _client=SimpleNamespace(get_state=state))
            await handle(backend, SimpleNamespace(type="test", data=None))
            self.assertEqual(order, ["callback", "snapshot"] if event_type == Event.SESSION_ACTIVE else ["callback"])


if __name__ == "__main__":
    unittest.main()
