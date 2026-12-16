"""Exercise native Frontier power and Universal Groups in the Stable runtime."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

from music_assistant_models.constants import PLAYER_CONTROL_NATIVE
from music_assistant_models.enums import PlaybackState, PlayerFeature, PlayerType

from music_assistant.providers.dlna.frontier_power import FrontierPowerClient, parse_response
from music_assistant.providers.dlna.player import DLNAPlayer
from music_assistant.providers.universal_player.player import UniversalPlayer
from music_assistant.providers.universal_group.player import UniversalGroupPlayer


def check_frontier() -> None:
    session = MagicMock()
    vr = FrontierPowerClient.from_renderer(
        session, "Frontier Silicon Ltd", "http://192.168.7.40:8080/dd.xml"
    )
    block = FrontierPowerClient.from_renderer(
        session, " ", "http://192.168.7.31:8080/dd.xml", model="BLOCKC"
    )
    assert vr and block
    assert FrontierPowerClient.from_renderer(
        session, "Other", "http://192.168.7.31:8080/dd.xml"
    ) is None
    assert parse_response(
        b"<fsapiResponse><status>FS_OK</status><value><u8>0</u8></value></fsapiResponse>",
        read_state=True,
    ) is False
    assert parse_response(
        b"<fsapiResponse><status>FS_OK</status><value><u8>1</u8></value></fsapiResponse>",
        read_state=True,
    ) is True
    assert hasattr(DLNAPlayer, "set_frontier_power")
    assert hasattr(UniversalPlayer, "power")


async def check_group() -> None:
    group = object.__new__(UniversalGroupPlayer)
    group._player_id = "test_group"
    group._cache = {}
    group._config = MagicMock()
    group._config.get_value.return_value = False
    group.mass = MagicMock()
    group.logger = MagicMock()
    group._attr_static_group_members = ["a", "b"]
    group._attr_group_members = ["a", "b"]
    group._attr_powered = None
    group._state = MagicMock(playback_state=PlaybackState.IDLE)
    group.stream = None
    group._idle_grace_task = None
    group.refresh_state = MagicMock()
    group.mass.config.get_raw_player_config_value.return_value = None

    def member(on):
        item = MagicMock(type=PlayerType.PLAYER)
        item.state.powered = on
        item.state.available = True
        item.state.enabled = True
        item.state.power_control = PLAYER_CONTROL_NATIVE
        item.state.supported_features = {PlayerFeature.POWER}
        return item

    members = {"a": member(True), "b": member(False)}
    group.mass.players.get_player.side_effect = members.get
    lock = AsyncMock()
    lock.__aenter__.return_value = None
    lock.__aexit__.return_value = False
    group.mass.players.get_player_lock.return_value = lock
    group.mass.players.get_group_and_player_lock.return_value = lock

    async def command(member_id, powered, *, skip_auto_play):
        assert skip_auto_play
        members[member_id].state.powered = powered

    group.mass.players._handle_cmd_power = AsyncMock(side_effect=command)
    assert PlayerFeature.POWER in group.supported_features
    assert group.physical_group_power
    assert group.powered is False
    await group.power(True)
    group.mass.players._handle_cmd_power.assert_awaited_once_with(
        "b", True, skip_auto_play=True
    )
    assert group.powered is True
    assert not group.is_active_session
    group.mass.players._handle_cmd_power.reset_mock()
    await group.power(False)
    assert group.mass.players._handle_cmd_power.await_count == 2
    assert group.powered is False
    assert not group.is_active_session
    members["a"].state.powered = True
    members["b"].state.powered = True
    assert group.powered is True
    members["b"].state.powered = False
    assert group.powered is False
    assert members["a"].state.powered is True


check_frontier()
asyncio.run(check_group())
print("Frontier native power and Universal Group regression checks passed")
