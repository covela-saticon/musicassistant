"""Covela-specific behavior; the official universal group remains unchanged."""
from dataclasses import replace

from music_assistant.providers.universal_group.player import UniversalGroupPlayer
from music_assistant.providers.frontier_silicon.metadata import resolve_playback_metadata


class CovelaUniversalGroupPlayer(UniversalGroupPlayer):
    """Forward the available display data without changing the shared stream."""

    def _member_media(self, member):
        media = super()._member_media(member)
        if self._attr_current_media is None:
            return media
        snapshot = resolve_playback_metadata(self.mass, self._attr_current_media)
        return replace(
            media,
            title=snapshot.title or media.title,
            artist=snapshot.artist,
            album=snapshot.album,
            image_url=snapshot.image_url,
            duration=snapshot.duration,
            stream_duration=snapshot.stream_duration,
        )
