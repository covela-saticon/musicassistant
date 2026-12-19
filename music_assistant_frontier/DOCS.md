# Native Frontier – separate test app

**Version:** 2.10.16.14. **App:** Music Assistant Frontier (slug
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
   and select native sources. Use **Frontier: Ausgabeformat → Automatisch
   (nach Quelle)** on both players. Lossless music uses FLAC24 when alone
   and WAV16 when acting as a hardware group leader (including 24-bit source material). MP3 remains MP3;
   AAC is converted to MP3. Recognized FLAC radio stays lossless; unknown
   radio formats default to MP3. Flow mode off by default, Pause-as-stop on.
   A fixed FLAC selection still uses WAV in a native group; fixed WAV also
   enables the WAV relay standalone. The old AAC option is mapped to MP3.
   Stop playback before changing the format.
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

## Native WAV compatibility

A standard 44-byte PCM RIFF header, stereo 16-bit in native groups
and 24-bit for explicit standalone WAV, 44.1 or 48 kHz
(as known from the source; 44.1 kHz when unavailable), HTTP and DIDL
`audio/x-wav`, Content-Length and byte Range mirror the successful
hardware test. Only the physical leader can GET the URI; HEAD does not
claim a source. The relay uses one normal MA PCM streaming path, not a
second media provider request per retry. The unnecessary two-second forward
limit is removed. PCM is supplied on demand up to a depth-scaled unread-data budget (about 10.7 MiB for group WAV16,
16 MiB for WAV24), plus up to 60 seconds of replay history.
The only relay limit is memory/socket backpressure; MA's existing single-track
GAPLESS_BURST (60-second initial burst, then 1.1x) is used for non-realtime
Frontier WAV music tracks. Other codecs and upstream source pacing remain
unchanged. Live PCM has its own three-second opening reserve, waiting at most
six seconds for available data, then is delivered at the producer's pace.
There is a 25-second reconnect window; missing old Range or arbitrary forward
seek is refused. DEBUG log lines `Frontier WAV delivery` show queued PCM,
source read waits, consumer data waits and socket write waits.
Finite WAV length is calculated from available MA duration metadata,
not measured sample count; a short natural EOF of at most one second
is padded, substantial mismatches log a warning. A live WAV declares
one hour, as in the direct test; a full hour and rollover have not been
verified. Unknown-length chunked WAV failed the device test.
Known 24-bit PCM is reduced to 16-bit only for group WAV; this is not
bit-perfect for 24-bit source material. The observed receiver-side rate
near 2 Mbit/s is a hypothesis, not a measured firmware specification.
Run real device tests for local FLAC, Tidal, Spotify Connect, FLAC radio,
track changes and repeat switching between group and individual playback.

## Boundaries and rollback

Metadata is sent with the initial (or standard next) URI in simple DIDL-Lite
with track duration, performer, album and art where available. FSAPI metadata
is read from the receiver; the firmware does not expose a verified metadata-only
write. Continuous MA Spotify Connect remains the default. On the physical group leader,
enable **Spotify Connect: Metadaten bei Titelwechsel (WAV)** to opt into new
DIDL at track boundaries: the native SetNext action cues a new WAV URI and
the single upstream PCM request continues into it. Restart playback after
changing the setting. The option applies only to Spotify Connect when WAV
is already selected (automatic group WAV16 or explicit standalone WAV24);
it does not force any codec. Title, artist, album and art are passed where
available; no duration is asserted. The LAN tests confirmed both current
URI and title/artist/album changes on the master, but both tests had a short
audible gap. Firmware client buffering/recue is expected, and cover display
plus metadata-to-audio alignment are not yet hardware-verified. A rejected
SetNext leaves the current stream continuous. No same-URI refresh or forced ICY. The standard MA Spotify Connect and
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

## Spotify Connect metadata (.12)

No new settings. Initial title, artist, album and artwork are sent when available. Start Spotify Connect on a player or native group; enable DEBUG to inspect `Frontier Spotify initial metadata`. The current stream is not restarted to refresh the display. Hardware display acceptance, live track duration and subsequent title changes remain to be tested.

## Paused native Spotify and grouping (.13)

A verified paused standalone native Spotify source can join a native group without a redundant FSAPI Stop. Other source types, active playback and MA-owned playback retain the normal Stop behavior.
