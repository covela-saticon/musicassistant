"""Source-based codec choice for HTTP players and queue transitions."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from music_assistant_models.config_entries import ConfigEntry, ConfigValueOption
from music_assistant_models.enums import ConfigEntryType, ContentType, MediaType
from music_assistant_models.media_items import AudioFormat
from music_assistant_models.player import PlayerMedia

from music_assistant.constants import (
    CONF_OUTPUT_CODEC,
    CONF_PREFER_WAV_FOR_LIVE_SOURCES,
    FLOW_MODE_SAMPLE_RATE_48000,
)
from music_assistant.controllers.streams import StreamsController
from music_assistant.controllers.streams.output_policy import (
    CONF_AUTO_OUTPUT_CODEC,
    CONF_RADIO_OUTPUT_CODEC,
    OUTPUT_AUTO_AAC,
    OUTPUT_AUTO_MP3,
    OUTPUT_PLAYER_DEFAULT,
    OutputPolicy,
    get_http_output_policy,
)
from tests.controllers.streams.test_flow_format import (
    _make_player,
    _make_streamdetails,
    _make_streams_audio,
)


@pytest.mark.parametrize(
    ("media_type", "source", "mode", "radio_mode", "fallback", "expected"),
    [
        (
            MediaType.TRACK,
            ContentType.FLAC,
            OUTPUT_AUTO_AAC,
            "mp3",
            ContentType.MP3,
            ContentType.FLAC,
        ),
        (
            MediaType.TRACK,
            ContentType.MP3,
            OUTPUT_AUTO_AAC,
            OUTPUT_PLAYER_DEFAULT,
            ContentType.FLAC,
            ContentType.MP3,
        ),
        (
            MediaType.TRACK,
            ContentType.AAC,
            OUTPUT_AUTO_AAC,
            OUTPUT_PLAYER_DEFAULT,
            ContentType.FLAC,
            ContentType.AAC,
        ),
        (
            MediaType.TRACK,
            ContentType.AAC,
            OUTPUT_AUTO_MP3,
            OUTPUT_PLAYER_DEFAULT,
            ContentType.FLAC,
            ContentType.MP3,
        ),
        (
            MediaType.TRACK,
            ContentType.FLAC,
            OUTPUT_PLAYER_DEFAULT,
            "mp3",
            ContentType.FLAC,
            ContentType.FLAC,
        ),
        (
            MediaType.RADIO,
            ContentType.AAC,
            OUTPUT_AUTO_AAC,
            OUTPUT_PLAYER_DEFAULT,
            ContentType.FLAC,
            ContentType.AAC,
        ),
        (
            MediaType.RADIO,
            ContentType.FLAC,
            OUTPUT_AUTO_AAC,
            "mp3",
            ContentType.FLAC,
            ContentType.MP3,
        ),
        (
            MediaType.RADIO,
            ContentType.FLAC,
            OUTPUT_PLAYER_DEFAULT,
            OUTPUT_PLAYER_DEFAULT,
            ContentType.FLAC,
            ContentType.FLAC,
        ),
        (
            MediaType.RADIO,
            ContentType.UNKNOWN,
            OUTPUT_AUTO_AAC,
            OUTPUT_PLAYER_DEFAULT,
            ContentType.FLAC,
            ContentType.MP3,
        ),
        (
            MediaType.TRACK,
            ContentType.UNKNOWN,
            OUTPUT_AUTO_AAC,
            OUTPUT_PLAYER_DEFAULT,
            ContentType.FLAC,
            ContentType.FLAC,
        ),
        (
            MediaType.AUDIO_SOURCE,
            ContentType.PCM_S16LE,
            OUTPUT_AUTO_AAC,
            "mp3",
            ContentType.FLAC,
            ContentType.FLAC,
        ),
    ],
)
async def test_http_output_policy(
    media_type: MediaType,
    source: ContentType,
    mode: str,
    radio_mode: str,
    fallback: ContentType,
    expected: ContentType,
) -> None:
    """The actual HTTP stream URL reflects the chosen source codec, not the radio toggle."""
    controller = StreamsController.__new__(StreamsController)
    controller._base_url = "http://mass:8097"
    controller.logger = MagicMock()
    controller.mass = mass = MagicMock()
    player = MagicMock()
    player.config.values = {}
    values = {CONF_OUTPUT_CODEC: fallback.value, CONF_PREFER_WAV_FOR_LIVE_SOURCES: False}
    player.config.get_value.side_effect = lambda key, default=None: values.get(key, default)
    player.flow_mode = True
    player.supports_gapless = True
    mass.players.get_player.return_value = player
    mass.player_queues.get.return_value = SimpleNamespace(
        crossfade_enabled=False, overlay_enabled=False, overlay_source=None
    )
    mass.player_queues.get_item.return_value.streamdetails.audio_format = AudioFormat(
        content_type=source
    )
    mass.config.get_raw_core_config_value.side_effect = lambda domain, key, default=None: (
        {
            CONF_AUTO_OUTPUT_CODEC: mode,
            CONF_RADIO_OUTPUT_CODEC: radio_mode,
        }.get(key, default)
        if domain == "streams"
        else default
    )
    media = PlayerMedia(
        uri="test://item",
        media_type=media_type,
        source_id="queue",
        queue_item_id="item",
        queue_session_id="session",
    )
    url = await controller.resolve_stream_url("kitchen-dlna", media)
    assert url.endswith(f".{expected.value}")
    assert ("/single/" in url) == (media_type in (MediaType.RADIO, MediaType.AUDIO_SOURCE))


def test_aac_detected_in_container_and_unsupported_aac_falls_back() -> None:
    """Prefer the actual codec over its container; never force an unsupported codec."""
    source = AudioFormat(content_type=ContentType.M4A, codec_type=ContentType.AAC)
    assert (
        OutputPolicy(OUTPUT_AUTO_AAC, OUTPUT_PLAYER_DEFAULT, ContentType.FLAC).select(
            MediaType.TRACK, source
        )
        == ContentType.AAC
    )
    policy = OutputPolicy(
        OUTPUT_AUTO_AAC,
        OUTPUT_PLAYER_DEFAULT,
        ContentType.FLAC,
        frozenset({ContentType.FLAC, ContentType.MP3}),
    )
    assert policy.select(MediaType.TRACK, source) == ContentType.MP3
    assert (
        policy.select(
            MediaType.TRACK, AudioFormat(content_type=ContentType.M4A, codec_type=ContentType.ALAC)
        )
        == ContentType.FLAC
    )


async def test_fixed_codec_player_not_overridden() -> None:
    """An HTTP provider with a hidden forced codec keeps it even in automatic mode."""
    mass = MagicMock()
    mass.config.get_raw_core_config_value.return_value = OUTPUT_AUTO_AAC
    player = MagicMock()
    player.config.values = {
        CONF_OUTPUT_CODEC: ConfigEntry(
            key=CONF_OUTPUT_CODEC,
            type=ConfigEntryType.STRING,
            default_value="flac",
            options=[ConfigValueOption("flac")],
            hidden=True,
        )
    }
    policy = get_http_output_policy(mass, player, ContentType.FLAC)
    assert not policy.automatic
    assert (
        policy.select(MediaType.TRACK, AudioFormat(content_type=ContentType.AAC))
        == ContentType.FLAC
    )


@pytest.mark.parametrize(
    ("rate", "expected"), [(44100, 44100), (48000, 48000), (88200, 44100), (96000, 48000)]
)
async def test_single_player_auto_flac_24_bit(rate: int, expected: int) -> None:
    """Auto raises the output depth to 24 and caps FLAC at the compatible rates."""
    audio = _make_streams_audio()
    player = _make_player(supported=[(44100, 24), (48000, 24), (96000, 24)])
    result = await audio.get_output_format(
        "flac", player, rate, 16, MediaType.TRACK, source_based_output=True
    )
    assert (result.content_type, result.sample_rate, result.bit_depth) == (
        ContentType.FLAC,
        expected,
        24,
    )
    legacy = await audio.get_output_format("flac", player, rate, 16, MediaType.TRACK)
    assert legacy.bit_depth == 16


async def test_auto_flac_follows_source_even_with_fixed_flow_rate() -> None:
    """The opt-in FLAC policy follows 44.1/48 kHz rather than a fixed 48 kHz flow."""
    audio = _make_streams_audio()
    player = _make_player(
        supported=[(44100, 24), (48000, 24), (96000, 24)], flow_mode=FLOW_MODE_SAMPLE_RATE_48000
    )
    details = _make_streamdetails(sample_rate=44100, bit_depth=16)
    assert (await audio.select_flow_pcm_format(player, details)).sample_rate == 48000
    assert (
        await audio.select_flow_pcm_format(player, details, automatic_flac=True)
    ).sample_rate == 44100
    assert (
        await audio.select_pcm_format(player, details, crossfade_enabled=False, automatic_flac=True)
    ).sample_rate == 44100


async def test_auto_flac_does_not_invent_24_bit_support() -> None:
    """Devices which only advertise 16-bit playback keep a supported depth."""
    audio = _make_streams_audio()
    player = _make_player(supported=[(44100, 16), (48000, 16)])
    result = await audio.get_output_format(
        "flac", player, 44100, 16, MediaType.TRACK, source_based_output=True
    )
    assert (result.sample_rate, result.bit_depth) == (44100, 16)
