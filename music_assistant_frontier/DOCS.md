# Native Frontier – separate test app

**Version:** 2.10.16.8. **App:** Music Assistant Frontier (slug
`music_assistant_covela_frontier`). The earlier stable app is not upgraded.
Both server instances use the same host ports; stop all other Music Assistant
server apps before starting this one. Do not copy or restore the older app's
database over this fresh app just to enable the new player provider.

## Setup

1. Install and start this new app only after its published image has built.
2. In Music Assistant's player providers, enable **Frontier Silicon (Native)**.
   Enter the network remote PIN. Optional comma-separated IP addresses are
   provided for devices missing from SSDP. No addresses are baked into the app.
3. For this test, do not enable the separate DLNA provider for these devices.
   The Frontier provider internally uses the physical receiver's UPnP renderer
   for external MA content and native FSAPI for power, volume, mute, sources,
   playback state, grouping and device-reported metadata. The player name
   remains the receiver's name; the native group name does not replace it.
4. Confirm both standalone players can switch on/off, play a MA track, stop
   and select native sources. On Block receivers, auto codec is on (FLAC for
   lossless content, MP3 for MP3/radio, AAC for identified AAC); FLAC is 24-bit
   with 44.1/48 kHz support. Flow mode off by default. Pause-as-stop on.
   The visible **Frontier: Ausgabeformat** selector offers automatic, FLAC,
   MP3, AAC and WAV. Stop playback before changing it; the next stream uses
   the selected codec. A native group uses the physical leader's choice.
   Set the same desired selection on both devices if either may become leader.
   For a diagnosis of a silent group member with lossless music, test the same
   title with MP3 first; change back to automatic afterwards if appropriate.
5. Under MA's built-in **Sync Group Player** create a saved group with just
   these Frontier players. Do not create a Universal Group. The native
   provider issues hardware create/add/remove/destroy commands via FSAPI,
   verifying the group identity/roles. MA sends only one stream to the
   group leader; Frontier AudioSync distributes it to the clients.
6. Start a known music track on the saved sync group. In the log, find
   `Frontier native audio:` and inspect server, attached clients and
   source_streamable. Listen to both devices, compare their displays and
   verify that they actually keep playing in sync. Stop the group, then play
   each device separately; replay the same saved MA group.
7. Test external device Spotify Connect, MA Spotify Connect, Tidal, radio,
   NFS, native inputs and a natural/skip title transition separately.

## Boundaries and rollback

Metadata is sent with the initial (or standard next) URI in simple DIDL-Lite
with track duration, performer, album and art where available. FSAPI metadata
is read from the receiver; the firmware does not expose a verified metadata-only
write. Continuous MA Spotify Connect remains a live stream and is not promised
to expose every song's metadata on device displays. No same-URI refresh,
forced ICY or early Spotify pre-cue. The standard MA Spotify Connect and
queue management are retained instead of porting previous custom overrides.
Native group source compatibility and audible synchrony remain hardware
acceptance criteria: a known non-streamable source is refused; no second
independent audio stream is started as a fallback. Group command payloads
follow documented FSAPI and the archived firmware handler inventory, but
create/destroy and external DLNA distribution still need live confirmation
on the VR-120 and Block-C.

Source and group metadata reflect actual hardware reads, not guessed values.
No clock/debug commands or firmware changes. The implementation is not an
UNDOK UI copy. For returning to the former app, stop MA Frontier, dissolve
a remaining native group in MA or UNDOK if necessary, and start the unchanged
old app. No data migration is performed.
