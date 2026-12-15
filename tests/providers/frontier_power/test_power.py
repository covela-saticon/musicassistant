"""Regression tests for the power-only Frontier Silicon provider."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from music_assistant.providers.frontier_power.client import (
    FrontierPowerClient,
    FrontierPowerError,
    parse_response,
    validate_ip,
    validate_pin,
)


def test_power_response() -> None:
    assert parse_response(
        b"<fsapiResponse><status>FS_OK</status><value><u8>1</u8></value></fsapiResponse>",
        read_state=True,
    ) is True
    assert parse_response(
        b"<fsapiResponse><status>FS_OK</status><value><u8>0</u8></value></fsapiResponse>",
        read_state=True,
    ) is False
    assert parse_response(
        b"<fsapiResponse><status>FS_OK</status></fsapiResponse>", read_state=False,
    ) is None


@pytest.mark.parametrize("response", [
    b"<fsapiResponse><status>FS_FAIL</status></fsapiResponse>",
    b"<fsapiResponse><status>FS_OK</status><value><u8>9</u8></value></fsapiResponse>",
    b"<!DOCTYPE x><fsapiResponse/>",
    b"invalid",
])
def test_bad_power_response_is_not_a_state(response: bytes) -> None:
    with pytest.raises(FrontierPowerError):
        parse_response(response, read_state=True)


def test_device_address_and_pin_validation() -> None:
    assert validate_ip("192.168.7.40") == "192.168.7.40"
    assert validate_pin("1234") == "1234"
    for host in ("127.0.0.1", "8.8.8.8", "http://192.168.7.40", "192.168.7.40/path"):
        with pytest.raises(ValueError):
            validate_ip(host)
    with pytest.raises(ValueError):
        validate_pin("123")


async def test_set_power_uses_only_power_endpoint() -> None:
    client = FrontierPowerClient(MagicMock(), "192.168.7.40", "1234")
    client._request = AsyncMock(side_effect=[None, False])
    assert await client.set_power(False) is False
    assert client._request.call_args_list[0].args == (False,)
    assert client._request.call_args_list[1].args == ()
    assert client._request.await_count == 2


async def test_provider_only_registers_power_control() -> None:
    from music_assistant.providers.frontier_power.provider import FrontierPowerProvider

    provider = object.__new__(FrontierPowerProvider)
    provider.mass = MagicMock(closing=True)
    provider.mass.players.register_player_control = AsyncMock()
    provider.config = MagicMock(instance_id="frontier-test")
    provider._name = "Living room"
    provider._power_state = True
    provider._control = None
    provider._poll_task = None
    await provider.loaded_in_mass()
    try:
        control = provider.mass.players.register_player_control.call_args.args[0]
        assert control.supports_power is True
        assert not control.supports_volume
        assert not control.supports_mute
        assert control.power_state is True
        provider.mass.players.register.assert_not_called()
    finally:
        await provider.unload()
        provider.mass.players.remove_player_control.assert_called_once_with(control.id)


async def test_exact_native_http_commands() -> None:
    session = MagicMock()
    session.get.return_value.__aenter__ = AsyncMock()
    session.get.return_value.__aexit__ = AsyncMock(return_value=False)
    response = MagicMock()
    session.get.return_value.__aenter__.return_value = response
    response.status = 200
    payloads = iter((
        b"<fsapiResponse><status>FS_OK</status><value><u8>1</u8></value></fsapiResponse>",
        b"<fsapiResponse><status>FS_OK</status></fsapiResponse>",
    ))

    async def chunks():
        yield next(payloads)

    response.content.iter_chunked.side_effect = lambda _: chunks()
    client = FrontierPowerClient(session, "192.168.7.40", "1234")
    assert await client.get_power() is True
    assert await client._request(False) is None
    get, set_ = session.get.call_args_list
    assert get.args == ("http://192.168.7.40/fsapi/GET/netRemote.sys.power",)
    assert get.kwargs["params"] == {"pin": "1234"}
    assert set_.args == ("http://192.168.7.40/fsapi/SET/netRemote.sys.power",)
    assert set_.kwargs["params"] == {"pin": "1234", "value": "0"}
    assert not get.kwargs["allow_redirects"] and not set_.kwargs["allow_redirects"]
