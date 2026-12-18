"""DIDL handoff based on the UNDOK renderer contract; never re-set a live URI."""

from __future__ import annotations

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
