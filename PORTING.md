# Porting and regression record

## Provenance
- Official server 2.11.0: dd04057ff91fbfa138bbf52853fe99013a82f65e
- Last known-good Meta Test overlay: ca53b6587291f59f3af6cc9023c528b82311f888
- Exact historical overlay base: 6a730449f3b740f506fd8577c326f92f4dddcf1c
- Previous Frontier module experiment: a2611341eb2f65be31deaefc303b3ce43635e303

MA 2.11 splits control and output into PlayerProtocol. A wholesale 2.10 overlay
would replace incompatible server functionality, so each behavior needs a
small port and a regression test.

## Parity matrix (2.11.0-covela2.1 development milestone)

| Feature | Status |
| --- | --- |
| Native device power via FSAPI | Ported from previous module; hardware test pending |
| Central Frontier configuration | Automatic profile for identified Frontier/Block DLNA outputs, independent of FSAPI, no per-device clicking |
| 24-bit FLAC | Fixed FLAC24 for identified Frontier/Block, 44.1/48 kHz; explicit scope; audio test pending |
| Metadata initial and enqueued tracks | Title/artist/album/art/duration when known; renderer scope; no new UPnP command or HTTP transport flags |
| Initial group metadata | Independent group domain, forwards available snapshot; actual receiver behavior not guaranteed |
| Spotify Connect changing metadata/segmented gapless | Ported segment producer and session-scoped Spotify queue metadata; disabled by default; hardware validation pending |
| Group gapless and early next title preparation | Ported for initially started Covela group members with common FLAC24; optional early title pre-cue; hardware validation pending |
| Group dynamic common codec and source sample rate | Ported common codec/rate/depth selection based on known source info and member capabilities; falls back to original behavior for incompatible profiles |
| Group native power aggregation | Ported native aggregation (any off = off, all on = on, unknown otherwise) and native group fan-out; test actual members |
| Queue switching, release Tidal stream, Spotify session cleanup | MA 2.11 already has queue stop/release on pause-as-stop and source session ownership/deferred release; kept upstream; verify handoffs on hardware |
| Radio output MP3, pause = stop | Fixed scoped playback policy; verify radio independent of music |
| Complete 2.10 HTTP length/profile behavior | Prior tested fixed-length segment option only; ordinary 2.11 transport unchanged |

Duration for a continuous stream is a display hint, not content length. Some
receivers may stop at it; this experimental metadata path must be tested before
promotion. Unknown length is omitted. Disable extended metadata centrally if
needed. No source stream is opened just to fetch metadata.

The group uses a scoped adaptation of the official group audio implementation underneath and
does not claim synchronized or bit-identical output. Existing app, original
group provider and their settings are left unchanged.

## Upgrade procedure
1. Freeze known-good app source and image tag; record exact upstream release
   revision in Dockerfile and this document.
2. Compare the next upstream release against the pinned source meeting points:
   DLNA play/enqueue, stream audio format, PlayerProtocol, live sessions and
   UniversalGroupPlayer. Review each old/new context in patches/edits.json.
3. Run install.py against a clean copy of the exact release; abort on mismatch
   or provider domain collision. Never overwrite whole upstream modules.
4. Update version, release-version, base image, revision check; run full tests
   on both image architectures, publish unique tag only on success.
5. Install separately with a backup. Stop other MA apps first, configure DLNA,
   Frontier Silicon and Covela Universal Group. No automatic migration or
   sharing of databases. Editable profile defaults run only for recognized Frontier/Block outputs while the extension is enabled; do not rewrite user config.
6. Verify all parity rows below on hardware. Record actual outcome per source
   and per player. Promote only after complete acceptance; keep previous
   image and backup for immediate rollback.

## Hardware acceptance tests (not yet run)
- Block VR-120 and BlockC individual Tidal/NFS 16-bit and 24-bit FLAC: actual
  wire codec/bit depth, cover, title, artist, album, duration and seek remainder.
- Album Dark Side of the Moon: uninterrupted transition, flow disabled and
  optional early preparation toggled, single and group, no buffering artifacts.
- Spotify Connect: select, consecutive tracks, skip and seek, duration/metadata
  changes; switch to Tidal and back without restarting provider.
- Radio Cosmo MP3 and AAC station: MP3 output when selected, title and unknown
  duration; Tidal afterward still lossless.
- Group on/off for all on, mixed, all off and unreachable members; individual
  control after group stop; original group behavior unaffected.
- Compare network requests and audio to Meta Test before any change in
  DLNA flags, transfer profile, stream segmentation or length semantics.

## Rollback
Stop Covela1; restart the unchanged prior app. Do not copy a newer database back
into the old instance. Remove the Covela1 repository only if desired.

## Covela1.2 settings and implementation
- In Frontier Silicon enable **Spotify Connect: Titelwechsel ohne Unterbrechung** for direct Spotify
  Connect; optionally enable **Universal-Gruppe: Titelwechsel ohne Unterbrechung** for the
  Covela group. These are off by default until the hardware is tested.
- **Early next-title preparation** only predicts the next Spotify URI; the
  segment only receives audio after that URI is reported as playing. It does
  not fetch music from a second source. Group initial starts only; late joins
  use the standard shared stream.
- Tidal/NFS individual playback uses official Player Queue (SetNext) by default
  when the DLNA renderer supports ENQUEUE. Do not select continuous mode just
  to test the experimental Spotify handoff. 
- Dynamic codec is selected per group session, not per title inside an active
  stream. Radio MP3, lossless FLAC24, AAC where available. In a mixed group with
  incompatible outputs keep official fallback. Members may still have different
  DSP/channels and transport timing. No guarantee of bit-identical output.
- Group power aggregation only enables native fan-out when all configured
  members have a power control; explicit fake power remains an upstream option.
- Spotify queue snapshots are consumed only for optional pre-cue; they do not
  alter Spotify playback or queue ordering. Session resets clear the cache.

## Covela2.1 profile correction
The former "Apply profile" action skipped every device without native FSAPI
control, a known idle power state, and a narrow model match. The fixed audio
policy now recognizes the actual DmrDevice or its underlying UPnP description
and depends on the loaded Frontier provider, not a successful power probe.
It takes effect dynamically without writing player settings. The five
overridden settings are hidden in the Frontier DLNA configuration.
Native power continues to require a valid local FSAPI response. Unknown
devices and original groups are not modified. Gapless retains the previous
Stable labels and independent switches; transport flags are not modified.
The group uses common format selection and stop-as-pause; heterogeneous
groups still fall back to supported formats rather than forcing unsupported
audio. No hardware verification yet.

## Home Assistant app versioning
App releases use MA's three-part base version plus a monotonically increasing
numeric fourth component (e.g. 2.11.0.3). The previous custom suffix
covela1.2/covela2.1 is not ordered by AwesomeVersion. Keep the display name
independent and the existing slug unchanged. The running MA base is 2.11.0.

## 2.11.0.4: visible, editable Frontier defaults
Supersedes the fixed profile above. Keep every standard DLNA config entry and original choice. Default to source automatic (additional choice in regular playback quality), FLAC live, MP3 radio, 44.1/48 kHz 24-bit only and pause-as-stop. Explicit user choices, including False and 16-bit selections, take priority. Covela group respects members' selected formats; differing choices use per-member output. No changes to original universal group or title handoff. Hardware tests required.
