# 2.11.0rc10-frontier.modules.2
- Add separate, opt-in Frontier Block Audio Profile with explicit configuration actions for official FLAC 24-bit sample-rate/quality settings, radio MP3, and pause-as-stop.
- Validate advertised options and use the normal MA player config API on confirmed idle Block devices only.
- No automatic rewriting of user settings. Standard DLNA options remain manually editable after module removal.
- Test the two sideload manifests and actual MA configuration action API in the build.

# 2.11.0rc10-frontier.modules.1
- Separate official 2.11 RC10 image using the external provider loader, without Core overlays.
- Native power module: centralized FSAPI PIN, constrained local identification, confirmed state, safe endpoint changes.
- Isolated regression tests and build-time MA API import checks.
- No transfer of the old patched audio/group/queue internals.
