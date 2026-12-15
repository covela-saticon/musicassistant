"""Tests for automatically detected, native Frontier Silicon power control."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from music_assistant_models.enums import PlayerFeature

from music_assistant.providers.dlna.frontier_power import (
    FrontierPowerClient,
    FrontierPowerError,
    parse_response,
)
from music_assistant.providers.universal_player.player import UniversalPlayer


def test_frontier_renderer_discovery() -> None:
    session = MagicMock()
    client = FrontierPowerClient.from_renderer(
        session, "Frontier Silicon Ltd", "http://192.168.7.40:8080/dd.xml"
    )
    assert client is not None
    assert client.ip == "192.168.7.40"
    for manufacturer, url in (
        ("Other Vendor", "http://192.168.7.40:8080/dd.xml"),
        ("Frontier Silicon Ltd", "http://8.8.8.8/dd.xml"),
        ("Frontier Silicon Ltd", "http://127.0.0.1/dd.xml"),
    ):
        assert FrontierPowerClient.from_renderer(session, manufacturer, url) is None
    session.get.assert_not_called()


def test_block_c_with_empty_manufacturer() -> None:
    session = MagicMock()
    client = FrontierPowerClient.from_renderer(
        session, " ", "http://192.168.7.31:8080/dd.xml", model="BLOCKC"
    )
    assert client is not None
    assert client.ip == "192.168.7.31"
    assert FrontierPowerClient.from_renderer(
        session, " ", "http://192.168.7.31:8080/dd.xml", model="Other"
    ) is None
    assert FrontierPowerClient.from_renderer(
        session, " ", "http://8.8.8.8:8080/dd.xml", model="BLOCKC"
    ) is None
    session.get.assert_not_called()


def test_frontier_firmware_with_unbranded_model() -> None:
    session = MagicMock()
    client = FrontierPowerClient.from_renderer(
        session,
        "",
        "http://192.168.7.31:8080/dd.xml",
        model="Other",
        model_description="ir-mmi-FS2026-0500-0668_V2.12.23.EX70630-1A7",
    )
    assert client is not None
    assert client.ip == "192.168.7.31"
    session.get.assert_not_called()


async def test_exact_native_http_commands() -> None:
    session = MagicMock()
    response = MagicMock(status=200)
    session.get.return_value.__aenter__ = AsyncMock(return_value=response)
    session.get.return_value.__aexit__ = AsyncMock(return_value=False)
    payloads = iter((
        b"<fsapiResponse><status>FS_OK</status><value><u8>0</u8></value></fsapiResponse>",
        b"<fsapiResponse><status>FS_OK</status></fsapiResponse>",
        b"<fsapiResponse><status>FS_OK</status><value><u8>1</u8></value></fsapiResponse>",
    ))

    async def chunks():
        yield next(payloads)

    response.content.iter_chunked.side_effect = lambda _: chunks()
    client = FrontierPowerClient.from_renderer(
        session, "Frontier Silicon Ltd", "http://192.168.7.40:8080/dd.xml"
    )
    assert client is not None
    assert await client.get_power() is False
    assert await client.set_power(True) is True
    read, command, verify = session.get.call_args_list
    assert read.args == verify.args == ("http://192.168.7.40/fsapi/GET/netRemote.sys.power",)
    assert read.kwargs["params"] == verify.kwargs["params"] == {"pin": "1234"}
    assert command.args == ("http://192.168.7.40/fsapi/SET/netRemote.sys.power",)
    assert command.kwargs["params"] == {"pin": "1234", "value": "1"}
    assert not command.kwargs["allow_redirects"]


def test_invalid_response_not_treated_as_power_off() -> None:
    with pytest.raises(FrontierPowerError):
        parse_response(b"<fsapiResponse><status>FS_FAIL</status></fsapiResponse>", read_state=True)


async def test_universal_power_is_for_its_own_linked_device_only() -> None:
    device = MagicMock()
    device.provider.domain = "dlna"
    device.frontier_power_state = False
    device.frontier_power_reachable = True
    device.set_frontier_power = AsyncMock()
    player = object.__new__(UniversalPlayer)
    player._protocol_player_ids = ["own"]
    player.mass = MagicMock()
    player.mass.players.get_player.side_effect = lambda pid: device if pid == "own" else None
    player._attr_supported_features = set()
    player._get_protocol_player_with_external_source = MagicMock(return_value=None)
    assert player.available
    assert PlayerFeature.POWER in player.supported_features
    assert player.powered is False
    await player.power(True)
    await player.power(False)
    assert device.set_frontier_power.await_count == 2
    assert device.set_frontier_power.await_args_list[0].args == (True,)
    assert device.set_frontier_power.await_args_list[1].args == (False,)
    device.stop.assert_not_called()
    device.play_media.assert_not_called()


def test_no_native_power_without_confirmed_fsapi_state() -> None:
    device = MagicMock()
    device.provider.domain = "dlna"
    device.frontier_power_state = None
    player = object.__new__(UniversalPlayer)
    player._protocol_player_ids = ["own"]
    player.mass = MagicMock()
    player.mass.players.get_player.return_value = device
    player._attr_supported_features = set()
    player._get_protocol_player_with_external_source = MagicMock(return_value=None)
    assert PlayerFeature.POWER not in player.supported_features
    assert player.powered is None
