"""Tests for native UNDOK group detection."""

from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock

from afsapi.api import AFSAPI
from afsapi.exceptions import FSNotImplementedError

from music_assistant.providers.frontier_silicon.player import (
    GROUP_ID,
    GROUP_NAME,
    GROUP_STATE,
    FrontierPlayer,
    GroupRole,
)
from music_assistant.providers.frontier_silicon.provider import FrontierProvider

if TYPE_CHECKING:
    import pytest


def _radio(provider: FrontierProvider, name: str, values: dict[str, Any]) -> FrontierPlayer:
    """Create a radio whose group state can change between polls."""
    api = AsyncMock(spec=AFSAPI)
    api.get_power.return_value = True
    api.get_volume.return_value = 10
    api.get_volume_steps.return_value = 20

    def get_node(endpoint: Any) -> Any:
        if endpoint.path not in values:
            raise FSNotImplementedError
        return values[endpoint.path]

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
    assert standalone.available
    assert not standalone.group_members

    client_values[GROUP_STATE.path] = 0
    leader_values[GROUP_STATE.path] = 0
    await client.poll()
    await leader.poll()

    assert not leader.group_members
    assert client.synced_to is None
    assert leader.name == "kitchen"
