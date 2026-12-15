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
