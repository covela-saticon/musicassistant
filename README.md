# Music Assistant Frontier DEV

Separate experimental Home Assistant app; does not replace Covela Stable. Add the repository URL `https://github.com/covela-saticon/musicassistant/tree/covela-frontier-dev-ha` (or the branch-specific HA repository URL). Do not run both MA servers on host network at once. Stop Stable, back up DEV data first, then test this separate instance. The DLNA provider must be loaded before adding Frontier Silicon under Player Providers.

Source: [8a661a563787](https://github.com/covela-saticon/musicassistant/commit/8a661a5637877e517e2ddf3311e4f2acb63ff544). Shared Block settings default on. Previously stored legacy preferences remain; existing universal player IDs may need to be reselected in groups and sources. Only eligible idle renderers are adopted. Do not migrate production data until testing is complete.
