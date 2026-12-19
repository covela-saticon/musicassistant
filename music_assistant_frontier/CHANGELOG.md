# 2.10.16.16 – Restore Stable .6 Spotify Connect handoff

- Restore only the Spotify Connect handoff changes from Stable .6
  (f98e8e0185d69578c8e9ab1bf735ce047e2d6744): active buffering means playback
  intent, request Soloist playback state after session activation, reject deferred
  starts after deactivation, and restore handoff debug logs.
- No changes to native Frontier provider, group lifecycle, audio formats, relay,
  metadata, queue contents or gapless playback. No automatic queue clearing.
- The separate DLNA-specific pause-as-stop queue correction is not transplanted
  into Frontier hardware handling. Source switching requires hardware testing.

# 2.10.16.15 – Continuous Spotify Connect for long-term listening

- Remove both Spotify-specific receiver metadata experiments (.12 initial
  snapshot and .14 WAV segment switching), including the optional switch.
- Restore the original continuous PCM relay and ordinary DIDL handoff.
- Keep the .13 paused native Spotify group join fix, native multiroom,
  codec selection, finite-track SetNext and standard MA Spotify Connect.
- No changes to Tidal, radio, local playback, or standard MA metadata.
- Radio-to-Spotify takeover is a separate unresolved issue; not changed.

# 2.10.16.14 – Optional Spotify Connect metadata transitions (WAV)

- Default continuous audio is unchanged.
- Opt in on the physical group leader (or standalone WAV player) to send new DIDL
  via SetNext and rotate WAV segments on Spotify track URI changes.
- Native group WAV16 and explicit standalone WAV24 formats stay unchanged;
  one upstream PCM request spans all segments. No radio/Tidal/local changes.
- Known limitation: device recues/buffers at the boundary, audible gap possible;
  metadata timing is best effort, not sample-accurate. No duration required.
- The physical test confirmed changes to title/artist/album; cover rendering
  and integrated Spotify transitions remain hardware acceptance tests.

# 2.10.16.13 – Paused native Spotify group join

* User hardware log: group formation failed before MA Spotify playback, because an independently paused native Spotify source returned FS_FAIL to play.control=0. The affected Block reported sys.mode=1 (Spotify), play.status=3 (paused), group.state=0.
* Only the group preparation step now skips Stop when the device has no MA-owned media and fresh FSAPI readbacks confirm that the currently selected source ID is Spotify and playback is paused. Other stops still require the existing behavior; actual hardware group membership is still verified.
* All audio formats, buffering, Spotify metadata of .12, normal Stop, Tidal and local playback remain unchanged.

# 2.10.16.12 – Initial Spotify Connect metadata

* Read the current Spotify AudioSource session (or the fresh, active daemon metadata cache before stream claim) at the initial Frontier URI handoff. Include title, artist, album and artwork in the existing DIDL.
* Keep the live audioBroadcast class, resource URI, size and omitted resource duration unchanged. The native display's track duration and in-stream title updates are not solved by this change; no extra SetAVTransportURI, SetNext, pause or stop.
* No changes to Tidal, local tracks, radio, PCM/FLAC routing, WAV relay, native AudioSync or other applications.

# 2.10.16.11 – Native group WAV bandwidth compatibility

* Hardware logs from .10: 44.1 kHz/24-bit WAV delivery averaged about 2 Mbit/s despite 62.94 seconds of queued audio and zero waits for PCM. 48 kHz/24-bit WAV did not start and the group became idle; the exact hardware limit remains unproven.
* Native hardware groups use stereo PCM WAV 16-bit at 44.1/48 kHz (1.4112/1.536 Mbit/s). A 24-bit source is converted to 16-bit PCM by MA; this is a deliberate compatibility tradeoff, not bit-perfect output for those sources.
* Standalone FLAC24, standalone explicit WAV24, MP3/AAC routing, native AudioSync, DIDL and the .10 on-demand delivery remain unchanged. RIFF size, sample alignment, internal PCM format, live reserve and replay budget now use the actual bit depth.
* Regression checks cover both WAV depths and rates, exact HTTP Content-Length/byte ranges, scoped 16-bit conversion and unchanged 24-bit standalone output. Hardware playback validation remains pending.

