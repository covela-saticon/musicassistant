"""Run title-update regression checks in the actual release image."""

import asyncio
import json
import sysconfig
from pathlib import Path
from unittest.mock import MagicMock, patch

from music_assistant_models.enums import MediaType, ContentType, PlaybackState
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
from music_assistant.constants import CONF_HTTP_PROFILE
from music_assistant.providers.universal_group.constants import CONF_UGP_DLNA_GAPLESS
from music_assistant.providers.universal_group.player import UniversalGroupPlayer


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
    player.get_config_value.return_value = True
    player.get_config_value.side_effect = None
    for value in (False, None, "true", 1):
        media.custom_data = {"ugp_gapless_initial": value}
        assert await GaplessAudioSource.create(player, media, media.uri) is None
    media.custom_data = {"ugp_gapless_initial": True}
    with patch.object(GaplessAudioSource, "_create_group_member", return_value=None) as create:
        await GaplessAudioSource.create(player, media, media.uri)
        create.assert_awaited_once()


def check_group_policy() -> None:
    group = MagicMock()
    group.player_id = "group"
    group.is_dynamic = False
    group.get_config_value.side_effect = lambda key, default: (
        True if key == CONF_UGP_DLNA_GAPLESS else default
    )
    members = tuple(MagicMock() for _ in range(2))
    outputs = {}
    raw = {}
    for idx, member in enumerate(members):
        member.state.playback_state = PlaybackState.IDLE
        member.active_output_protocol = None
        target = MagicMock()
        target.player_id = f"dlna-{idx}"
        target.provider.domain = "dlna"
        outputs[member] = target
        target.get_config_value.side_effect = lambda key, default: (
            "forced_content_length" if key == CONF_HTTP_PROFILE else True
        )
        for key in (
            CONF_EXPERIMENTAL_GAPLESS_SOURCE,
            CONF_EXPERIMENTAL_GAPLESS_GROUP,
            CONF_EXPERIMENTAL_GAPLESS_PRECUE,
        ):
            raw[target.player_id, key] = True
    group.mass.players._select_best_output_protocol.side_effect = (
        lambda member: (outputs[member], None)
    )
    group.mass.config.get_raw_player_config_value.side_effect = (
        lambda player_id, key, default: raw.get((player_id, key), default)
    )
    output = AudioFormat(content_type=ContentType.FLAC, sample_rate=44100, bit_depth=24)

    def policy() -> tuple[bool, bool]:
        return UniversalGroupPlayer._group_gapless_policy(group, members, output)

    # Old installs must remain continuous, despite stale enabled member settings.
    assert policy() == (False, False)
    raw["group", CONF_UGP_DLNA_GAPLESS] = True
    assert policy() == (True, True)
    raw["dlna-1", CONF_EXPERIMENTAL_GAPLESS_GROUP] = False
    assert policy() == (False, False)
    raw["dlna-1", CONF_EXPERIMENTAL_GAPLESS_GROUP] = "false"
    assert policy() == (False, False)
    raw["dlna-1", CONF_EXPERIMENTAL_GAPLESS_GROUP] = True
    raw["dlna-1", CONF_EXPERIMENTAL_GAPLESS_PRECUE] = False
    assert policy() == (True, False)
    group.is_dynamic = True
    assert policy() == (False, False)


check_group_policy()
check_entries()
check_group_item_identity()
asyncio.run(check_separate_opt_in())
print("PASS: DLNA title settings, Unicode metadata, forced content length and group startup identity.")
