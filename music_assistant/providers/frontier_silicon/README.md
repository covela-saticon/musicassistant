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
Devices with different network PINs, independent discovery of devices without a
DLNA endpoint, codec and HTTP profile defaults, metadata and gapless settings
are not migrated in this first development step. Existing playback behavior
and legacy options remain untouched.

Enable only in a DEV installation with a backup: the core native-player
replacement may migrate Universal Player identity, group membership and queue
configuration. Automatic rollback of that data migration is not implemented
by this provider. Do not deploy to Stable until discovery, identity migration,
group behavior and power control have been verified with real devices.
