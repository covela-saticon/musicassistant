# Covela Stable migration inventory

The reference is the tested Covela Stable source commit
`98c3bda7c1e3d77de5c53c044b9281aa4a5ebf46`. The unmodified server ancestor
is `6a730449f3b740f506fd8577c326f92f4dddcf1c`. Their compare contains
53 commits, 43 changed files (including tests, translations and packaging).
The Home Assistant add-on repository branch is separate. This inventory is
a source comparison, not a verification of the currently installed container.

Reference comparison:
https://github.com/covela-saticon/musicassistant/compare/6a730449f3b740f506fd8577c326f92f4dddcf1c...98c3bda7c1e3d77de5c53c044b9281aa4a5ebf46

## Device-specific behavior

| Existing behavior | Code / reference commit(s) | Migration status |
|---|---|---|
| FSAPI detection, actual on/standby state, no writes during discovery, verify SET response, BLOCKC and unbranded firmware detection | DLNA frontier_power.py; 0b80e7c, bc3f616 | Native wrapper established; existing FSAPI client reused |
| Native power when DLNA is temporarily unavailable in standby | DLNA/UniversalPlayer | Native wrapper established; check on real devices |
| Combined artist/title, album, artist, artwork, metadata snapshot | helpers/playback_metadata.py, helpers/upnp.py, DLNA player; c0b47db | Central combine option wired; existing metadata pipeline retained |
| Unicode in initial and next DIDL, no numeric entity displayed as text | 7f335ec to 4d3ef2e | Existing behavior retained |
| True Next URI, distinct musicTrack ID, remaining duration, FLAC tags, no same-URI restart/ICY injection | 89cd72c through 19fa58b | Central source option wired, algorithm unchanged |
| Bounded PCM frame-aligned segmentation and prepared next encoder before GET | af5dc8b, 0a0c4ce, 7ee1e41 | Retained, must be regression-tested |
| HTTP profile, forced Content-Length, proper MIME type and stream EOF | 837f74a, f2f041c | Central profile wired; no new HTTP framing |
| Gapless group member path shares the existing group PCM/session, only initial eligible members, no duplicate provider claims | a7f47d6, 6dbd9ad, 541d2db | Central group option wired; old safety checks retained |
| Queue item identity, ignore erroneous first-group title transitions, low-latency pacing, cumulative elapsed clock across segment URLs | b5f8f84, f2f994d, faa28aa | Retained; regression tests mandatory |
| Pause as Stop stops actual queue and releases streaming slot | 8f6ec68 | Central option wired; generic controller hook retained |
| Dynamic 44.1/48 kHz FLAC 24-bit, source-aware MP3/AAC and radio MP3 | 01dd45e, ed1c47c; output_policy.py, audio.py | Still baseline settings; migrate next. Unknown/lossless music must not silently become MP3 |
| RadioBrowser AAC+, HE-AAC normalization | radiobrowser/__init__.py | Retain generic source metadata correction |

## Queue, playlists, session ownership and groups — mandatory preservation

Do not replace an active playlist or playback queue just to refresh metadata.
The stable diff contains no custom library playlist editor or new
`transfer_queue` implementation. It does contain specific protections that
make queue/session transfers reliable:

- Check the current playback owner, source id, queue item id and session id
  before using any metadata or staging a segmented Next URI. A stale event
  must not change the new track. Retain the renderer URI checks as well.
- Use one underlying PCM/source stream for a UGP session; never claim an
  additional service stream for each member.
- Pin the group's output format and add a unique stream token; reject outdated
  HTTP URLs or mismatched codecs/session identities. Recheck that the stream
  object is still current after the response is prepared.
- Pass the original queue item identity to the members at initial start.
  Preserve current media and session identity on member join. Preserve the
  continuous group clock rather than resetting it at each URI handoff.
- On codec/compatible sample-rate change, end the prior flow and restart on
  the correct boundary; keep membership during that handoff and wait until
  members drain the earlier flow. Never reuse the previous session URL.
