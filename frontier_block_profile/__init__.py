"""Opt-in Block playback configuration module for the official MA DLNA protocol."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from music_assistant import MusicAssistant
    from music_assistant.models import ProviderInstanceType
    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.provider import ProviderManifest


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> ProviderInstanceType:
    """Load the independent, manually applied settings module."""
    from .provider import BlockProfileProvider

    return BlockProfileProvider(mass, manifest, config, set())
