"""Expose a single native power control without registering a playback player."""

from __future__ import annotations

import asyncio
from contextlib import suppress

from music_assistant_models.errors import PlayerCommandFailed, SetupFailedError
from music_assistant_models.player_control import PlayerControl

from music_assistant.models.player_provider import PlayerProvider

from .client import FrontierPowerClient, FrontierPowerError
from .constants import CONF_DEVICE_IP, CONF_DEVICE_NAME, CONF_PIN, DEFAULT_PIN, POLL_INTERVAL


class FrontierPowerProvider(PlayerProvider):
    """One explicit Frontier device per provider instance."""

    async def handle_async_init(self) -> None:
        """Verify the configured device and read its actual state."""
        self._poll_task: asyncio.Task[None] | None = None
        self._control: PlayerControl | None = None
        self._lock = asyncio.Lock()
        ip = str(self.get_setup_value(CONF_DEVICE_IP, "") or "")
        pin = str(self.get_setup_value(CONF_PIN, DEFAULT_PIN) or "")
        self._name = str(self.get_setup_value(CONF_DEVICE_NAME, "") or "").strip() or ip
        try:
            self._client = FrontierPowerClient(self.mass.http_session, ip, pin)
            self._power_state = await self._client.get_power()
        except (ValueError, FrontierPowerError) as err:
            raise SetupFailedError(str(err)) from None

    @property
    def instance_name_postfix(self) -> str | None:
        """Show the individual device in the provider list."""
        return str(self.get_setup_value(CONF_DEVICE_NAME, "") or "") or None

    async def loaded_in_mass(self) -> None:
        """Register only an external power control, no duplicate playback device."""
        control = PlayerControl(
            id=f"frontier_power:{self.instance_id}",
            provider=self.instance_id,
            name=f"Frontier Power – {self._name}",
        )
        control.supports_power = True
        control.power_state = self._power_state
        control.power_on = self._power_on
        control.power_off = self._power_off
        await self.mass.players.register_player_control(control)
        self._control = control
        self._poll_task = asyncio.create_task(self._poll())

    async def unload(self, is_removed: bool = False) -> None:
        """Stop read-only polling and remove the power control. Never send OFF."""
        if self._poll_task is not None:
            self._poll_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._poll_task
            self._poll_task = None
        if self._control is not None:
            self.mass.players.remove_player_control(self._control.id)
            self._control = None

    def _update_power_state(self, powered: bool) -> None:
        if self._control is None or self._control.power_state == powered:
            return
        self._control.power_state = powered
        self.mass.players.update_player_control(self._control.id)

    async def _poll(self) -> None:
        """Read hardware power state; an unreachable device is not assumed to be off."""
        while not self.mass.closing:
            await asyncio.sleep(POLL_INTERVAL)
            async with self._lock:
                try:
                    state = await self._client.get_power()
                except FrontierPowerError:
                    self.logger.debug("Frontier device %s is temporarily unreachable", self._name)
                    continue
                self._update_power_state(state)

    async def _power_on(self) -> None:
        """Wake the physical device from standby."""
        await self._set_power(True)

    async def _power_off(self) -> None:
        """Put the physical device in standby."""
        await self._set_power(False)

    async def _set_power(self, powered: bool) -> None:
        async with self._lock:
            try:
                state = await self._client.set_power(powered)
            except FrontierPowerError as err:
                raise PlayerCommandFailed(str(err)) from None
            self._update_power_state(state)
