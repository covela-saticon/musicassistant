"""Explicit hardware probe for groups created in UNDOK."""

from __future__ import annotations

import asyncio
import json

from music_assistant_models.config_entries import ConfigActionResult, ConfigEntry
from music_assistant_models.enums import ConfigEntryType

from music_assistant.models.player_provider import PlayerProvider

from .fsapi import ReadOnlyFSAPI, Snapshot, group_summary

ACTION = "inspect_native_groups"


class FrontierNativeGroupProvider(PlayerProvider):
    """Report confirmed groups without creating duplicate queues or audio streams."""

    async def get_config_entries(self) -> tuple[ConfigEntry, ...]:
        """Offer a manual test; no automatic polling or network writes."""
        return (
            ConfigEntry(
                key=ACTION,
                type=ConfigEntryType.ACTION,
                label="Native Frontier-Gruppen prüfen",
                description=(
                    "Gruppe in UNDOK erstellen, Musik auf dem Gruppenserver abspielen, "
                    "dann Gruppenstatus und Metadaten aller erkannten Geräte auslesen. "
                    "Der bisherige DLNA-Player bleibt das Wiedergabeziel."
                ),
                action=ACTION,
            ),
        )

    async def handle_async_init(self) -> None:
        """Set up the single-flight guard for manual network reads."""
        self._probe_lock = asyncio.Lock()

    async def handle_config_action(
        self, action: str
    ) -> tuple[ConfigEntry, ...] | ConfigActionResult | None:
        """Read all recognized Frontier devices once and display a concise result."""
        if action != ACTION:
            return await super().handle_config_action(action)
        if self._probe_lock.locked():
            return ConfigActionResult(message="Eine Prüfung läuft bereits.")
        async with self._probe_lock:
            return await self._inspect()

    async def _inspect(self) -> ConfigActionResult:
        """Reuse only known Frontier renderer addresses and compare real FSAPI data."""
        targets = {}
        # Reuse the same manufacturer/model checks as the working power integration.
        # This import is deliberately lazy, so loading the community catalog does not
        # require DLNA to be installed.
        from music_assistant.providers.dlna.frontier_power import FrontierPowerClient

        for player in self.mass.players.iter_players(return_protocol_players=True):
            if player.provider.domain != "dlna":
                continue
            device = getattr(player, "device", None)
            if device is None:
                continue
            client = FrontierPowerClient.from_renderer(
                self.mass.http_session, device.manufacturer, player.description_url,
                model=device.model_name, model_description=device.model_description,
            )
            if client is not None:
                targets[client.ip] = player.display_name

        if not targets:
            return ConfigActionResult(message="Keine erkannten Frontier-DLNA-Geräte gefunden.")
        limiter = asyncio.Semaphore(4)

        async def sample(ip: str, name: str) -> Snapshot:
            async with limiter:
                try:
                    return await asyncio.wait_for(
                        ReadOnlyFSAPI(self.mass.http_session, ip).snapshot(name), timeout=28
                    )
                except TimeoutError:
                    return Snapshot(name, None, None, None, None, {})

        samples = await asyncio.gather(*(sample(ip, name) for ip, name in targets.items()))
        groups = group_summary(samples)
        # Explicit test only. No raw image URLs, group identifiers, PINs or IPs in logs.
        self.logger.info("Frontier native group test: %s", json.dumps(groups, ensure_ascii=False))
        unknown = sum(s.role is None for s in samples)
        if not groups:
            return ConfigActionResult(message=(
                f"Keine native Gruppe bestätigt. {len(samples)} Geräte geprüft, "
                f"{unknown} ohne verlässliche Gruppenantwort."
            ))
        labels = [
            f"{group['group_name'] or 'Gruppe'} — Server: {group['server'] or 'nicht eindeutig'}, "
            f"{group['detected_clients']} erkannte Clients"
            for group in groups
        ]
        return ConfigActionResult(message=(
            "; ".join(labels) + ". Metadatenvergleich im Server-Protokoll. "
            f"Geräte ohne verlässliche Gruppenantwort: {unknown}."
        ))
