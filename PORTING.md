# MA 2.11 RC10 — porting ledger

Status: first independent module and separate DEV packaging. No claims of feature parity. The old Covela profile requires core extensions from 2.10.16, so replacing or monkey-patching core is expressly excluded.

| Requested capability | Confirmed MA 2.11 code / decision |
| --- | --- |
| Frontier discovery, individual power, standby/wake | Implemented as independent CONTROL PlayerProtocol using controller register, device identity matching and FSAPI; validated device manufacturer/BlockC/firmware, RFC1918 IPv4, central PIN, confirmed GET after SET, unknown on error and address revalidation. Initial idle renderer must be found by DLNA. Real hardware verification pending. |
| Physical group power (all on, any off) | Not ported. Official Universal Group represents session/fake power and has member wake logic. External PlayerControl is selectable but PowerMixin skips an OFF command when reported group power is already false, so it cannot reliably switch remaining members off in a mixed state. A separate complete group protocol or a public aggregate-power contract is needed. Unknown must not be interpreted as physical off. |
| Artist/title, Unicode, artwork (Tidal, Spotify Connect, group) | Official DLNA owns SetAVTransportURI, SetNextAVTransportURI and DIDL creation; 2.11 ignores transient non-UTF-8 SOAP failures. A CONTROL protocol cannot safely change the renderer's outgoing metadata. Independent AUDIO protocol or supported metadata transform interface needed. No firmware experiment. |
| Gapless source/group | Standard DLNA enqueue-next and playback method are present; the legacy per-track live segmented FLAC source/group handoff depends on the old stream controller and private group internals. No safe supported integration point was verified; not ported. |
| Forced length | PlayerProtocol.requires_content_length exists, but is a trait of the actual rendering protocol. The existing official DLNA protocol does not opt in. A control protocol cannot change this safely; not ported. |
| Pause-as-stop | Official DLNA constants/player expose replace_pause_with_stop and stops_on_pause. Use native setting on Block; no patched provider. Hardware release test pending. |
| Radio MP3 | Official PlayerProtocol.output_codec_for and _radio_codec have independent radio quality setting. For DLNA choose compressed (= MP3); Tidal uses separate playback quality. Not a central external override. |
| Dynamic FLAC 24-bit / 44.1 & 48 kHz; source codec selection | Official playback quality / playable formats and sample-rate pair settings can constrain a DLNA renderer. Test lossless compressed with 44.1/24 + 48/24. Final output_codec_for does not expose a source-aware selection for every track; native MP3/AAC/FLAC per source and forced group 24-bit are not equivalent, not ported. |
| Universal Player / UGP | MA 2.11 has unified Player + protocols and official Universal Group. No separate old Universal Player copy. UGP advertises 44.1 kHz/16-bit pivot, member-specific codecs; our dynamic identical stream/group variant is not ported. |
| Safe queue transfers | Official PlayerQueueController.transfer_queue uses playback locks, preserves items/settings/position and prepares target, hands over and stops/clears source. Use it unchanged; single/group and reverse cases need regression on real DEV. |
| Tidal release | Official MusicProvider enforces stream slots; Streams audio releases unneeded sources, takes over slots with a time budget. No weakening of limits. Confirm STOP/pause of Block and reuse in DEV with actual Tidal; not a new patch. |
| Spotify Connect session management | Official provider includes deferred release/claim/session teardown. Use unchanged. Tidal→Connect→Tidal and player/group switch must be tested; no external hook established to replace its ownership logic. |

## Source references in this repository

Official baseline [a029e617](https://github.com/covela-saticon/musicassistant/tree/a029e617c4970786f01d70e18039436200fb442c): `models/player_protocol.py`, `providers/dlna/player.py`, `providers/dlna/constants.py`, `controllers/players/power.py`, `providers/universal_group/player.py`, `controllers/player_queues/controller.py`, `controllers/streams/audio.py`, `models/music_provider.py`, `providers/spotify_connect/provider.py`, `controllers/community_catalog/loader.py` (all paths under music_assistant/).

Legacy feature branch [8a661a56](https://github.com/covela-saticon/musicassistant/tree/8a661a5637877e517e2ddf3311e4f2acb63ff544): Frontier provider applies per-player/group output overrides via old core methods; `controllers/streams/output_policy.py` resolves source formats; `providers/dlna/gapless_source.py` uses stream-session internals. The stable [98c3bda7](https://github.com/covela-saticon/musicassistant/commit/98c3bda7c1e3d77de5c53c044b9281aa4a5ebf46) aggregate group change edits player model/controller and UGP directly.

Neither the official loader nor a community provider is a public contract to modify another provider or runtime core. Future implementation must use independent protocols/providers or actual supported extension points.
