"""Tests for the global internet radio output format override."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from music_assistant_models.enums import MediaType
from music_assistant_models.player import PlayerMedia

from music_assistant.constants import (
    CONF_OUTPUT_CODEC,
    CONF_PREFER_WAV_FOR_LIVE_SOURCES,
)
from music_assistant.controllers.streams import StreamsController
from music_assistant.controllers.streams.constants import (
    CONF_RADIO_OUTPUT_CODEC,
    RADIO_OUTPUT_PLAYER_DEFAULT,
)


def _controller(output_codec: str, prefer_wav_for_live_sources: bool) -> StreamsController:
    """Return a streams controller with one configured HTTP player."""
    controller = StreamsController.__new__(StreamsController)
    controller._base_url = "http://mass:8097"
    controller.mass = mass = MagicMock()
    player = MagicMock()
    values = {
        CONF_OUTPUT_CODEC: output_codec,
        CONF_PREFER_WAV_FOR_LIVE_SOURCES: prefer_wav_for_live_sources,
    }
    player.config.get_value.side_effect = lambda key, default=None: values.get(key, default)
    player.flow_mode = False
    player.supports_gapless = True
    mass.players.get_player.return_value = player
    mass.player_queues.get.return_value = SimpleNamespace(
        crossfade_enabled=False,
        overlay_enabled=False,
        overlay_source=None,
    )
    return controller


def _media(media_type: MediaType) -> PlayerMedia:
    """Return queue media with the data needed to resolve its stream URL."""
    return PlayerMedia(
        uri="fake_plugin://audio_source/main",
        media_type=media_type,
        source_id="queue-1",
        queue_item_id="item-1",
        queue_session_id="session-1",
    )


@pytest.mark.parametrize("setting", [RADIO_OUTPUT_PLAYER_DEFAULT, "mp3"])
@pytest.mark.parametrize("media_type", [MediaType.RADIO, MediaType.TRACK, MediaType.AUDIO_SOURCE])
async def test_global_radio_codec(setting: str, media_type: MediaType) -> None:
    """Only radio playback overrides the player's configured lossless codec."""
    controller = _controller("flac", False)
    with patch.object(
        controller.mass.config,
        "get_raw_core_config_value",
        side_effect=lambda domain, key, default=None: (
            setting if domain == "streams" and key == CONF_RADIO_OUTPUT_CODEC else default
        ),
    ):
        url = await controller.resolve_stream_url("player-1", _media(media_type))
    expected = "mp3" if setting == "mp3" and media_type == MediaType.RADIO else "flac"
    assert url.endswith(f".{expected}")


async def test_radio_override_preserves_group_url_and_wav_live_source() -> None:
    """Already resolved group URLs and the live source WAV preference are not rewritten."""
    controller = _controller("flac", True)
    group_media = _media(MediaType.FLOW_STREAM)
    group_media.uri = "http://mass:8097/ugp/group.flac?player_id=player-1"
    with patch.object(controller.mass.config, "get_raw_core_config_value", return_value="mp3"):
        assert await controller.resolve_stream_url("player-1", group_media) == group_media.uri
        assert (
            await controller.resolve_stream_url("player-1", _media(MediaType.AUDIO_SOURCE))
        ).endswith(".wav")
