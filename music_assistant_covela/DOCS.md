# Music Assistant Covela Stable – Meta Test

## Release

Isolated metadata test based on Stable .6 and Gapless DEV ac46c081. Known track durations are forwarded in DLNA metadata; unknown durations remain absent. Display updates on continuous streams use the existing optional segmented handoff where supported. The actual VR-120 display response needs a hardware test. Early preparation remains disabled by default.

Official Music Assistant 2.10.16 runtime, with the exact source changes from
`covela-universal-stable-auto-output` at commit
`98c3bda7c1e3d77de5c53c044b9281aa4a5ebf46`.

Includes:
- Dynamic common FLAC output (44.1/48 kHz, 24-bit) for Universal Groups.
- Global source-based MP3/AAC/FLAC output preferences and optional radio-only MP3.
- Spotify Connect handoff fixes.
- DLNA pause-as-stop releases the queue session and retains all items.
- DLNA title updates for Spotify Connect and Universal Groups, with Unicode display text and three opt-in settings. For compatible DLNA hardware use FLAC 24-bit and forced content length; disable group title updates if the renderer has problems.

- Automatic native Frontier Silicon device power (including Block VR-120 and Block C) using the default FSAPI PIN 1234. No separate provider or manual addresses are needed.
- Native Universal Group power reflects all member devices. Select Native under Power control if a previous Fake control was explicitly configured. Normal stop and individual control remain separate from physical group power.

## Installing and migrating

Make a Home Assistant backup of your current Music Assistant DEV SERVER first.
Disable its watchdog and start-on-boot and stop it. Install Covela Meta Test but
do not start it until its data copy is ready. Do not remove the DEV app.

These apps have separate private /data directories. With both apps stopped,
copy the contents of the old /data directory to the new /data directory
using authorized Home Assistant host access. Preserve hidden files, including
the database, settings, credentials and encryption key, and any local state.
Do not overwrite the destination's Supervisor-managed options.json (contains
app-specific options). Do not copy old DEV app options or share a live database.
Do not upload any of these files to GitHub.

Keep the original data untouched. After copying, start only Covela Meta Test and
check groups, players, playlists, music providers, account logins and streaming.
If any problem arises, stop Covela Meta Test and restart the original DEV app.

This is a custom release. Future official Music Assistant versions do not
replace it automatically. Releases are explicitly versioned in this repository.
