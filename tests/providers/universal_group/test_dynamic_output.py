"""Regression tests for the optional dynamic format in the original UGP."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from music_assistant_models.config_entries import PlayerConfig
from music_assistant_models.enums import ContentType, MediaType, PlaybackState

from music_assistant.constants import (
    CONF_DYNAMIC_GROUP_MEMBERS,
    CONF_FLOW_MODE_SAMPLE_RATE,
    CONF_GROUP_MEMBERS,
    FLOW_MODE_SAMPLE_RATE_BIT_PERFECT,
)
from music_assistant.controllers.streams.output_policy import (
    CONF_AUTO_OUTPUT_CODEC,
    CONF_RADIO_OUTPUT_CODEC,
    OUTPUT_AUTO_AAC,
    OUTPUT_AUTO_MP3,
    OUTPUT_PLAYER_DEFAULT,
)
from music_assistant.models.player import PlayerMedia
from music_assistant.providers.universal_group.constants import (
    CONF_UGP_OUTPUT_FORMAT,
    UGP_OUTPUT_FLAC_44100_16,
    UGP_OUTPUT_FLAC_48000_24,
    UGP_OUTPUT_FLAC_DYNAMIC_24,
    UGP_OUTPUT_MP3,
)
from music_assistant.providers.universal_group.player import UniversalGroupPlayer
from tests.controllers.streams.test_flow_format import (
    _make_queue_track,
    _make_streamdetails,
    _make_streams_audio,
)
from tests.providers.universal_group.test_universal_group import _make_mock_mass, _make_mock_player


def _make_covela(
    group_option: str = UGP_OUTPUT_FLAC_DYNAMIC_24, dynamic_members: bool = False
) -> tuple[UniversalGroupPlayer, MagicMock]:
    """Make a Covela group with two compatible players."""
    mass = _make_mock_mass()
    provider = MagicMock()
    provider.domain = "universal_group"
    provider.instance_id = provider.domain
    provider.name = "Universal Group Player"
    provider.mass = mass
    mass.config.get_base_player_config.return_value.get_value = MagicMock(
        side_effect=lambda key, default=None: {
            CONF_DYNAMIC_GROUP_MEMBERS: dynamic_members,
            CONF_FLOW_MODE_SAMPLE_RATE: FLOW_MODE_SAMPLE_RATE_BIT_PERFECT,
            CONF_UGP_OUTPUT_FORMAT: group_option,
        }.get(key, default)
    )
    player = UniversalGroupPlayer(provider, "ugp_covela_test")
    return player, mass


async def test_config_retains_the_original_group_format_choices() -> None:
    """Existing formats and member selection remain available alongside the new option."""
    player, _ = _make_covela()
    entries = {entry.key: entry for entry in await player.get_config_entries()}
    assert {opt.value for opt in entries[CONF_UGP_OUTPUT_FORMAT].options} == {
        UGP_OUTPUT_MP3,
        UGP_OUTPUT_FLAC_44100_16,
        UGP_OUTPUT_FLAC_48000_24,
        UGP_OUTPUT_FLAC_DYNAMIC_24,
    }
    assert CONF_GROUP_MEMBERS in entries
    assert entries[CONF_FLOW_MODE_SAMPLE_RATE].hidden
    assert entries[CONF_FLOW_MODE_SAMPLE_RATE].default_value == FLOW_MODE_SAMPLE_RATE_BIT_PERFECT
    assert player.get_supported_sample_rates() == [(44100, 24), (48000, 24)]


@pytest.mark.parametrize(
    ("option", "expected_rates"),
    [
        (UGP_OUTPUT_MP3, [(44100, 16)]),
        (UGP_OUTPUT_FLAC_44100_16, [(44100, 16)]),
        (UGP_OUTPUT_FLAC_48000_24, [(48000, 24)]),
        (UGP_OUTPUT_FLAC_DYNAMIC_24, [(44100, 24), (48000, 24)]),
    ],
)
async def test_existing_group_config_switches_formats(
    option: str, expected_rates: list[tuple[int, int]]
) -> None:
    """Saving a format in the normal group config retains members and refreshes rates."""
    player, mass = _make_covela()
    mass.players.all_players.return_value = [_make_mock_player("m1"), _make_mock_player("m2")]
    entries = await player.get_config_entries()
    # Parse the same config shape used for existing native Universal Groups.
    config = PlayerConfig.parse(
        entries,
        {
            "provider": "universal_group",
            "player_id": player.player_id,
            "values": {CONF_UGP_OUTPUT_FORMAT: option, CONF_GROUP_MEMBERS: ["m1", "m2"]},
        },
    )
    assert isinstance(config, PlayerConfig)
    assert config.get_value(CONF_FLOW_MODE_SAMPLE_RATE) == FLOW_MODE_SAMPLE_RATE_BIT_PERFECT
    player.set_config(config)
    await player.on_config_updated()
    assert player._attr_static_group_members == ["m1", "m2"]
    assert player.get_supported_sample_rates() == expected_rates
    mode, rates = _make_streams_audio()._flow_restart_context(player.player_id, player)
    assert mode == FLOW_MODE_SAMPLE_RATE_BIT_PERFECT
    assert rates == [rate for rate, _ in expected_rates]


@pytest.mark.parametrize("rates", [(44100, 48000, 44100), (48000, 44100, 48000)])
async def test_same_group_format_in_both_directions(rates: tuple[int, ...]) -> None:  # noqa: PLR0915
    """The stable flow selector drives a common 24-bit FLAC format for both members."""
    player, mass = _make_covela()
    members = [_make_mock_player("m1"), _make_mock_player("m2")]
    player._attr_static_group_members = ["m1", "m2"]
    mass.players.get_player.side_effect = lambda pid, *_a, **_kw: {
        **{m.player_id: m for m in members},
        player.player_id: player,
    }.get(pid)
    mass.players.iter_group_members.side_effect = lambda *_a, **_kw: iter(members)
    audio = _make_streams_audio()
    mass.streams.audio = audio
    mass.player_queues.get.return_value = None
    previous_url = None

    for rate in rates:
        item = MagicMock()
        item.streamdetails = _make_streamdetails(sample_rate=rate, bit_depth=16)
        mass.player_queues.get_item.return_value = item
        mass.players._handle_play_media.reset_mock()
        with patch.object(player, "update_state"):
            await player.play_media(
                PlayerMedia(
                    uri="track://test",
                    source_id="queue",
                    queue_item_id="item",
                    queue_session_id=str(rate),
                    media_type=MediaType.TRACK,
                )
            )
        assert player.stream is not None
        assert player.stream.base_pcm_format.sample_rate == rate
        assert mass.players._handle_play_media.await_count == 2
        urls = [call.args[1].uri for call in mass.players._handle_play_media.await_args_list]
        assert all(urlsplit(url).path.endswith(".flac") for url in urls)
        tokens = {parse_qs(urlsplit(url).query)["session"][0] for url in urls}
        assert len(tokens) == 1
        assert {parse_qs(urlsplit(url).query)["player_id"][0] for url in urls} == {"m1", "m2"}
        if previous_url:
            stale = make_mocked_request(
                "GET", urlsplit(previous_url).path + "?" + urlsplit(previous_url).query
            )
            with pytest.raises(web.HTTPNotFound):
                await player._serve_ugp_stream(stale)
        previous_url = urls[0]

        # Inspect the real HTTP handler's encoder arguments for both members.
        stream = MagicMock()
        stream.done = False
        stream.base_pcm_format = player.stream.base_pcm_format
        stream.input_format = stream.base_pcm_format

        async def chunks(*_args: object, **_kwargs: object) -> AsyncGenerator[bytes]:
            yield b"flac"

        stream.get_stream.side_effect = chunks
        original_stream = player.stream
        player.stream = stream
        audio.get_player_output_plan = MagicMock(return_value=None)  # type: ignore[method-assign]
        for url in urls:
            parsed = urlsplit(url)
            request = make_mocked_request("GET", parsed.path + "?" + parsed.query)
            with (
                patch.object(web.StreamResponse, "prepare", AsyncMock()),
                patch.object(web.StreamResponse, "write", AsyncMock()),
            ):
                await player._serve_ugp_stream(request)
            output = stream.get_stream.call_args.args[0]
            assert output.content_type == ContentType.FLAC
            assert output.bit_depth == 24
            assert output.sample_rate == rate
        player.stream = original_stream

        next_rate = 48000 if rate == 44100 else 44100
        assert audio._flow_stream_needs_restart(
            _make_queue_track(rate=next_rate),
            player.stream.base_pcm_format,
            [44100, 48000],
            FLOW_MODE_SAMPLE_RATE_BIT_PERFECT,
            False,
        )
        assert not audio._flow_stream_needs_restart(
            _make_queue_track(rate=rate),
            player.stream.base_pcm_format,
            [44100, 48000],
            FLOW_MODE_SAMPLE_RATE_BIT_PERFECT,
            False,
        )


async def test_completed_flow_waits_for_last_member() -> None:
    """An earlier-idle member must not cause a premature group restart."""
    player, mass = _make_covela()
    player.stream = MagicMock(done=True)
    member1 = _make_mock_player("m1", playback_state=PlaybackState.IDLE)
    member2 = _make_mock_player("m2", playback_state=PlaybackState.PLAYING)
    mass.players.iter_group_members.side_effect = lambda *_a, **_kw: iter([member1, member2])
    with (
        patch.object(player, "update_state"),
        patch.object(player, "_schedule_idle_grace_timer") as grace,
    ):
        player._set_attributes()
        assert player.playback_state == PlaybackState.PLAYING
        assert player.is_active_session
        grace.assert_not_called()
        member2.state.playback_state = PlaybackState.IDLE
        player._set_attributes()
        assert player._attr_playback_state == PlaybackState.IDLE
        grace.assert_called_once()


@pytest.mark.parametrize("group_option", [UGP_OUTPUT_FLAC_DYNAMIC_24, UGP_OUTPUT_MP3])
async def test_auto_output_group_transitions(group_option: str) -> None:
    """Every member gets the same AAC, MP3 or FLAC selected for a new session."""
    player, mass = _make_covela(group_option, dynamic_members=True)
    members = [_make_mock_player("m1"), _make_mock_player("m2"), _make_mock_player("m3")]
    player._attr_static_group_members = ["m1", "m2"]
    mass.players.get_player.side_effect = lambda pid, *_a, **_kw: {
        **{m.player_id: m for m in members},
        player.player_id: player,
    }.get(pid)
    mass.players.iter_group_members.side_effect = lambda *_a, **_kw: iter(members[:2])
    settings = {
        CONF_AUTO_OUTPUT_CODEC: OUTPUT_AUTO_AAC,
        CONF_RADIO_OUTPUT_CODEC: OUTPUT_PLAYER_DEFAULT,
    }
    mass.config.get_raw_core_config_value.side_effect = lambda domain, key, default=None: (
        settings.get(key, default) if domain == "streams" else default
    )
    audio = _make_streams_audio()
    mass.streams.audio = audio
    mass.player_queues.get.return_value = None
    old_url = None
    for source, media_type, auto, radio, rate, expected in (
        (
            ContentType.MP3,
            MediaType.RADIO,
            OUTPUT_AUTO_AAC,
            OUTPUT_PLAYER_DEFAULT,
            44100,
            ContentType.MP3,
        ),
        (
            ContentType.AAC,
            MediaType.RADIO,
            OUTPUT_AUTO_AAC,
            OUTPUT_PLAYER_DEFAULT,
            48000,
            ContentType.AAC,
        ),
        (ContentType.FLAC, MediaType.TRACK, OUTPUT_AUTO_AAC, "mp3", 48000, ContentType.FLAC),
        (
            ContentType.AAC,
            MediaType.TRACK,
            OUTPUT_AUTO_MP3,
            OUTPUT_PLAYER_DEFAULT,
            44100,
            ContentType.MP3,
        ),
        (
            ContentType.FLAC,
            MediaType.TRACK,
            OUTPUT_AUTO_AAC,
            OUTPUT_PLAYER_DEFAULT,
            44100,
            ContentType.FLAC,
        ),
    ):
        settings[CONF_AUTO_OUTPUT_CODEC] = auto
        settings[CONF_RADIO_OUTPUT_CODEC] = radio
        details = _make_streamdetails(sample_rate=rate, bit_depth=16, media_type=media_type)
        details.audio_format.content_type = source
        mass.player_queues.get_item.return_value.streamdetails = details
        mass.players._handle_play_media.reset_mock()
        with patch.object(player, "update_state"):
            await player.play_media(
                PlayerMedia(
                    uri="test://item",
                    source_id="queue",
                    queue_item_id="item",
                    media_type=media_type,
                    queue_session_id=f"{source}-{media_type}",
                )
            )
            await player.set_members(player_ids_to_add=["m3"])
        urls = [call.args[1].uri for call in mass.players._handle_play_media.await_args_list]
        assert len(urls) == 3
        assert all(urlsplit(url).path.endswith(f".{expected.value}") for url in urls)
        assert len({parse_qs(urlsplit(url).query)["session"][0] for url in urls}) == 1
        if old_url:
            parsed = urlsplit(old_url)
            with pytest.raises(web.HTTPNotFound):
                await player._serve_ugp_stream(
                    make_mocked_request("GET", parsed.path + "?" + parsed.query)
                )
        old_url = urls[0]
        assert player.stream is not None
        original_stream = player.stream
        fake_stream = MagicMock(
            done=False,
            base_pcm_format=original_stream.base_pcm_format,
            input_format=original_stream.input_format,
        )

        async def chunks(*_args: object, **_kwargs: object) -> AsyncGenerator[bytes]:
            yield b"audio"

        fake_stream.get_stream.side_effect = chunks
        player.stream = fake_stream
        audio.get_player_output_plan = MagicMock(return_value=None)  # type: ignore[method-assign]
        for url in urls:
            parsed = urlsplit(url)
            with (
                patch.object(web.StreamResponse, "prepare", AsyncMock()),
                patch.object(web.StreamResponse, "write", AsyncMock()),
            ):
                await player._serve_ugp_stream(
                    make_mocked_request("GET", parsed.path + "?" + parsed.query)
                )
            output = fake_stream.get_stream.call_args.args[0]
            assert output.content_type == expected
            assert output.sample_rate == rate
            assert output.bit_depth == (24 if expected == ContentType.FLAC else 16)
        player.stream = original_stream
