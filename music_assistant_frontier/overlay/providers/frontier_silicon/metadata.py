"""DIDL handoff based on the UNDOK renderer contract; never re-set a live URI."""

from __future__ import annotations

from dataclasses import replace
import time
from xml.sax.saxutils import escape, quoteattr

MIME = {"flac": "audio/flac", "mp3": "audio/mpeg", "aac": "audio/aac", "wav": "audio/x-wav"}


def didl(media, url: str, codec: str | None = None, *, live: bool = False, size: int | None = None) -> str:
    duration = getattr(media, "stream_duration", None) or media.duration
    is_track = bool(duration and not live)
    title = media.title or "Music Assistant"
    ext = codec or url.split("?")[0].rsplit(".", 1)[-1]
    mime = MIME.get(ext, "audio/*")
    res = ""
    if is_track:
        ms = round(float(duration) * 1000)
        res = f' duration="{ms // 3600000}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"'
    if size is not None:
        res += f' size="{size}"'
    fields = [f"<dc:title>{escape(title)}</dc:title>"]
    if media.artist:
        fields.extend([
            f'<upnp:artist role="Performer">{escape(media.artist)}</upnp:artist>',
            f"<dc:creator>{escape(media.artist)}</dc:creator>",
        ])
    if media.album:
        fields.append(f"<upnp:album>{escape(media.album)}</upnp:album>")
    if media.image_url:
        fields.append(f"<upnp:albumArtURI>{escape(media.image_url)}</upnp:albumArtURI>")
    cls = "musicTrack" if is_track else "audioBroadcast"
    fields.append(f"<upnp:class>object.item.audioItem.{cls}</upnp:class>")
    fields.append(f'<res protocolInfo="{escape("http-get:*:" + mime + ":*")}"{res}>{escape(url)}</res>')
    item_id = quoteattr(media.queue_item_id or "ma")
    return ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
            f'<item id={item_id} parentID="0" restricted="1">' + "".join(fields) + "</item></DIDL-Lite>")


def spotify_start_snapshot(mass, media):
    return spotify_track_snapshot(mass, media)[:3]


def spotify_track_snapshot(mass, media):
    """Read only the exact Spotify AudioSource session, without claiming audio.

    MA 2.10.16 starts a source with its display name. Metadata may already
    have been reported to its session or may only be in the daemon cache.
    Never resolve stream details or start/restart a Spotify or WAV stream.
    Returns (media copy, diagnostic origin, known track duration, track URI).
    """
    owner = getattr(media, "source_id", None)
    token = getattr(media, "queue_session_id", None)
    if not owner or not token:
        return media, "not a selected source", None, None
    session = mass.players.get_audio_source_session(owner)
    if not session or session.playback_session_id != token:
        return media, "no matching source session", None, None
    provider = mass.get_provider(session.provider_instance_id)
    if provider is None or provider.domain != "spotify_connect":
        return media, "not Spotify Connect", None, None

    def valid(meta):
        uri = getattr(meta, "uri", None)
        title = getattr(meta, "title", None)
        return (isinstance(uri, str) and uri.startswith(("spotify:track:", "spotify:episode:"))
                and isinstance(title, str) and bool(title.strip()))

    meta = session.stream_metadata
    origin = "session"
    if not valid(meta):
        # The pinned Spotify provider retains the last normalized METADATA
        # event even before the initial HTTP request claims the source.
        # Only read this cache while its own active daemon targets this owner.
        daemon = getattr(provider, "_daemons", {}).get(session.source_id)
        if (daemon is None or not daemon.playing or not daemon.spotify_session_active
                or daemon.stop_called or daemon.active_player_id != owner
                or daemon.in_use_by_player not in (None, owner)):
            return media, "Spotify metadata not yet available", None, None
        meta = daemon.stream_metadata
        origin = "active daemon cache"
        # Avoid displaying a previous session's old track on a new handoff.
        stamp = getattr(meta, "elapsed_time_last_updated", None)
        if not valid(meta) or not isinstance(stamp, (float, int)) or not (0 <= time.time() - stamp <= 30):
            return media, "Spotify metadata not yet available", None, None

    def xml_text(value):
        if not isinstance(value, str):
            return None
        result = "".join(c for c in value if c in "\t\n\r" or
                         0x20 <= ord(c) <= 0xD7FF or 0xE000 <= ord(c) <= 0xFFFD
                         or 0x10000 <= ord(c) <= 0x10FFFF)
        return result or None

    title = xml_text(meta.title)
    if not title:
        return media, "Spotify metadata not yet available", None, None
    # Duration and stream_duration are deliberately NOT replaced on the wire:
    # this remains audioBroadcast with the existing live resource/size.
    return replace(media, title=title, artist=xml_text(meta.artist),
                   album=xml_text(meta.album), image_url=xml_text(meta.image_url)), origin, meta.duration, meta.uri