# 2.10.16.10 – Frontier WAV on-demand delivery

* UNDOK reference measurement (working 44.1 kHz/16-bit WAV): 8 MiB received in 2.213 s, equivalent to 47.6 s of audio. The independent Ubuntu HTTP probe measured 30.3 Mbit/s, not the radio's internal buffer. UNDOK returned HTTP 200 even to Range requests.
* Remove the redundant two-second ahead limit in the WAV relay. Feed audio on demand, with a bounded 16 MiB unread-data budget plus a 60-second replay window; retain actual receiver/network backpressure. Recheck capacity after asynchronous reads so reconnects cannot overwrite unread samples.
* For finite non-realtime Frontier WAV music tracks only, select the core MA GAPLESS_BURST profile (60-second opening burst, then 1.1x). Keep standard MA source pacing, concurrency limits and live stream timing. Bank a three-second initial reserve for live WAV to tolerate jitter; startup may be delayed by up to six seconds when data is slow.
* Retain the proven 24-bit RIFF, fixed Content-Length, HTTP Range/reconnect, codec selection, media metadata and native AudioSync. Do not copy duplicate Content-Length headers or discard working Range support merely because UNDOK ignored Range on the independent test.
* Record WAV delivery metrics at DEBUG level every 15 seconds (queued PCM, source read, PCM wait and socket write maxima). Regression tests exercise the larger bounded buffer, reconnection, live startup reserve and verify the actual patched pacing condition is limited to the intended path.
* Physical playback and the long live/track duration limits of .9 still require device verification.

# 2.10.16.9 – Native group lossless WAV

* Direct hardware tests: canonical 24-bit stereo PCM WAV with exact HTTP length worked on both Block radios; an open/chunked WAV did not. A one-hour declared WAV played on both over a 35-second trial with a Range reconnection.
* Automatic output: lossless standalone FLAC24, lossless group WAV24, MP3/AAC as MP3. Known FLAC radio remains lossless. Unknown radio codec falls back to MP3; legacy AAC selector migrates to MP3.
* One renderer URI and one normal MA PCM source per WAV playback. Canonical PCM tag 1, 44.1/48 kHz, MIME audio/x-wav, fixed length, DIDL size, HEAD without source claim, and byte-exact bounded Range replay (60 seconds, 25-second disconnected grace).
* Finite length uses MA duration metadata; a discrepancy of up to one second on short EOF is padded, larger mismatch logged. Live WAV has a one-hour declaration; continuous multi-hour playback and MA-integrated audio quality must be verified on hardware.
* Native grouping, metadata on URI handoff, FSAPI controls and previous app remain isolated. No new firmware, parallel member streams or independent clock manipulation.
* Includes HTTP reconnect, source serialization, codec selection, PCM format, and RIFF regression checks.

# 2.10.16.8 – Frontier output diagnostic

* Visible single selector **Frontier: Ausgabeformat**: automatic, FLAC, MP3, AAC, WAV. Native group uses the leader's selection.
* Fixed selections override automatic format rewriting for MA-served music, radio and live sources; externally supplied URLs remain unchanged.
* Existing native group transport and 24-bit FLAC compatibility unchanged. MP3 group playback confirmed by user on .7; FLAC distribution requires further hardware testing.
* Regression tests cover the actual resolved URI and option values. No fallback to separate member streams.

# 2.10.16.7 – Frontier Native (experimental)

* Separate application from the Covela Stable / Meta Test app.
* New native physical player provider on the pinned original MA 2.10.16 base.
* FSAPI discovery, power, volume, mute, source selection, display metadata,
  native group formation and verified member changes.
* Built-in Sync Group Player integration, hardware AudioSync, one MA stream.
* UNDOK-style simple DIDL transport metadata, per-source codec selection,
  provider-only FLAC 24-bit compatibility.
* No inheritance of the previous Universal Group, Spotify pre-cue, global
  stream-controller, queue or same-URI metadata experiments.
* Requires physical device acceptance testing.
