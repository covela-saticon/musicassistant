"""Regression check executed in the actual shipped Music Assistant runtime."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from music_assistant_models.enums import PlaybackState

from music_assistant.controllers.player_queues import PlayerQueuesController
from music_assistant.controllers.players import PlayerController
from music_assistant.models.music_provider import MusicProvider
from music_assistant.providers.dlna.player import DLNAPlayer


async def check_pause_as_stop(configured: bool) -> None:
    mass = MagicMock()
    players = MagicMock()
    queues = MagicMock()
    mass.players = players
    mass.player_queues = queues
    players.mass = queues.mass = mass

    dlna = DLNAPlayer.__new__(DLNAPlayer)
    dlna.get_config_value = MagicMock(return_value=configured)
    dlna.pause = AsyncMock()
    assert dlna.pause_ends_playback is configured

    player = MagicMock()
    player.player_id = "kitchen"
    player.state.playback_state = PlaybackState.PLAYING
    player.state.source_list = []
    player.resolve_output_player.return_value = dlna
    players.get_player.return_value = player
    players._get_active_audio_source.return_value = None
    players._get_control_target.return_value = dlna
    players._handle_cmd_stop = AsyncMock()

    queue = SimpleNamespace(
        queue_id="kitchen", active=True, state=PlaybackState.PLAYING,
        corrected_elapsed_time=42, resume_pos=0,
    )
    players.get_active_queue.return_value = queue
    queues.get.return_value = queue

    provider = SimpleNamespace(_stream_semaphore=asyncio.BoundedSemaphore(1))
    held_slot = MusicProvider.acquire_stream_slot(provider, None)
    await held_slot.__aenter__()

    async def close_source() -> None:
        await held_slot.__aexit__(None, None, None)

    buffer = SimpleNamespace(clear=AsyncMock(side_effect=close_source))
    details = SimpleNamespace(buffer=buffer, queue_session_id="session-1")
    item = SimpleNamespace(streamdetails=details)
    queue_data = SimpleNamespace(queue=queue, session_id="session-1", items=[item])
    queues._queue_data = {"kitchen": queue_data}

    async def stop_queue(queue_id: str) -> None:
        # Exercise the actual queue STOP implementation with the lock wrapper
        # omitted; the fake renderer has no network connection.
        await PlayerQueuesController._handle_stop.__wrapped__(queues, queue_id)

    async def stop_player_or_queue(target: object) -> None:
        await PlayerController._stop_player_or_its_queue(players, target)

    def end_session(data: object, session_id: str) -> None:
        PlayerQueuesController._end_session(queues, data, session_id)

    async def cleanup(queue_id: str, session_id: str) -> None:
        await PlayerQueuesController._cleanup_queue_audio_data(queues, queue_id, session_id)

    queues._handle_stop = AsyncMock(side_effect=stop_queue)
    players._stop_player_or_its_queue = AsyncMock(side_effect=stop_player_or_queue)
    queues._end_session.side_effect = end_session
    queues._cleanup_queue_audio_data.side_effect = cleanup

    tasks = []

    def schedule(coro: object) -> asyncio.Task:
        task = asyncio.create_task(coro)
        tasks.append(task)
        return task

    mass.create_task.side_effect = schedule

    try:
        await PlayerController._handle_cmd_pause(players, "kitchen")
        await asyncio.gather(*tasks)

        if configured:
            players._handle_cmd_stop.assert_awaited_once_with("kitchen")
            queues._handle_stop.assert_awaited_once_with("kitchen")
            dlna.pause.assert_not_awaited()
            assert queue_data.session_id is None
            assert details.buffer is None
            assert queue_data.items == [item]
            assert queue.resume_pos == 42
            # A second player must be able to acquire the *same* single source slot,
            # without changing the account limit or clearing the first player's queue.
            async with MusicProvider.acquire_stream_slot(provider, 0.1):
                assert provider._stream_semaphore.locked()
        else:
            queues._handle_stop.assert_not_awaited()
            players._handle_cmd_stop.assert_not_awaited()
            dlna.pause.assert_awaited_once()
            assert queue_data.session_id == "session-1"
            assert details.buffer is buffer
            assert provider._stream_semaphore.locked()
            await close_source()
    finally:
        if provider._stream_semaphore.locked() and details.buffer is buffer:
            await close_source()


async def main() -> None:
    await check_pause_as_stop(True)
    await check_pause_as_stop(False)
    print("PASS: DLNA pause-as-stop releases the single provider slot and preserves the queue; normal pause remains unchanged.")


asyncio.run(main())
