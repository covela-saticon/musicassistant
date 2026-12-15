"""Tests for bounded live FLAC preparation before a renderer's GET."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import suppress
from unittest.mock import MagicMock, patch

from music_assistant_models.player import PlayerMedia

from music_assistant.providers.dlna.gapless_source import (
    ENCODED_QUEUE_CHUNKS,
    GaplessAudioSource,
    _Segment,
)


async def test_encoder_can_prepare_before_get_and_preserves_order() -> None:
    """Pre-encoding does not start a second encoder or discard PCM."""
    source = object.__new__(GaplessAudioSource)
    source.player = MagicMock()
    source.pcm = MagicMock()
    source.output = MagicMock()
    source.filter_params = []
    segment = _Segment("http://server/next.flac", PlayerMedia(uri="next"), "next")
    payloads = [bytes([index]) * 32 for index in range(ENCODED_QUEUE_CHUNKS + 2)]

    async def fake_encoder(
        *, audio_input: AsyncGenerator[bytes], **_kwargs: object
    ) -> AsyncGenerator[bytes]:
        async for chunk in audio_input:
            yield chunk

    with (
        patch.object(source, "_active", return_value=True),
        patch(
            "music_assistant.providers.dlna.gapless_source.get_ffmpeg_stream",
            side_effect=fake_encoder,
        ) as encoder,
    ):
        for chunk in payloads:
            segment.queue.put_nowait(chunk)
        segment.queue.put_nowait(None)
        source._start_encoder(segment)
        first_task = segment.encoder_task
        assert first_task is not None
        try:
            async with asyncio.timeout(1):
                await segment.encoded_ready.wait()
                assert not segment.requested
                assert segment.encoded_queue.full()
                assert not first_task.done()
                source._start_encoder(segment)
                assert segment.encoder_task is first_task
                received = []
                while (chunk := await segment.encoded_queue.get()) is not None:
                    received.append(chunk)
                await first_task
                assert received == payloads
                encoder.assert_called_once()
        finally:
            if not first_task.done():
                first_task.cancel()
                with suppress(asyncio.CancelledError):
                    await first_task
