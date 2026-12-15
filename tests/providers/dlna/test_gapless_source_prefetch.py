"""Tests for bounded live FLAC preparation before a renderer's GET."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import suppress
from unittest.mock import MagicMock, patch

import pytest
from music_assistant_models.enums import ContentType, MediaType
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
    source.group_stream = None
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
    source.group = None
    source.group_stream = None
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


async def test_group_member_reuses_pinned_multiplexer() -> None:
    """Group members subscribe to the group PCM instead of claiming the provider again."""
    from music_assistant.providers.universal_group.player import UniversalGroupPlayer

    player = MagicMock()
    player.player_id = "block"
    player.protocol_parent_id = None
    player.get_config_value.return_value = "forced_content_length"
    group = MagicMock(spec=UniversalGroupPlayer)
    group.group_members = ["block", "other"]
    group.stream = MagicMock()
    group.stream.done = False
    group.stream.session_id = "session"
    group.stream.queue_id = "group"
    output = MagicMock(content_type=ContentType.FLAC, bit_depth=24)
    group.get_session_output_format.return_value = (output, "flac")
    player.mass.players.get_player.return_value = group
    player.mass.players.get_audio_source_session.return_value = None
    media = PlayerMedia(
        uri="http://server/ugp/group.flac?player_id=block",
        media_type=MediaType.FLOW_STREAM,
        source_id="group",
        queue_session_id="session",
        custom_data={
            "ugp_player_id": "group",
            "ugp_gapless_initial": True,
            "ugp_queue_item_id": "item-1",
        },
    )
    with patch.object(GaplessAudioSource, "__init__", return_value=None) as init:
        assert await GaplessAudioSource._create_group_member(player, media, media.uri)
        assert init.call_args.kwargs["group_stream"] is group.stream
        assert init.call_args.args[2:4] == (None, None)
        assert init.call_args.args[4] is group.stream.base_pcm_format
        assert init.call_args.args[5] is output
        # The late join and unsupported codecs keep the original group stream.
        media.custom_data["ugp_gapless_initial"] = False
        assert await GaplessAudioSource._create_group_member(player, media, media.uri) is None
        media.custom_data["ugp_gapless_initial"] = True
        output.content_type = ContentType.MP3
        assert await GaplessAudioSource._create_group_member(player, media, media.uri) is None
        init.assert_called_once()
    player.mass.streams.get_stream.assert_not_called()


def test_group_position_does_not_reset_at_title_change() -> None:
    """Group queue timing remains cumulative even as the renderer changes URI."""
    source = object.__new__(GaplessAudioSource)
    source.output = MagicMock(sample_rate=48000)
    source._group_positions = {"first": 0, "second": 48000 * 25}
    assert source.group_elapsed_time("first", 12.5) == 12.5
    assert source.group_elapsed_time("second", 1.5) == 26.5


def test_group_forced_length_uses_existing_group_profile() -> None:
    """Preserve the forced HTTP length and explicitly close each segment at EOF."""
    source = object.__new__(GaplessAudioSource)
    source.player = MagicMock()
    source.group = MagicMock()
    source.group_stream = MagicMock()
    source.output = MagicMock()
    source.player.get_config_value.return_value = "forced_content_length"
    with patch(
        "music_assistant.providers.dlna.gapless_source.calculate_content_length",
        return_value=8_538_747_840,
    ) as calculate:
        response = source._create_response()
    calculate.assert_called_once_with(source.output, 12 * 3600)
    assert response.content_length == 8_538_747_840
    assert response.keep_alive is False


async def test_group_producer_has_one_subscription_and_preserves_pcm() -> None:
    """Closing individual FLAC files does not reopen or duplicate the group audio."""
    source = object.__new__(GaplessAudioSource)
    source.player = MagicMock()
    source.mass = MagicMock()
    source.session = None
    source.group_stream = MagicMock()
    source.group = MagicMock()
    source.pcm = MagicMock(channels=2, bit_depth=32)
    source.first = _Segment("first", PlayerMedia(uri="first"), "first")
    source.first.finished.set()
    source._stage_task = None
    source.ready = asyncio.Event()
    source._staging_failed = False
    source.closed = False

    async def raw() -> AsyncGenerator[bytes]:
        yield b"123"
        yield b"4567890123456"

    source.group_stream.subscribe_raw.side_effect = raw
    with (
        patch.object(source, "_active", return_value=True),
        patch.object(source, "close"),
    ):
        await source._produce()
    assert await source.first.queue.get() == b"1234567890123456"
    assert await source.first.queue.get() is None
    source.mass.streams.get_stream.assert_not_called()
    source.group_stream.subscribe_raw.assert_called_once()


def test_group_queue_title_version_is_not_a_new_track() -> None:
    """A new queue session must not split its first item for a version suffix."""
    source = object.__new__(GaplessAudioSource)
    source.group = MagicMock()
    source.group_stream = MagicMock(queue_id="group")
    source.session = None
    source.media = PlayerMedia(uri="group", title="Reverence", queue_item_id="item-1")
    source._last_group_media = source.media
    source._last_group_item_id = "item-1"
    source._group_initial_item_seen = False
    source.group.state.current_media = PlayerMedia(
        uri="old", title="Previous", source_id="group", queue_item_id="old-item",
    )
    assert source._metadata() is source.media
    source.group.state.current_media = PlayerMedia(
        uri="new", title="Reverence (Radio Edit)", source_id="group",
        queue_item_id="item-1",
    )
    assert source._metadata() is source.media
    source.group.state.current_media = PlayerMedia(
        uri="next", title="Next song", source_id="group", queue_item_id="item-2",
        duration=180, elapsed_time=1,
    )
    updated = source._metadata()
    assert updated.title == "Next song"
    assert updated.queue_item_id == "item-2"
    assert source._metadata() is updated


async def test_group_gapless_requires_separate_opt_in() -> None:
    """The existing single-player option must not affect regular group playback."""
    from music_assistant.providers.dlna.constants import CONF_EXPERIMENTAL_GAPLESS_SOURCE

    player = MagicMock()
    player.get_config_value.side_effect = lambda key, default: key == CONF_EXPERIMENTAL_GAPLESS_SOURCE
    media = PlayerMedia(uri="group", media_type=MediaType.FLOW_STREAM)
    with patch.object(GaplessAudioSource, "_create_group_member") as create_group:
        assert await GaplessAudioSource.create(player, media, media.uri) is None
        create_group.assert_not_called()
