"""Frontier Silicon player provider."""

from __future__ import annotations

from typing import TYPE_CHECKING

from music_assistant_models.enums import ProviderFeature

from .provider import FrontierProvider

if TYPE_CHECKING:
    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.provider import ProviderManifest

    from music_assistant import MusicAssistant


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> FrontierProvider:
    """Set up the Frontier Silicon player provider."""
    return FrontierProvider(mass, manifest, config, {ProviderFeature.CREATE_GROUP_PLAYER})
