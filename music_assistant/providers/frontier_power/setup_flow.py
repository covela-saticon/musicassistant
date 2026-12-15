"""Configure one Frontier Silicon power control through a player provider."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import ConfigEntryType

from music_assistant.models.setup_flow import SetupFlowError

from .client import validate_ip, validate_pin
from .constants import CONF_DEVICE_IP, CONF_DEVICE_NAME, CONF_PIN, DEFAULT_PIN

if TYPE_CHECKING:
    from music_assistant.models.setup_flow import SetupSession

_ENTRIES = (
    ConfigEntry(key=CONF_DEVICE_NAME, type=ConfigEntryType.STRING, required=True),
    ConfigEntry(key=CONF_DEVICE_IP, type=ConfigEntryType.STRING, required=True),
    ConfigEntry(
        key=CONF_PIN, type=ConfigEntryType.SECURE_STRING, required=True, default_value=DEFAULT_PIN,
    ),
)


async def run_setup(session: SetupSession) -> None:
    """Collect and validate a device address, name and PIN."""
    data = dict(session.context.setup_data)
    errors: dict[str, str] | None = None
    while True:
        submitted = await session.form(
            [replace(entry, value=data.get(entry.key, entry.value)) for entry in _ENTRIES],
            step_id="user", errors=errors, last_step=True,
        )
        data.update(submitted)
        try:
            data[CONF_DEVICE_IP] = validate_ip(str(data[CONF_DEVICE_IP]))
            data[CONF_PIN] = validate_pin(str(data[CONF_PIN]))
            await session.finish(data)
            return
        except ValueError as err:
            errors = {"base": str(err)}
        except SetupFlowError as err:
            errors = {"base": err.translation_key or str(err)}
