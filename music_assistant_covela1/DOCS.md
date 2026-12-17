# Covela1 development instance

This is an isolated early port, not feature-complete. Keep your working app.
Stop it before starting Covela1: both use host networking. Enable official
DLNA, then Frontier Silicon for recognized receivers, then optionally Covela
Universal Group Player. Identified Frontier/Block receivers automatically receive editable defaults in their existing DLNA output settings. All original choices remain visible and editable; existing explicit user selections are respected. No profile button is needed. Native FSAPI power remains separately configurable. The original Universal Group Player remains present.

See the repository PORTING.md for current missing features and test steps.

For the experimental handoffs use the Stable labels Spotify Connect: Titelwechsel ohne Unterbrechung and Universal-Gruppe: Titelwechsel ohne Unterbrechung; early title preparation remains separate. The normal DLNA path does not change. Mixed groups fall back when a common format is unavailable. Leave the old app available until hardware tests pass.
