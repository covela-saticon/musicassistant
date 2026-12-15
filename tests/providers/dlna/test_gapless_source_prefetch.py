"""Tests for bounded live FLAC preparation before a renderer's GET."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import suppress
from unittest.mock import MagicMock, patch

import pytest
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


@pytest.mark.parametrize(
    ("profile", "expected_length", "expected_chunked"),
    [
        ("forced_content_length", 8_538_747_840, False),
        ("chunked", None, True),
        ("no_content_length", None, False),
    ],
)
def test_segment_response_uses_player_http_profile(
    profile: str, expected_length: int | None, expected_chunked: bool
) -> None:
    """Apply the stable live HTTP profile before preparing either HEAD or GET."""
    source = object.__new__(GaplessAudioSource)
    source.player = MagicMock()
    source.player.get_config_value.return_value = profile
    source.output = MagicMock()
    with patch(
        "music_assistant.providers.dlna.gapless_source.calculate_content_length",
        return_value=8_538_747_840,
    ) as calculate:
        response = source._create_response()
    assert response.content_length == expected_length
    assert response.chunked is expected_chunked
    if profile == "forced_content_length":
        calculate.assert_called_once_with(source.output, 12 * 3600)
        assert response.keep_alive is False
    else:
        calculate.assert_not_called()
