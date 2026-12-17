"""Source-aware format selection without opening a second input."""
from music_assistant_models.enums import ContentType, MediaType
from music_assistant.providers.frontier_silicon.playback import frontier_provider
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
    if not provider or not provider.get_config_value("automatic_output_codec", True):
        return fallback
    # Keep one format across a continuous queue and don't override a live source's quality.
    if flow_mode and media.media_type != MediaType.RADIO:
        return fallback
    desired = source_codec(media.media_type, source_details(protocol.mass, media), fallback)
    if supports_stream(protocol, desired):
        return desired
    if desired == ContentType.AAC and supports_stream(protocol, ContentType.MP3):
        return ContentType.MP3
    return fallback