- Separate a physical group's actual aggregate power state from group capture/
  session ownership. A transfer, unjoin or player change must stop/release the
  old session, not physically power off the entire group. Only explicit power
  off should switch every device off; every member must be confirmed on for
  group power to report on. Preserve individual control and partial-failure
  reporting.
- Pause-as-stop must release the queue and upstream stream slot, without
  deleting the playlist. Respect the music service's existing concurrency
  limits (e.g. Tidal); no change to service limits is part of this migration.
- Spotify Connect activation: request the actual Soloist playback snapshot;
  active BUFFERING already conveys playback intent. Ignore inactive-device
  buffering, canceled deferred starts and stale releases; an old stream may
  not release or stop the new stream. Retain handoff diagnostic messages.
- Check stored queues, current track/index, playback position, repeat/shuffle
  and source on individual-to-individual, individual-to-group, group-to-
  individual and group-to-group transfers in DEV. Add focused regression tests
  for any confirmed defect instead of indiscriminately clearing a playlist.
  An automatic "clear old queue on player change" switch was discussed, but is
  not a separate feature proved by this Stable diff; decide its exact semantics
  before implementing it.

The controller/queue lifecycle, Spotify backend and shared group streaming
algorithms are general Music Assistant responsibilities. The provider should
request behavior through generic hooks, not duplicate those engines.
Current stable fixes remain in the development baseline until equivalent
upstream capabilities and regression tests demonstrate that they can be
removed.

## Other branches and non-migrated experiments

- `feature/dynamic-group-output` (62d6dee): newer-dev common output quality
  selection; compare its advantages during the audio-policy migration.
- `feature/dynamic-group-output-flac-compat` (560b42e): diagnostic removal of
  fixed 4096-sample FLAC block size from newer DEV; not part of this Stable
  diff. Keep the known stable encoder profile as control; do not globally
  change encoding without new tests.
- Older `frontier-silicon-*` branches: native UNDOK groups, leader/client
  state, non-seekable flow, native playback capability and UNDOK-style
  handoff. These are separate experiments based on older player APIs, not
  automatically verified for the current Block/UGP implementation. Revisit
  after the current Universal Group setup is stable.
- Same-URI metadata refresh is intentionally disabled after interruptions.
  Do not re-enable it; firmware research distinguishes TRACK_INFO_UPDATED
  from METADATA_UPDATED. Do not promise Spotify's native display layout
  merely by changing DIDL fields.

## DEV acceptance checklist

1. Recognize VR-120 and Block C while on and in network standby, no duplicate
   visible device; verify existing identity/group/queue settings migration.
2. All nine shared options (native power, combined title, source / group
   handoff, forced length, pause/stop, automatic codec, 24-bit FLAC and radio MP3) are centrally configurable. Other
   renderers and legacy stored settings must be unaffected.
3. Local FLAC 44.1 and 48 kHz (16- and 24-bit input), Tidal, Spotify Connect
   and radio: confirm negotiated codec, bit depth, metadata, cover and audible
   transitions. Test switching a 44.1 kHz playlist to 48 kHz, and MP3/AAC to
   FLAC and back, without premature flow completion.
4. Repeat on the Universal Group with both Block devices; change track,
   skip, pause/stop, join later, switch source and transfer the queue.
5. Attempt stale session HTTP GET and late source-release callbacks. Confirm
   rejection or no effect, no second stream claim, no stuck Tidal slot.
6. Verify all-on/mixed/all-off group power separately from playback ownership,
   including each member unavailable and explicit off.
7. Do not promote to Stable or remove legacy settings until DEV and hardware
   regression tests pass. Back up DEV before testing the existing core
   Universal Player identity migration.

## Audio-policy migration

Provider overrides are resolved without modifying stored per-player configuration. Only validated Block firmware receives the full profile; other discovered Frontier renderers receive native power only. For homogeneous groups the shared policy is captured at session start; mixed groups retain their previous policy. Existing queue, session and codec-boundary restart protections are preserved. The next development build is a migration candidate, not confirmation of audible gapless behavior or the native Spotify display layout.
