"""Source-aware format selection without opening a second input."""
from music_assistant_models.enums import ContentType, MediaType
from music_assistant.constants import CONF_PLAYBACK_QUALITY
from music_assistant.providers.frontier_silicon.playback import frontier_provider, profile_value
from music_assistant.providers.frontier_silicon.profile import SOURCE_AUTOMATIC
from music_assistant.models.player_protocol import Delivery


def source_details(mass, media):
    if media.source_id and media.queue_item_id:
        item = mass.player_queues.get_item(media.source_id, media.queue_item_id)
        if item and item.streamdetails:
            return item.streamdetails
    if media.media_type == MediaType.AUDIO_SOURCE and media.source_id:
        session = mass.players.audio_sources.get(media.source_id)
        if session and session.playback_session_id == media.queue_session_id:
            return session.streamdetails
    return None


def source_codec(media_type, details, fallback):
    if media_type == MediaType.RADIO:
        return ContentType.MP3
    if media_type == MediaType.AUDIO_SOURCE:
        return fallback
    if details is None:
        return fallback
    codec = details.audio_format.codec_type
    if codec == ContentType.UNKNOWN:
        codec = details.audio_format.content_type
    if codec.is_lossless():
        return ContentType.FLAC
    if codec in (ContentType.AAC, ContentType.MP4A):
        return ContentType.AAC
    if codec in (ContentType.MP3, ContentType.OGG, ContentType.OPUS):
        return ContentType.MP3
    return fallback


def supports_stream(protocol, codec):
    return any(fmt.codec == codec for fmt in protocol.playable_formats) and Delivery.STREAM in protocol.deliveries_for(codec)


def select_renderer_codec(protocol, media, fallback, flow_mode):
    provider = frontier_provider(protocol)
    if not provider:
        return fallback
    # The dedicated radio/live settings and explicit playback quality always win.
    if media.media_type in (MediaType.RADIO, MediaType.AUDIO_SOURCE):
        return fallback
    if flow_mode or profile_value(protocol, CONF_PLAYBACK_QUALITY) != SOURCE_AUTOMATIC:
        return fallback
    desired = source_codec(media.media_type, source_details(protocol.mass, media), fallback)
    if supports_stream(protocol, desired):
        return desired
    if desired == ContentType.AAC and supports_stream(protocol, ContentType.MP3):
        return ContentType.MP3
    return fallback

def group_member_codec(protocol, media, details, fallback):
    """Use the same explicit Frontier setting as individual playback."""
    if not frontier_provider(protocol):
        return fallback
    source_is_lossy = bool(details and not details.audio_format.content_type.is_lossless())
    configured = protocol.output_codec_for(media.media_type, source_is_lossy)
    return select_renderer_codec(protocol, media, configured, False)
