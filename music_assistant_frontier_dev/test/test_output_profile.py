"""Regression checks for the provider-scoped output policy."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from music_assistant_models.enums import ContentType, MediaType

from music_assistant.controllers.streams.output_policy import (
    CONF_AUTO_OUTPUT_CODEC,
    CONF_FORCE_FLAC_24,
    CONF_RADIO_OUTPUT_CODEC,
    OUTPUT_AUTO_AAC,
    OUTPUT_PLAYER_DEFAULT,
    get_group_output_policy,
    get_http_output_policy,
)

PROFILE = {
    CONF_AUTO_OUTPUT_CODEC: OUTPUT_AUTO_AAC,
    CONF_RADIO_OUTPUT_CODEC: "mp3",
    CONF_FORCE_FLAC_24: True,
}


def _mass():
    mass = MagicMock()
    mass.config.get_raw_core_config_value.side_effect = lambda domain, key, default: default
    return mass


def _member(profile):
    member = MagicMock()
    member.config.values = {}
    member.get_config_value.side_effect = profile.get
    member.get_group_output_config_override.side_effect = profile.get
    return member


def test_single_profile():
    policy = get_http_output_policy(_mass(), _member(PROFILE), ContentType.MP3)
    assert policy.select(MediaType.RADIO, None) == ContentType.MP3
    assert policy.select(MediaType.AUDIO_SOURCE, None) == ContentType.FLAC
    for codec in (ContentType.FLAC, ContentType.AAC, ContentType.MP3):
        audio = SimpleNamespace(codec_type=codec, content_type=codec)
        assert policy.select(MediaType.TRACK, audio) == codec
    assert policy.uses_24bit_flac(MediaType.AUDIO_SOURCE, ContentType.FLAC)
    assert not policy.uses_24bit_flac(MediaType.RADIO, ContentType.MP3)


def test_group_profile_only_when_all_members_match():
    mass = _mass()
    members = {"one": _member(PROFILE), "two": _member(PROFILE), "other": _member({})}
    mass.players.get_player.side_effect = members.get
    policy = get_group_output_policy(mass, ["one", "two"], ContentType.MP3)
    assert policy.flac_24 is True
    assert policy.select(MediaType.AUDIO_SOURCE, None) == ContentType.FLAC
    for ids in (["one", "other"], ["one", "offline"], []):
        policy = get_group_output_policy(mass, ids, ContentType.MP3)
        assert policy.flac_24 is None
        assert policy.mode == OUTPUT_PLAYER_DEFAULT
        assert policy.fallback == ContentType.MP3


def test_disable_explicit_24_bit_preference():
    profile = {**PROFILE, CONF_FORCE_FLAC_24: False}
    policy = get_http_output_policy(_mass(), _member(profile), ContentType.FLAC)
    assert not policy.uses_24bit_flac(MediaType.TRACK, ContentType.FLAC)
    assert policy.select(MediaType.RADIO, None) == ContentType.MP3


if __name__ == "__main__":
    test_single_profile()
    test_group_profile_only_when_all_members_match()
    test_disable_explicit_24_bit_preference()
    print("Frontier output profile checks passed.")
