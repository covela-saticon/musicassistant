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
