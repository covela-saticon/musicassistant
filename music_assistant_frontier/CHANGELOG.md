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
