# Frontier Silicon (development foundation)

This player provider represents confirmed Frontier Silicon hardware as a native
Music Assistant player. It deliberately reuses the already tested DLNA transport
and FSAPI power endpoint in the Covela development baseline. The DLNA provider
must be enabled. No additional HTTP listener, audio stream or FSAPI session is
created by discovery.

The provider listens for player registration and updates and adopts only idle
DLNA renderers with a successfully read FSAPI power state. Music Assistant's
existing protocol linking handles replacing the Universal Player with a native
player. An active device or member of an active group is not adopted.
A different native provider's player is not taken over. The underlying renderer
retains its UUID and playback configuration.

The provider-wide native power option applies to every Frontier player.
The known Block C and VR-120 profiles additionally inherit the central display,
gapless source/group, forced Content-Length and pause-as-stop settings. Other
Frontier devices retain their existing transport settings until their compatibility
has been verified. A generic linked-protocol configuration override passes these
settings to the original DLNA/HTTP playback code without rewriting any stored player
configuration or changing the tested segment handoff. Old player options remain
stored and may still be visible during development; the central values take
precedence only for the provider's own validated endpoint.

Dynamic FLAC 24-bit / codec selection and radio MP3 policy still use the
Covela baseline settings and are the next migration step. Independent discovery
without DLNA and optional custom network PINs remain planned.

See [MIGRATION.md](MIGRATION.md) for the full stable inventory and regression
checklist, including queue/stream ownership and cross-provider handoff.

Enable only in a DEV installation with a backup: the core native-player
replacement may migrate Universal Player identity, group membership and queue
configuration. Automatic rollback of that data migration is not implemented
by this provider. Do not deploy to Stable until discovery, identity migration,
group behavior and power control have been verified with real devices.

## Shared audio preferences

The provider also supplies automatic output codec, radio MP3 and dynamic 24-bit FLAC settings to the validated DLNA renderers. Homogeneous Universal Groups receive the same provider profile automatically. Mixed groups retain the existing group/global policy. An incompatible device must not join an already running provider-managed session; stop the group first. Existing per-player settings remain stored for rollback; the provider's shared settings take precedence while linked.
