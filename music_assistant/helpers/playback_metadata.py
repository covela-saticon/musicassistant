"""Metadata snapshots for rendering continuous playback streams."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from music_assistant_models.enums import MediaType

from music_assistant.models.plugin import PluginProvider

if TYPE_CHECKING:
    from music_assistant_models.player import PlayerMedia
    from music_assistant_models.streamdetails import StreamMetadata

    from music_assistant.mass import MusicAssistant


def resolve_playback_metadata(mass: MusicAssistant, media: PlayerMedia) -> PlayerMedia:
    """
    Return a display-only metadata snapshot without opening or changing a stream.

    :param mass: Music Assistant instance.
    :param media: Media describing the stream that is about to be played.
    """
    metadata: StreamMetadata | None = None
    if media.source_id and media.media_type == MediaType.AUDIO_SOURCE:
        session = mass.players.get_audio_source_session(media.source_id)
        if session and session.playback_session_id == media.queue_session_id:
            metadata = session.stream_metadata
            if metadata is None:
                provider = mass.get_provider(session.provider_instance_id)
                if isinstance(provider, PluginProvider):
                    metadata = provider.get_cached_audio_source_metadata(session.source_id)
    elif media.media_type == MediaType.RADIO and media.source_id and media.queue_item_id:
        item = mass.player_queues.get_item(media.source_id, media.queue_item_id)
        if item and item.streamdetails:
            metadata = item.streamdetails.stream_metadata
    if metadata is None:
        return media
    return replace(
        media,
        title=metadata.title or media.title,
        artist=metadata.artist or media.artist,
        album=metadata.album or media.album,
        image_url=metadata.image_url or media.image_url,
    )


def display_title(media: PlayerMedia, combine_artist: bool = False) -> str | None:
    """
    Return a title suitable for renderers with only one display field.

    :param media: Playback metadata.
    :param combine_artist: Prefix the title with the artist when both are available.
    """
    title = media.title
    artist = media.artist
    if not combine_artist or not title or not artist:
        return title
    if title.casefold().startswith(f"{artist.casefold()} - "):
        return title
    if title.casefold().startswith(f"{artist.casefold()} \u2013 "):
        return title
    if title.casefold() == artist.casefold():
        return title
    return f"{artist} - {title}"
