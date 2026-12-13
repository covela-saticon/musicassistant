# Music Assistant - Covela Stable

This experimental add-on layers the optional Covela Universal Player onto the
official Music Assistant 2.10.16 stable container. It does not reinstall Python
dependencies, FFmpeg, the Music Assistant server or frontend.

## Testing

1. Back up the existing official Music Assistant add-on; leave it installed.
2. Stop the official Stable and DEV add-ons before starting this app: all use
   the same host-network ports.
3. Start Music Assistant - Covela Stable. It has its own data directory.
4. Add your normal music and player providers. In Music Assistant, add
   **Covela Universal Player** as a player provider and create a group with your
   compatible players. Select that group for playback.
5. Test consecutive tracks at 44.1 and 48 kHz in both directions. The shared
   format is always FLAC 24-bit, with the rate determined by the track; sources
   beyond those rates are mapped to a supported rate. A rate change requires
   a new flow session, so transitions across rates are not gapless.

The standard Universal Group Player remains available and unchanged. Both
members must support FLAC at 44.1 and 48 kHz and 24-bit. Stable's existing
per-member DSP/encoding paths and DLNA transport are used. Different ecosystems
are not guaranteed to play in synchronization. Dynamic member changes are
temporary; configure the desired permanent members in the group.

## Return to official Stable

Stop the Covela app and restart your original official Stable app. Its data
directory and configuration are not replaced by installing this app.
