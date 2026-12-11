"""Tests for native UNDOK group detection."""

import asyncio
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from afsapi.api import AFSAPI
from afsapi.exceptions import FSNodeBlockedError, FSNotImplementedError
from music_assistant_models.enums import PlayerFeature
from music_assistant_models.errors import PlayerCommandFailed

from music_assistant.providers.frontier_silicon.player import (
    GROUP_ID,
    GROUP_NAME,
    GROUP_STATE,
    FrontierPlayer,
    GroupRole,
)
from music_assistant.providers.frontier_silicon.provider import (
    GROUP_ADD,
    GROUP_REMOVE,
    FrontierProvider,
)


def _radio(provider: FrontierProvider, name: str, values: dict[str, Any]) -> FrontierPlayer:
    """Create a radio whose group state can change between polls."""
    api = AsyncMock(spec=AFSAPI)
    api.get_power.return_value = True
    api.get_volume.return_value = 10
    api.get_volume_steps.return_value = 20

    def get_node(endpoint: Any) -> Any:
        if endpoint.path not in values:
            raise FSNotImplementedError
        value = values[endpoint.path]
        if isinstance(value, Exception):
            raise value
        return value

    api.get.side_effect = get_node
    return FrontierPlayer(provider, name, api, "http://radio/device", name, None)


async def test_existing_groups_follow_undok_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refresh existing group members, leader name and standalone state from FSAPI."""
    monkeypatch.setattr(FrontierPlayer, "update_state", MagicMock())
    provider = cast("Any", FrontierProvider.__new__(FrontierProvider))
    provider.mass = MagicMock()
    provider.config = MagicMock(instance_id="frontier")
    provider.logger = MagicMock()

    leader_values = {
        GROUP_ID.path: "group-a",
        GROUP_STATE.path: GroupRole.SERVER,
        GROUP_NAME.path: "Downstairs",
    }
    client_values = {GROUP_ID.path: "group-a", GROUP_STATE.path: GroupRole.CLIENT}
    leader = _radio(provider, "kitchen", leader_values)
    client = _radio(provider, "living-room", client_values)
    standalone = _radio(provider, "office", {})
    provider.mass.players.iter_players.side_effect = lambda **_: iter([leader, client, standalone])

    await leader.poll()
    await client.poll()
    await standalone.poll()

    assert (leader.group_members, leader.name, client.synced_to) == (
        ["kitchen", "living-room"],
        "Downstairs",
        "kitchen",
    )
    assert leader.default_output_protocol_domain == "dlna"
    assert PlayerFeature.PLAY_MEDIA not in leader.supported_features
    assert standalone.available
    assert not standalone.group_members

    leader_values[GROUP_STATE.path] = FSNodeBlockedError()
    await leader.poll()
    assert leader.group_members == ["kitchen", "living-room"]

    client_values[GROUP_STATE.path] = 0
    leader_values[GROUP_STATE.path] = 0
    await client.poll()
    await leader.poll()

    assert not leader.group_members
    assert client.synced_to is None
    assert leader.name == "kitchen"
    assert leader.default_output_protocol_domain is None
    assert PlayerFeature.PLAY_MEDIA in leader.supported_features


@pytest.mark.parametrize("already_grouped", [False, True])
async def test_only_existing_groups_can_be_edited(
    monkeypatch: pytest.MonkeyPatch, already_grouped: bool
) -> None:
    """Only send membership commands for a group that already exists."""
    monkeypatch.setattr(FrontierPlayer, "update_state", MagicMock())
    provider = cast("Any", FrontierProvider.__new__(FrontierProvider))
    provider.mass = MagicMock()
    provider.config = MagicMock(instance_id="frontier")
    provider.logger = MagicMock()
    provider._group_lock = asyncio.Lock()

    leader_values = {GROUP_STATE.path: GroupRole.NONE}
    if already_grouped:
        leader_values.update(
            {GROUP_STATE.path: GroupRole.SERVER, GROUP_ID.path: "1", GROUP_NAME.path: "Downstairs"}
        )
    client_values = {GROUP_STATE.path: GroupRole.NONE}
    leader = _radio(provider, "frontier_radio-a", leader_values)
    client = _radio(provider, "frontier_radio-b", client_values)
    players = {radio.player_id: radio for radio in (leader, client)}
    provider.mass.players.get_player.side_effect = players.get
    provider.mass.players.iter_players.side_effect = lambda **_: iter(players.values())

    def apply_command(endpoint: Any, _value: str) -> bool:
        if endpoint == GROUP_ADD:
            client_values.update({GROUP_STATE.path: GroupRole.CLIENT, GROUP_ID.path: "1"})
        elif endpoint == GROUP_REMOVE:
            client_values[GROUP_STATE.path] = GroupRole.NONE
        return True

    set_command = cast("AsyncMock", leader.api.set)
    set_command.side_effect = apply_command
    if not already_grouped:
        with pytest.raises(PlayerCommandFailed, match="Create the group in UNDOK first"):
            await leader.set_members(player_ids_to_add=[client.player_id])
        set_command.assert_not_awaited()
        assert not leader.group_members
        return

    await leader.set_members(player_ids_to_add=[client.player_id])
    assert set_command.await_args_list == [call(GROUP_ADD, "RADIO-B")]
    assert leader.group_members == list(players)
    assert leader.name == "Downstairs"
    await leader.set_members(player_ids_to_remove=[client.player_id])
    set_command.assert_awaited_with(GROUP_REMOVE, "RADIO-B")
    assert not leader.group_members
