# Covela1 development instance

This is an isolated early port, not feature-complete. Keep your working app.
Stop it before starting Covela1: both use host networking. Enable official
DLNA, then Frontier Silicon for recognized receivers, then optionally Covela
Universal Group Player. The identified Frontier/Block receivers automatically use the fixed audio profile. No profile button or per-device settings are needed. Native FSAPI power remains separately configurable. The original Universal Group Player remains present.

See the repository PORTING.md for current missing features and test steps.

For the experimental handoffs use the Stable labels Spotify Connect: Titelwechsel ohne Unterbrechung and Universal-Gruppe: Titelwechsel ohne Unterbrechung; early title preparation remains separate. The normal DLNA path does not change. Mixed groups fall back when a common format is unavailable. Leave the old app available until hardware tests pass.
