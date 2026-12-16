"""Tests for Frontier Silicon's native player adoption."""

from unittest.mock import AsyncMock, MagicMock

from music_assistant_models.enums import PlaybackState, PlayerFeature

from music_assistant.constants import CONF_HTTP_PROFILE
from music_assistant.providers.dlna.constants import (
    CONF_COMBINE_ARTIST_TITLE,
    CONF_EXPERIMENTAL_LIVE_METADATA,
)
from music_assistant.providers.dlna.player import DLNAPlayer
from music_assistant.providers.frontier_silicon.player import (
    FrontierSiliconPlayer,
    frontier_player_id,
    has_validated_block_profile,
)
from music_assistant.providers.frontier_silicon.provider import can_adopt_renderer


def _renderer() -> MagicMock:
    renderer = MagicMock(spec=DLNAPlayer)
    renderer.frontier_power_state = False
    renderer.frontier_power_reachable = True
    renderer.protocol_parent_id = None
    renderer.state.playback_state = PlaybackState.IDLE
    renderer.state.active_group = None
    renderer.state.synced_to = None
    renderer.provider.domain = "dlna"
    return renderer


def test_only_confirmed_idle_renderer_can_be_adopted() -> None:
    renderer = _renderer()
    assert can_adopt_renderer(renderer, None)
    renderer.state.playback_state = PlaybackState.PLAYING
    assert not can_adopt_renderer(renderer, None)
    renderer.state.playback_state = PlaybackState.IDLE
    renderer.state.active_group = "group"
    assert not can_adopt_renderer(renderer, None)
    renderer.state.active_group = None
    renderer.frontier_power_state = None
    assert not can_adopt_renderer(renderer, None)


def test_existing_native_provider_not_replaced() -> None:
    renderer = _renderer()
    parent = MagicMock()
    parent.provider.domain = "universal_player"
    parent.state.playback_state = PlaybackState.IDLE
    parent.state.active_group = None
    parent.state.synced_to = None
    assert can_adopt_renderer(renderer, parent)
    parent.provider.domain = "other_native_provider"
    assert not can_adopt_renderer(renderer, parent)


def test_id_is_stable_across_uuid_case() -> None:
    assert frontier_player_id("uuid:ABCD") == frontier_player_id("UUID:abcd")


async def test_frontier_power_delegates_to_one_renderer() -> None:
    renderer = _renderer()
    renderer.set_frontier_power = AsyncMock()
    player = object.__new__(FrontierSiliconPlayer)
    player._renderer_id = "own"
    player.mass = MagicMock()
    player.mass.players.get_player.side_effect = lambda pid: renderer if pid == "own" else None
    player._provider = MagicMock()
    player._provider.get_config_value.return_value = True
    player._attr_supported_features = set()
    player._get_protocol_player_with_external_source = MagicMock(return_value=None)
    assert player.available
    assert player.powered is False
    assert PlayerFeature.POWER in player.supported_features
    await player.power(True)
    renderer.set_frontier_power.assert_awaited_once_with(True)


def test_validated_block_profiles() -> None:
    assert has_validated_block_profile("BLOCKC", None)
    assert has_validated_block_profile("", "ir-mmi-FS2026-0500-0792_V2.14.24.EX81323-1A9")
    assert has_validated_block_profile("", "ir-mmi-FS2026-0500-0668_V2.12.23.EX70630-1A7")
    assert not has_validated_block_profile("Other", "ir-mmi-FS2026-0500-1234")
    assert not has_validated_block_profile(None, None)


def test_shared_config_is_scoped_to_own_validated_renderer() -> None:
    player = object.__new__(FrontierSiliconPlayer)
    player._block_profile = True
    player._renderer_id = "own"
    player._provider = MagicMock()
    player._provider.get_config_value.return_value = True
    renderer = _renderer()
    renderer.player_id = "own"
    assert player.get_protocol_config_override(renderer, CONF_HTTP_PROFILE) == (
        "forced_content_length"
    )
    assert player.get_protocol_config_override(renderer, CONF_COMBINE_ARTIST_TITLE) is True
    assert player.get_protocol_config_override(renderer, CONF_EXPERIMENTAL_LIVE_METADATA) is False
    assert player.get_protocol_config_override(renderer, "unrelated") is None
    player._provider.get_config_value.return_value = False
    assert player.get_protocol_config_override(renderer, CONF_HTTP_PROFILE) == "default"
    assert player.get_protocol_config_override(renderer, CONF_COMBINE_ARTIST_TITLE) is False
    renderer.player_id = "other"
    assert player.get_protocol_config_override(renderer, CONF_HTTP_PROFILE) is None
    renderer.player_id = "own"
    player._block_profile = False
    assert player.get_protocol_config_override(renderer, CONF_HTTP_PROFILE) is None
