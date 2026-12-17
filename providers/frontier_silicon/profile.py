"""Editable default playback profile, scoped to identified Frontier/Block renderers."""

from __future__ import annotations

import re
from copy import deepcopy

from music_assistant.constants import (
    CONF_PLAYBACK_QUALITY, CONF_LIVE_SOURCE_PLAYBACK_QUALITY,
    CONF_RADIO_PLAYBACK_QUALITY, CONF_SAMPLE_RATES, PlaybackQuality,
)
from music_assistant_models.config_entries import ConfigValueOption, MULTI_VALUE_SPLITTER

SOURCE_AUTOMATIC = "covela_source_automatic"
PROFILE_DEFAULTS = {
    CONF_PLAYBACK_QUALITY: SOURCE_AUTOMATIC,
    CONF_LIVE_SOURCE_PLAYBACK_QUALITY: PlaybackQuality.LOSSLESS_COMPRESSED.value,
    CONF_RADIO_PLAYBACK_QUALITY: PlaybackQuality.COMPRESSED.value,
    CONF_SAMPLE_RATES: [f"44100{MULTI_VALUE_SPLITTER}24", f"48000{MULTI_VALUE_SPLITTER}24"],
    "replace_pause_with_stop": True,
}


def apply_profile_defaults(entries):
    """Keep the original settings and options; change their defaults only."""
    result = []
    for entry in entries:
        if entry.key in PROFILE_DEFAULTS:
            entry = deepcopy(entry)
            entry.default_value = deepcopy(PROFILE_DEFAULTS[entry.key])
            if entry.key == CONF_PLAYBACK_QUALITY:
                entry.options = [
                    ConfigValueOption(SOURCE_AUTOMATIC, title="Automatisch (Quelle)"),
                    *(entry.options or []),
                ]
        result.append(entry)
    return result


def is_validated_block(model: str | None, firmware: str | None) -> bool:
    """Known Block families and model identifiers."""
    name = re.sub(r"[^a-z0-9]", "", (model or "").casefold())
    return name in {"blockc", "vr120", "blockvr120", "audioblockvr120"} or (
        (firmware or "").casefold().startswith(
            ("ir-mmi-fs2026-0500-0792", "ir-mmi-fs2026-0500-0668")
        )
    )


def is_frontier_identity(manufacturer, model, model_description):
    """Use device identity, never a user-assigned player name."""
    vendor = (manufacturer or "").strip().casefold()
    return (
        is_validated_block(model, model_description)
        or vendor in {"block", "audioblock", "audio block", "audioblock gmbh"}
        or any(brand in vendor for brand in ("frontier silicon", "frontier smart technologies"))
        or bool(re.match(r"ir-mmi-fs[0-9]{4}-", (model_description or "").strip(), re.I))
    )


def renderer_identity(renderer):
    """Read both DmrDevice and the underlying UpnpDevice description."""
    device = getattr(renderer, "device", None)
    if device is None:
        return None, None, None
    raw = getattr(device, "device", None)
    return (
        getattr(device, "manufacturer", None) or getattr(raw, "manufacturer", None),
        getattr(device, "model_name", None) or getattr(raw, "model_name", None),
        getattr(device, "model_description", None) or getattr(raw, "model_description", None),
    )
