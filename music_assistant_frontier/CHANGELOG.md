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
