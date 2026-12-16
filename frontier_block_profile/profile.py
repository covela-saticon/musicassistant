"""Pure selection and field validation for the established Block audio profile."""

from __future__ import annotations

from collections.abc import Mapping

APPLY_ALL = "apply_block_profile"
APPLY_FLAC = "apply_block_flac"
APPLY_RADIO = "apply_block_radio_mp3"
APPLY_PAUSE = "apply_block_pause_stop"

FLAC_SETTINGS = {
    "playback_quality": "lossless_compressed",
    "live_source_playback_quality": "lossless_compressed",
    "sample_rates": ["44100||24", "48000||24"],
}
RADIO_SETTINGS = {"radio_playback_quality": "compressed"}
PAUSE_SETTINGS = {"replace_pause_with_stop": True}


def is_validated_block(model: str | None, firmware: str | None) -> bool:
    """Restrict the profile to the two tested firmware families and BlockC."""
    return (model or "").strip().casefold() == "blockc" or (firmware or "").casefold().startswith(
        ("ir-mmi-fs2026-0500-0792", "ir-mmi-fs2026-0500-0668")
    )


def profile_values(action: str) -> dict:
    """Build fresh values for a single explicit user action."""
    if action == APPLY_FLAC:
        return {**FLAC_SETTINGS, "sample_rates": list(FLAC_SETTINGS["sample_rates"])}
    if action == APPLY_RADIO:
        return dict(RADIO_SETTINGS)
    if action == APPLY_PAUSE:
        return dict(PAUSE_SETTINGS)
    if action == APPLY_ALL:
        return {**profile_values(APPLY_FLAC), **RADIO_SETTINGS, **PAUSE_SETTINGS}
    raise ValueError("Unknown profile action.")


def add_protocol_prefix(protocol_id: str, separator: str, values: Mapping) -> dict:
    """Return the normal per-output keys accepted by the player-config API."""
    return {f"{protocol_id}{separator}{key}": value for key, value in values.items()}
