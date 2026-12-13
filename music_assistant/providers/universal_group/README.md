# Universal group audio

A universal group decodes the queue once and shares stereo PCM with its members. It is
not a sample-synchronised group. Each speaker fetches this stream over its own connection.

The default **Continuous stream** playback method uses the compatibility pivot (44.1 kHz)
for the entire queue and supports continuous playback and crossfade. Member output format
and DSP behave as before.

**Smart (source quality per track)** uses the existing track-by-track queue playback method.
Before any playback starts, the group chooses a single codec and rate/depth pair supported
by all available audio-rendering members. Lossless streaming is preferred, using FLAC before WAV when both offer the same
quality. MP3 or AAC is used only if no common lossless streaming format exists. The source's sample rate is preferred, otherwise the highest common rate
not above the source (or the lowest common rate if none is lower). The bit depth is chosen
similarly. Radio and unidentified source quality use 44.1 kHz / 16-bit as the target.
The shared PCM pivot and every HTTP member's output use the chosen rate, and all HTTP
member encoders use the exact same codec, sample rate and depth. A member's independent
playback-quality setting does not override this choice. Existing per-member DSP and
connection buffering still apply, so this is not a promise of identical encoded bytes
with different filters or a bit-perfect output. Players with no common HTTP streaming
format must use the continuous mode. A new dynamic member can join the current track
only if it supports the established format. The next track renegotiates for all members.

Separate per-track streams allow the queue to change format between tracks; transitions
may have a gap and do not crossfade. In-flight requests tied to an old track session
cannot attach to the new stream.
