"""Optional source-based output codec selection for HTTP players and universal groups."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import ContentType, MediaType

from music_assistant.constants import CONF_OUTPUT_CODEC

if TYPE_CHECKING:
    from music_assistant_models.media_items import AudioFormat
    from music_assistant_models.player import PlayerMedia
    from music_assistant_models.queue_item import QueueItem

    from music_assistant.mass import MusicAssistant
    from music_assistant.models.player import Player

CONF_AUTO_OUTPUT_CODEC: Final = "automatic_output_codec"
CONF_RADIO_OUTPUT_CODEC: Final = "radio_output_codec"
OUTPUT_PLAYER_DEFAULT: Final = "player_default"
OUTPUT_AUTO_AAC: Final = "auto_aac"
OUTPUT_AUTO_MP3: Final = "auto_mp3"
AUTO_MODES: Final = frozenset({OUTPUT_AUTO_AAC, OUTPUT_AUTO_MP3})
SOURCE_CODECS: Final = frozenset({ContentType.FLAC, ContentType.MP3, ContentType.AAC})
SOURCE_MEDIA: Final = frozenset(
    {MediaType.TRACK, MediaType.RADIO, MediaType.AUDIOBOOK, MediaType.PODCAST_EPISODE}
)


@dataclass(frozen=True, slots=True)
class OutputPolicy:
    """The output preferences and supported codecs captured for a stream session."""

    mode: str
    radio_mode: str
    fallback: ContentType
    allowed: frozenset[ContentType] = SOURCE_CODECS

    @property
    def automatic(self) -> bool:
        """Return whether the source-based mode is enabled."""
        return self.mode in AUTO_MODES and len(self.allowed) > 1

    def uses_source(self, media_type: MediaType) -> bool:
        """Return whether this type of media uses the source-based mode."""
        return (
            self.automatic
            and media_type in SOURCE_MEDIA
            and not (media_type == MediaType.RADIO and self.radio_mode == "mp3")
        )

    def select(self, media_type: MediaType, audio_format: AudioFormat | None) -> ContentType:
        """Choose an output codec without changing fixed native/PCM-only paths."""
        if media_type == MediaType.RADIO and self.radio_mode == "mp3":
            return ContentType.MP3 if ContentType.MP3 in self.allowed else self.fallback
        if not self.uses_source(media_type):
            return self.fallback
        codec = ContentType.UNKNOWN
        if audio_format is not None:
            codec = audio_format.codec_type
            if codec == ContentType.UNKNOWN:
                codec = audio_format.content_type
        if codec.is_lossless():
            desired = ContentType.FLAC
        elif codec in (ContentType.AAC, ContentType.MP4A):
            desired = ContentType.AAC if self.mode == OUTPUT_AUTO_AAC else ContentType.MP3
        elif codec in (ContentType.UNKNOWN, ContentType.NUT, ContentType.M4A, ContentType.MP4):
            # Unidentified containers are not proof of lossy audio. Do not turn a
            # potentially lossless music track into MP3; radio has a safe MP3 fallback.
            desired = ContentType.MP3 if media_type == MediaType.RADIO else self.fallback
        else:
            desired = ContentType.MP3
        if desired in self.allowed:
            return desired
        if desired == ContentType.AAC and ContentType.MP3 in self.allowed:
            return ContentType.MP3
        return self.fallback

    def select_item(self, item: QueueItem) -> ContentType:
        """Choose the output for a loaded queue item."""
        return self.select(
            item.media_type, item.streamdetails.audio_format if item.streamdetails else None
        )


def get_output_policy(
    mass: MusicAssistant, fallback: ContentType, allowed: frozenset[ContentType] = SOURCE_CODECS
) -> OutputPolicy:
    """Read the global settings for a new playback session."""
    return OutputPolicy(
        mode=mass.config.get_raw_core_config_value(
            "streams", CONF_AUTO_OUTPUT_CODEC, OUTPUT_PLAYER_DEFAULT
        ),
        radio_mode=mass.config.get_raw_core_config_value(
            "streams", CONF_RADIO_OUTPUT_CODEC, OUTPUT_PLAYER_DEFAULT
        ),
        fallback=fallback,
        allowed=allowed,
    )


def get_http_output_policy(
    mass: MusicAssistant, player: Player | None, fallback: ContentType
) -> OutputPolicy:
    """Honor fixed codecs and codec choices declared by a rendering HTTP protocol."""
    allowed = SOURCE_CODECS
    if player is not None:
        entry = player.config.values.get(CONF_OUTPUT_CODEC)
        if isinstance(entry, ConfigEntry):
            if entry.hidden:
                allowed = frozenset({fallback})
            elif entry.options:
                allowed = frozenset(
                    ContentType.try_parse(option.value)
                    for option in entry.options
                    if isinstance(option.value, str)
                )
    return get_output_policy(mass, fallback, allowed)


def get_source_format(mass: MusicAssistant, media: PlayerMedia) -> AudioFormat | None:
    """Use already resolved source details; never open a second source stream."""
    if media.source_id and media.queue_item_id:
        item = mass.player_queues.get_item(media.source_id, media.queue_item_id)
        if item and item.streamdetails:
            return item.streamdetails.audio_format
    return None


def source_flac_rates(player: Player) -> list[int]:
    """Return the supported 44.1/48 kHz pairs that can actually carry 24-bit FLAC."""
    return sorted(
        {
            rate
            for rate, depth in player.get_supported_sample_rates()
            if rate in (44100, 48000) and depth >= 24
        }
    )
