"""Tests for Frontier Silicon's native player adoption."""

from unittest.mock import AsyncMock, MagicMock

from music_assistant_models.enums import PlaybackState, PlayerFeature

from music_assistant.providers.dlna.player import DLNAPlayer
from music_assistant.providers.frontier_silicon.player import (
    FrontierSiliconPlayer,
    frontier_player_id,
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
