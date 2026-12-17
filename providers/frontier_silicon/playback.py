"""Narrow Frontier-only hooks. Keep the official DLNA transport description intact."""
from dataclasses import replace
from xml.sax.saxutils import escape, quoteattr

from music_assistant_models.enums import MediaType, ContentType
from music_assistant.helpers.upnp import create_didl_metadata

from .metadata import display_title, resolve_playback_metadata
from .profile import PROFILE_DEFAULTS, is_frontier_identity, renderer_identity


def frontier_provider(protocol):
    """Apply the audio profile even when native FSAPI power is unavailable."""
    if getattr(getattr(protocol, "provider", None), "domain", None) != "dlna":
        return None
    player = getattr(protocol, "player", None)
    own = player.own_protocol if player else None
    if own and own.provider.domain == "frontier_silicon":
        return own.provider
    if not is_frontier_identity(*renderer_identity(protocol)):
        return None
    provider = protocol.mass.get_provider("frontier_silicon")
    return provider if provider and provider.domain == "frontier_silicon" else None


def profile_value(protocol, key):
    """Use an explicit user choice, even False; otherwise apply the Frontier default.

    Read stored values rather than an old in-memory default: the extension may
    be loaded after DLNA discovery. Never write settings from the playback path.
    """
    if frontier_provider(protocol) and key in PROFILE_DEFAULTS:
        value = protocol.mass.config.get_protocol_value(protocol.protocol_id, key)
        return PROFILE_DEFAULTS[key] if value is None else value
    return protocol.config.get_value(key)


def force_flac24(protocol, codec, depths):
    """Honor a 24-bit-only selection, including with a 16-bit source."""
    return bool(frontier_provider(protocol) and codec == ContentType.FLAC
                and 24 in depths and 16 not in depths)


def renderer_metadata(protocol, media, url, served_as_file):
    provider = frontier_provider(protocol)
    if not provider or not provider.get_config_value("extended_metadata", True):
        return create_didl_metadata(media, url, served_as_file), media.title or media.uri
    snapshot = resolve_playback_metadata(protocol.mass, media)
    title = display_title(snapshot, provider.get_config_value("combine_artist_title", True))
    continuous = snapshot.media_type in (MediaType.FLOW_STREAM, MediaType.RADIO, MediaType.AUDIO_SOURCE) or not snapshot.queue_item_id
    # A continuous source has no queue item or file extent. Preserve the upstream
    # broadcast transport and flags, then enrich only its display fields.
    base = replace(snapshot, title=title, duration=None) if continuous else replace(snapshot, title=title)
    didl = create_didl_metadata(base, url, served_as_file)
    if continuous:
        extra = ""
        if snapshot.artist:
            artist = escape(snapshot.artist)
            extra += f"<dc:creator>{artist}</dc:creator><upnp:artist>{artist}</upnp:artist>"
        if snapshot.album:
            extra += f"<upnp:album>{escape(snapshot.album)}</upnp:album>"
        didl = didl.replace("</dc:title>", "</dc:title>" + extra, 1)
        seconds = int(snapshot.stream_duration or snapshot.duration or 0)
        if seconds > 0:
            duration = f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
            didl = didl.replace("<res protocolInfo=", f'<res duration="{duration}" protocolInfo=', 1)
    # Restore Unicode for display fields; do not touch escaped resource URLs.
    for tag in ("dc:title", "dc:creator", "upnp:artist", "upnp:album"):
        import re
        from html import unescape
        didl = re.sub(f"<{tag}>(.*?)</{tag}>", lambda m: f"<{tag}>{escape(unescape(m[1]))}</{tag}>", didl, flags=re.S)
    return didl, title or media.uri


def segment_metadata(media, url, item_id, combine=True):
    """The tested Covela 2.10 segment DIDL, isolated from normal playback."""
    title = display_title(media, combine) or url
    seconds = int(media.stream_duration or media.duration or 0)
    duration = f' duration="{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"' if seconds > 0 else ""
    art = f"<upnp:albumArtURI>{escape(media.image_url)}</upnp:albumArtURI>" if media.image_url else ""
    return (
        '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
        f'<item id={quoteattr(item_id)} restricted="true" parentID="0">'
        f"<dc:title>{escape(title)}</dc:title>"
        f"<dc:creator>{escape(media.artist or '')}</dc:creator>"
        f"<upnp:artist>{escape(media.artist or '')}</upnp:artist>"
        f"<upnp:album>{escape(media.album or '')}</upnp:album>{art}"
        "<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
        f'<res{duration} protocolInfo="http-get:*:audio/flac:DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000">{escape(url)}</res>'
        "</item></DIDL-Lite>"
    )
