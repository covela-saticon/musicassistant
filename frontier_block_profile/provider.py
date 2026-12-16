"""Apply official MA 2.11 DLNA options with a deliberate user action."""

from __future__ import annotations

from music_assistant_models.config_entries import ConfigActionResult, ConfigEntry
from music_assistant_models.enums import ConfigEntryType, PlaybackState
from music_assistant_models.errors import ActionUnavailable

from music_assistant.constants import CONF_PROTOCOL_KEY_SPLITTER
from music_assistant.models.player_provider import PlayerProvider

from .profile import (
    APPLY_ALL, APPLY_FLAC, APPLY_PAUSE, APPLY_RADIO, add_protocol_prefix,
    is_validated_block, profile_values,
)


def eligible(renderer) -> bool:
    """Do not modify other devices, playing renderers, or active groups."""
    player = renderer.player
    if not player or not renderer.available or not renderer.device:
        return False
    own = player.own_protocol
    return bool(
        own
        and own.provider.domain == "frontier_silicon"
        and own.powered is True
        and renderer.playback_state == PlaybackState.IDLE
        and player.playback_state == PlaybackState.IDLE
        and not player.active_group
        and not player.synced_to
        and is_validated_block(
            renderer.device.model_name, getattr(renderer.device, "model_description", None)
        )
    )


def _entry_accepts(entry, value) -> bool:
    """Check that the rendering protocol exposes a usable option."""
    if entry.hidden:
        return False
    if not entry.options:
        return isinstance(value, bool) and entry.type == ConfigEntryType.BOOLEAN
    allowed = {opt.value for opt in entry.options if not opt.disabled}
    return all(item in allowed for item in value) if isinstance(value, list) else value in allowed


class BlockProfileProvider(PlayerProvider):
    """No audio transport or background override: use the public player config API."""

    async def get_config_entries(self) -> tuple[ConfigEntry, ...]:
        """Offer explicit per-setting actions only."""
        return tuple(
            ConfigEntry(
                key=action,
                type=ConfigEntryType.ACTION,
                action=action,
                label=label,
                description=description,
            )
            for action, label, description in (
                (APPLY_ALL, "Apply complete Block profile",
                 "Set the three official DLNA options below on every verified idle Block."),
                (APPLY_FLAC, "FLAC 24-bit / 44.1 and 48 kHz",
                 "Select lossless compressed music and live source quality; limit sample-rate pairs to 24-bit."),
                (APPLY_RADIO, "Radio as MP3",
                 "Set radio playback quality to compressed; does not change music quality."),
                (APPLY_PAUSE, "Pause as stop",
                 "Enable the official replace-pause-with-stop setting."),
            )
        )

    async def handle_config_action(self, action: str) -> ConfigActionResult:
        """Save selected official settings on confirmed Block DLNA outputs."""
        try:
            values = profile_values(action)
        except ValueError:
            raise ActionUnavailable("Unknown Block profile action.") from None
        dlna = self.mass.get_provider("dlna")
        if not isinstance(dlna, PlayerProvider):
            raise ActionUnavailable("Enable DLNA first.")
        applied = 0
        skipped = 0
        failures = 0
        for renderer in tuple(dlna.protocols):
            if not eligible(renderer):
                skipped += 1
                continue
            player = renderer.player
            assert player is not None
            try:
                # The public configuration surface exposes the actual protocol keys
                # and available values; never inject unsupported or hidden settings.
                config = await self.mass.config.get_player_config(player.player_id)
                updates = add_protocol_prefix(renderer.protocol_id, CONF_PROTOCOL_KEY_SPLITTER, values)
                if not all(
                    key in config.values and _entry_accepts(config.values[key], value)
                    for key, value in updates.items()
                ):
                    failures += 1
                    continue
                if not eligible(renderer) or renderer.player is not player:
                    skipped += 1
                    continue
                await self.mass.config.save_player_config(player.player_id, updates)
            except Exception:
                failures += 1
                self.logger.exception("Could not save official Block settings for %s", renderer.name)
            else:
                applied += 1
        return ConfigActionResult(
            message=f"Profile applied to {applied} Block renderer(s); {skipped} skipped; {failures} failed. "
                    "These are normal DLNA settings and remain editable in the player settings."
        )
