# Frontier Silicon – independent Music Assistant community provider

Work-in-progress prototype targeting unmodified Music Assistant **2.11.0rc10** (a029e61).
No changes to MA core, no runtime monkey-patching, no replaced server image.
This branch is a temporary stand-alone project layout; move it to its own public repository
before submitting to the Community Catalog.

## First milestone

- Discover supported Frontier Silicon receivers through the official DLNA provider.
- Attach an independent native control protocol via MA's 2.11 device matching.
- Read/verify FSAPI power state and switch each device individually.
- One provider-wide switch. DLNA remains the audio transport.
- No new global group, streaming, Spotify or queue hooks in this milestone.
- Offline/unconfirmed devices are not reported as physically off. Initial detection requires a
  reachable renderer already known by DLNA; standby-only discovery and changed IPs need testing.

Development only: use a checkout of this branch as the directory passed to the official
MA server's `--dev-providers-dir` option in development mode. Enable DLNA first, then
Frontier Silicon. Do not start a second MA server on the same host ports.
The 2.10.16 stable server does not have this loader. Do not modify the stable HA app.

See [PORTING.md](PORTING.md) for what still needs porting. No Marketplace admission
or successful real-server test is claimed.
