"""Fixed playback profile, scoped to identified Frontier/Block renderers."""

from __future__ import annotations

import re

FIXED_PROFILE_KEYS = frozenset({
    "playback_quality", "live_source_playback_quality",
    "radio_playback_quality", "sample_rates", "replace_pause_with_stop",
})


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
