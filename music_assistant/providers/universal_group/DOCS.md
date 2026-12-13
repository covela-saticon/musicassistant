# Music Assistant - Covela Stable

This experimental app uses the official Music Assistant 2.10.16 stable image.
Only Universal Group Player's optional dynamic FLAC output is changed. The
original Universal Group Player provider, group creation UI, DLNA protocol,
FFmpeg, and all existing fixed formats are retained.

## Testing

1. Back up the existing Music Assistant app. Stop other MA apps before starting
   this app: they use the same host-network ports.
2. Open MA, add the standard **Universal Group Player** provider, and create
   a group using the normal member selection. Existing standard groups work too.
3. Open the group's settings and select **FLAC dynamic (44.1 / 48 kHz, always
   24-bit)** as the output format. Save.
4. Test consecutive tracks at 44.1 and 48 kHz in both directions. Every member
   gets the common format; switching rates requires a new flow and is not gapless.

Both members must support FLAC 24-bit at 44.1 and 48 kHz. Sources of other
rates map to a supported rate using MA's normal family-aware selection. Stable's
per-member DSP and encoding paths remain intact.

The old experimental separate Covela provider is no longer included. Use the
standard Universal Group Player instead. The original official Stable app's
data remains separate. Stop this app and restart the original app to revert.
