"""Discover confirmed Frontier Silicon renderers through the DLNA provider."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from music_assistant_models.config_entries import ConfigEntry, ConfigValueOption
from music_assistant_models.enums import ConfigEntryType, EventType, PlaybackState

from music_assistant.controllers.streams.output_policy import (
    CONF_AUTO_OUTPUT_CODEC,
    CONF_FORCE_FLAC_24,
    OUTPUT_AUTO_AAC,
    OUTPUT_AUTO_MP3,
    OUTPUT_PLAYER_DEFAULT,
)
from music_assistant.models.player_provider import PlayerProvider
from music_assistant.providers.dlna.constants import (
    CONF_COMBINE_ARTIST_TITLE,
    CONF_EXPERIMENTAL_GAPLESS_GROUP,
    CONF_EXPERIMENTAL_GAPLESS_SOURCE,
)
from music_assistant.providers.dlna.player import DLNAPlayer

from .constants import (
    CONF_FORCE_CONTENT_LENGTH,
    CONF_NATIVE_POWER,
    CONF_RADIO_MP3,
    CONF_REPLACE_PAUSE_WITH_STOP,
)
from .player import FrontierSiliconPlayer, frontier_player_id

if TYPE_CHECKING:
    from collections.abc import Callable

    from music_assistant_models.event import MassEvent

    from music_assistant.models.player import Player


def can_adopt_renderer(renderer: DLNAPlayer, parent: Player | None) -> bool:
    """Check that a confirmed renderer is idle and not owned by another native provider."""
    if renderer.frontier_power_state is None or not renderer.frontier_power_reachable:
        return False
    if renderer.state.playback_state != PlaybackState.IDLE:
        return False
    if renderer.state.active_group or renderer.state.synced_to:
        return False
    if parent is None:
        return not renderer.protocol_parent_id
    return (
        parent.provider.domain == "universal_player"
        and parent.state.playback_state == PlaybackState.IDLE
        and not parent.state.active_group
        and not parent.state.synced_to
    )


class FrontierSiliconProvider(PlayerProvider):
    """Manage Frontier devices using existing, validated DLNA/FSAPI endpoints."""

    async def get_config_entries(self) -> tuple[ConfigEntry, ...]:
        """Return the shared settings for all discovered Frontier devices."""
        return (
            ConfigEntry(
                key=CONF_NATIVE_POWER,
                type=ConfigEntryType.BOOLEAN,
                label="Native power control",
                description="Use the actual device standby state and switch power via FSAPI.",
                default_value=True,
            ),
            ConfigEntry(
                key=CONF_COMBINE_ARTIST_TITLE,
                type=ConfigEntryType.BOOLEAN,
                label="Combine artist and title",
                description="Display artist and title together on compatible Block devices.",
                default_value=True,
            ),
            ConfigEntry(
                key=CONF_EXPERIMENTAL_GAPLESS_SOURCE,
                type=ConfigEntryType.BOOLEAN,
                label="Gapless live source metadata",
                description="Use the tested segmented FLAC handoff for Spotify Connect.",
                default_value=True,
            ),
            ConfigEntry(
                key=CONF_EXPERIMENTAL_GAPLESS_GROUP,
                type=ConfigEntryType.BOOLEAN,
                label="Gapless group metadata",
                description="Use the tested group handoff with live source handoff enabled.",
                default_value=True,
            ),
            ConfigEntry(
                key=CONF_FORCE_CONTENT_LENGTH,
                type=ConfigEntryType.BOOLEAN,
                label="Forced content length",
                description="Use the compatible HTTP profile for validated Block devices.",
                default_value=True,
            ),
            ConfigEntry(
                key=CONF_AUTO_OUTPUT_CODEC,
                type=ConfigEntryType.STRING,
                label="Automatic output codec",
                description="Choose the output codec according to the original music source.",
                default_value=OUTPUT_AUTO_AAC,
                options=[
                    ConfigValueOption(OUTPUT_AUTO_AAC),
                    ConfigValueOption(OUTPUT_AUTO_MP3),
                    ConfigValueOption(OUTPUT_PLAYER_DEFAULT),
                ],
            ),
            ConfigEntry(
                key=CONF_FORCE_FLAC_24,
                type=ConfigEntryType.BOOLEAN,
                label="Dynamic 24-bit FLAC",
                description="Use compatible 44.1/48 kHz and 24-bit FLAC on validated Block devices.",
                default_value=True,
            ),
            ConfigEntry(
                key=CONF_RADIO_MP3,
                type=ConfigEntryType.BOOLEAN,
                label="Play radio as MP3",
                description="Use MP3 output for radio only, without reducing music quality.",
                default_value=True,
            ),
            ConfigEntry(
                key=CONF_REPLACE_PAUSE_WITH_STOP,
                type=ConfigEntryType.BOOLEAN,
                label="Replace pause with stop",
                description="Stop playback and release the queue and streaming session on pause.",
                default_value=True,
            ),
        )

    async def handle_async_init(self) -> None:
        """Initialize serialized discovery."""
        self._discovery_lock = asyncio.Lock()
        self._unloading = False
        self._unsubscribe: Callable[[], None] | None = None

    async def loaded_in_mass(self) -> None:
        """Discover existing and newly registered Frontier devices."""
        self._unsubscribe = self.mass.subscribe(
            self._on_player_event,
            event_filter=(EventType.PLAYER_ADDED, EventType.PLAYER_UPDATED),
        )
        await self.discover_players()

    async def unload(self, is_removed: bool = False) -> None:
        """Stop discovery before Music Assistant unloads this provider's players."""
        self._unloading = True
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        async with self._discovery_lock:
            pass

    async def discover_players(self) -> None:
        """Register a native player for each confirmed, idle Frontier renderer."""
        async with self._discovery_lock:
            if self._unloading:
                return
            for renderer in self.mass.players.iter_players(return_protocol_players=True):
                if self._unloading:
                    return
                if isinstance(renderer, DLNAPlayer) and renderer.provider.domain == "dlna":
                    await self._register_renderer(renderer)

    async def _on_player_event(self, event: MassEvent) -> None:
        if self._unloading or not event.object_id:
            return
        player = self.mass.players.get_player(event.object_id)
        if player and player.provider.domain in ("dlna", "universal_player"):
            await self.discover_players()

    async def _register_renderer(self, renderer: DLNAPlayer) -> None:
        if self.mass.players.get_player(frontier_player_id(renderer.player_id)):
            return
        parent = (
            self.mass.players.get_player(renderer.protocol_parent_id)
            if renderer.protocol_parent_id
            else None
        )
        if not can_adopt_renderer(renderer, parent):
            return
        await self.mass.players.register(FrontierSiliconPlayer(self, renderer))
