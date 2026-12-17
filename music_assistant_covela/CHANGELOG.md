# 2.10.16.5

- Individual Frontier renderers: describe known songs from audio sources or single-player flow streams as DIDL musicTrack, with a Performer artist role, following the original UNDOK metadata structure.
- Existing regular track metadata, radio, unknown durations, group output and gapless metadata paths remain unchanged. Preserve resource duration, URL, protocolInfo, HTTP content length and codec, and send no additional transport commands.
- Hardware validation pending. Same pinned MA 2.10.16 base, same app slug and database schema.
- 2.10.16.4 was reserved for a deferred native group experiment and was not offered as an app update.

# 2.10.16.3

- App name: Music Assistant. Description: Custom-Anpassungen für Frontier-Boxen.
- Sidebar title unchanged; only packaging metadata changed, same executable code and data.

# 2.10.16.2

- Sidebar title: Music Assistant (original name).
- Numeric app version for reliable Home Assistant update detection.
- Same pinned MA 2.10.16 base, unchanged audio code, settings and app slug.

# 2.10.16-covela.6-meta.1

- Isolated test app based on unchanged release 2.10.16-covela.6.
- Gapless DEV at ac46c081: source track identity, consistent FLAC and DIDL tags, optional early preparation (off by default).
- Pass known duration and position through source and group metadata snapshots; add known current track duration to regular DLNA display metadata without changing stream flags or HTTP content length.
- Preserve unknown durations as absent. Extend metadata diagnostics and regression tests.
- Existing audio, codec, power, and stream-limit changes retained.

# 2.10.16-covela.6

- Automatically discover native Frontier Silicon power control, including Block VR-120 and Block C renderers.
- Expose true on/standby on individual Universal Players using FSAPI, without separate devices or manual IP configuration.
- Universal Groups with native-capable members report on only if all members are on; power commands switch individual members without pinning a playback group.
- Preserve independent player control, previous audio output, gapless title updates and Spotify Connect fixes.

# 2.10.16-covela.5

- Update DLNA titles during Spotify Connect and Universal Group playback on compatible renderers.
- Keep the tested forced-content-length profile and low-latency pacing for segmented FLAC playback.
- Preserve Unicode artist, title and album text.
- Replace the old same-URI metadata experiment with three readable opt-in configuration options, localized in German and English.
- Retain all previous Covela audio output, pause-as-stop and provider stream-limit fixes.

# 2.10.16-covela.4

- Fix DLNA "Replace Pause with Stop": stop the queue session and release its provider stream slot without deleting items or changing the concurrent stream limit.
- Preserve the queue resume position and normal pause behavior.
- Regression-tested on amd64 and arm64 against the actual Stable container runtime.
- All previous Covela changes remain included.

# 2.10.16-covela.3

- Based on upstream Music Assistant 2.10.16.
- Preserves the tested source-aware codec selection for radio and music, dynamic
  24-bit FLAC group output, and Spotify Connect fixes.
- Stable runtime; no development build on startup.
