"""Frontier Silicon power-only player control provider."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .provider import FrontierPowerProvider

if TYPE_CHECKING:
    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.provider import ProviderManifest

    from music_assistant.mass import MusicAssistant
    from music_assistant.models import ProviderInstanceType


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> ProviderInstanceType:
    """Create the power-only provider; it never creates an audio player."""
    return FrontierPowerProvider(mass, manifest, config, set())
