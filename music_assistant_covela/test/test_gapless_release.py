"""Run title-update regression checks in the actual release image."""

import asyncio
import json
import sysconfig
from pathlib import Path
from unittest.mock import MagicMock

from music_assistant_models.enums import MediaType, ContentType
from music_assistant_models.media_items import AudioFormat
from music_assistant_models.player import PlayerMedia

from music_assistant.helpers.upnp import create_didl_metadata
from music_assistant.providers.dlna.constants import (
    CONF_COMBINE_ARTIST_TITLE,
    CONF_EXPERIMENTAL_GAPLESS_GROUP,
    CONF_EXPERIMENTAL_GAPLESS_PRECUE,
    CONF_EXPERIMENTAL_GAPLESS_SOURCE,
    CONF_EXPERIMENTAL_LIVE_METADATA,
    PLAYER_CONFIG_ENTRIES,
)
from music_assistant.providers.dlna.gapless_source import GaplessAudioSource
from music_assistant.helpers.audio import calculate_content_length


def check_entries() -> None:
    entries = {item.key: item for item in PLAYER_CONFIG_ENTRIES}
    assert CONF_EXPERIMENTAL_LIVE_METADATA not in entries
    keys = (
        CONF_COMBINE_ARTIST_TITLE,
        CONF_EXPERIMENTAL_GAPLESS_SOURCE,
        CONF_EXPERIMENTAL_GAPLESS_GROUP,
        CONF_EXPERIMENTAL_GAPLESS_PRECUE,
    )
    root = Path(sysconfig.get_path("purelib")) / "music_assistant" / "translations"
    for lang in ("en", "de"):
        labels = json.loads((root / f"{lang}.json").read_text())
        for key in keys:
            assert entries[key].default_value is False
            assert labels[f"provider.dlna.config_entries.{key}.label"]
    media = PlayerMedia(
        uri="http://server/track.flac",
        media_type=MediaType.AUDIO_SOURCE,
        title="L’été & soleil",
        artist="Beyoncé",
    )
    xml = create_didl_metadata(
        media, combine_artist=True, include_stream_metadata=True,
        unicode_text=True, live_track_id="segment",
    )
    assert "Beyoncé - L’été &amp; soleil" in xml
    assert "&#233;" not in xml
    source = object.__new__(GaplessAudioSource)
    source.player = MagicMock()
    source.player.get_config_value.return_value = "forced_content_length"
    source.group = None
    source.group_stream = None
    source.output = AudioFormat(content_type=ContentType.FLAC, sample_rate=44100, bit_depth=24, channels=2)
    response = source._create_response()
    assert response.content_length == calculate_content_length(source.output, 12 * 3600)
    assert response.keep_alive is False


def check_group_item_identity() -> None:
    source = object.__new__(GaplessAudioSource)
    source.group = MagicMock()
    source.group_stream = MagicMock(queue_id="group")
    source.session = None
    source.media = PlayerMedia(uri="group", title="Reverence", queue_item_id="item-1")
    source._last_group_media = source.media
    source._last_group_item_id = "item-1"
    source._group_initial_item_seen = False
    source.group.state.current_media = PlayerMedia(
        uri="new", title="Reverence (Radio Edit)", source_id="group", queue_item_id="item-1",
    )
    assert source._metadata() == (source.media, None)
    source.group.state.current_media = PlayerMedia(
        uri="next", title="Next song", source_id="group", queue_item_id="item-2",
        duration=180, elapsed_time=1,
    )
    snapshot, identity = source._metadata()
    assert snapshot.queue_item_id == "item-2"
    assert snapshot.duration == 180
    assert snapshot.stream_duration == 179
    assert identity is None


async def check_separate_opt_in() -> None:
    player = MagicMock()
    player.get_config_value.side_effect = lambda key, default: key == CONF_EXPERIMENTAL_GAPLESS_SOURCE
    media = PlayerMedia(uri="group", media_type=MediaType.FLOW_STREAM)
    assert await GaplessAudioSource.create(player, media, media.uri) is None


check_entries()
check_group_item_identity()
asyncio.run(check_separate_opt_in())
print("PASS: DLNA title settings, Unicode metadata, forced content length and group startup identity.")
