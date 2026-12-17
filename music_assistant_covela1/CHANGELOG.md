# 2.11.0.4
Restore all regular DLNA playback options. Recognized Frontier devices receive
editable defaults only: source automatic, FLAC live, MP3 radio, 44.1/48 kHz
24-bit, and pause-as-stop. Manual selections override defaults including in
Covela groups. No metadata or gapless transport changes. Hardware validation pending.

# 2.11.0.3
Packaging-only re-release of Covela2.1. Use a numeric fourth component for
Home Assistant's AwesomeVersion update comparison. Server base, features,
app slug and existing data remain unchanged.

# 2.11.0-covela2.1
Fixed automatic Frontier audio profile, independent of successful FSAPI power
registration: radio MP3, lossless FLAC24 at 44.1/48 kHz, pause as stop.
Remove one-shot profile buttons and fixed format options. Restore the exact
Stable title-update labels and label group options. Existing app slug and
data are retained; sidebar now Music Assistant - Covela.
Hardware validation pending.

# 2.11.0-covela1.2
Port the established segmented FLAC gapless implementation, optional early
Spotify queue metadata, common source-based group format and native group
power. Experimental segment features default off, ordinary DLNA unchanged.
The source-based selection falls back when a common compatible codec/rate
cannot be established. Hardware acceptance remains pending.
# 2.11.0-covela1.1
Initial isolated MA 2.11.0 development milestone. Central Frontier provider,
metadata forwarding, 24-bit Block policy and independent group skeleton.
