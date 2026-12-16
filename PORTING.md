# Porting plan — MA 2.11

Reference: official server tag 2.11.0rc10; previous Covela integration commit
8a661a5637877e517e2ddf3311e4f2acb63ff544. The prior working app is a control
for hardware regression tests, not the base of this independent provider.

| Capability | Finding on official 2.11 | Proposed next step |
|---|---|---|
| Device identity and native power | PlayerProtocol with CONTROL role + UUID matching; Player no longer provider-owned | First independent prototype; test merge, wake, sleep, availability, disabling/reloading, external sources |
| Title/artist/album/artwork | Official DLNA protocol owns SetAVTransportURI and SetNextAVTransportURI | Implement a separate Frontier audio protocol using supported registration/delivery APIs; compare DIDL and metadata with firmware notes |
| Forced length, FLAC 24 bit and radio MP3 | PlayerProtocol supports playback quality, playable formats and delivery capabilities | Test these declarations with complete real streams; verify source-aware codec selection still needs a hook |
| Spotify live metadata | Covela segmented source handoff is not an upstream provider API | Test independent audio protocol and standard audio source events; otherwise propose an explicit public hook upstream |
| Universal Group 24-bit / same stream | Official UGP uses 44.1 kHz/16-bit pivot and per-member codec; not equivalent to Covela dynamic group output | Separate group provider or generic upstream enhancement; do not silently override official UGP |
| Aggregate native group power | Official UGP has session/Fake power semantics; automatic power-on of members exists | Test separate group provider with all-member physical state; preserve explicit group power vs transfer ownership |
| Queue transfer | 2.11 player/queue controllers reorganized | Compare behavior, test transfer between device/group combinations and retain queue state, propose upstream regression tests/fix if needed |
| Tidal pause/release | Official DLNA declares stops_on_pause with Stop capability | Verify upstream releases old upstream stream session on pause/transfer, obey service concurrency limits |
| Spotify Connect session ownership | Cross-cutting backend and source controller behavior | Compare 2.11 and reproduce before proposing generic upstream fix, no monkey patching |

Do not publish to the catalog until import, full device registration and hardware tests pass.
An admitted community provider is installed separately and versioned independently. Generic
changes require upstream support or a genuinely separate provider if APIs permit. A provider
does not gain a supported right to override other providers merely by being externally loaded.
