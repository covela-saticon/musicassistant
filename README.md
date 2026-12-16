# Frontier Modules DEV — MA 2.11 RC10

Independent DEV experiment in the existing Covela repository. It does **not** replace Covela Stable or the previous Frontier DEV. The official MA server is left unmodified; no overlays, monkey patches, Marketplace submission or changes to existing app branches.

Base source: [MA 2.11.0rc10 / a029e617](https://github.com/covela-saticon/musicassistant/commit/a029e617c4970786f01d70e18039436200fb442c).
Provider baseline: [8e00ad61](https://github.com/covela-saticon/musicassistant/commit/8e00ad61d193041d1ee8f18b4ec551678f771468).
Stable references: [98c3bda7](https://github.com/covela-saticon/musicassistant/commit/98c3bda7c1e3d77de5c53c044b9281aa4a5ebf46), [8a661a56](https://github.com/covela-saticon/musicassistant/commit/8a661a5637877e517e2ddf3311e4f2acb63ff544).

## Test on Home Assistant

Wait for the separate **Build Frontier Modules DEV (2.11 RC10)** GitHub Actions run to complete successfully. Its only image tag is `ghcr.io/covela-saticon/music-assistant-covela:2.11.0rc10-frontier.modules.2`. No moving stable/latest tag is published.

1. Back up your existing app. Do not copy its database into this DEV initially.
2. Add the separate HA repository branch `https://github.com/covela-saticon/musicassistant/tree/covela-frontier-modules-dev`, then install **Music Assistant Frontier Modules DEV**. It has a new slug and its own /data.
3. Stop other MA instances using the same networking ports before starting this DEV. Do not run simultaneously. Do not uninstall the existing apps.
4. In DEV, enable the official DLNA provider; find a Block receiver while it is idle, on and reachable. Add the sideloaded **Frontier Silicon** provider under player providers. It is not downloaded from the public catalog.
5. Native power setting defaults on; change the central secure FSAPI PIN if the radios use a different four-digit PIN. All recognized devices currently must share the PIN. Test individual command, physical standby, wake, offline state, restart and provider disable/re-enable.
6. Optionally add **Frontier Block Audio Profile** after Frontier Silicon. In its settings, choose the complete profile or individual FLAC, radio, and pause actions. It saves ordinary MA settings only for verified, powered-on, idle Block renderers (never on group members while grouped). No action runs automatically. Turning off/removing this module does not undo saved settings; change them manually in the affected device's DLNA settings. The actions are equivalent to trying these upstream per-DLNA-protocol settings: playback quality **lossless compressed** (FLAC), radio quality **compressed** (MP3), live source quality **lossless compressed**, sample rates **44.1 kHz/24 bit and 48 kHz/24 bit** only (if available), and **replace pause with stop**. These are upstream functionality, set explicitly through the normal MA config API—not injected playback behavior. Test before assuming exact equivalence with Stable.
7. Test a Tidal queue transfer from a single player to a group and back, Tidal release on stop/pause, Spotify Connect takeover/stop and radio playback. See PORTING.md for known gaps.

## Test without HA

On official MA 2.11 RC10 with Python development mode and a checkout of this branch:

```sh
PYTHONDEVMODE=1 mass --data-dir /path/to/isolated-test-data --dev-providers-dir /path/to/checkout
```

Local test of the protocol-independent FSAPI client (Python + aiohttp):
`python -m unittest discover -s tests -p test_fsapi.py -v`.

The image build checks the official image version/source revision, then runs the FSAPI, portable profile and MA-API protocol/action regression tests and validates the expected provider directory layout. This is not a hardware or full-server integration test. The initial renderer must already be known by DLNA; a device that has never been discovered in network standby cannot yet be adopted. Do not migrate production data until real-device tests pass.
