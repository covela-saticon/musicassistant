"""Install only the isolated Frontier provider over the exact upstream release."""

from pathlib import Path
import importlib.metadata
import py_compile
import shutil
import sysconfig

root = Path(sysconfig.get_path("purelib")) / "music_assistant"
if importlib.metadata.version("music-assistant") != "2.10.16":
    raise RuntimeError("Unexpected Music Assistant base")
source = Path("/tmp/frontier-overlay/providers/frontier_silicon")
dest = root / "providers/frontier_silicon"
if dest.exists():
    raise RuntimeError("Frontier provider already exists in base image")
shutil.copytree(source, dest)
for path in dest.rglob("*.py"):
    py_compile.compile(str(path), doraise=True)

# MA's standard encoder caps bit depth at the input bit depth, even when a
# Frontier player only supports 24-bit FLAC. Narrow exception for this native
# provider only. This is format conversion, not gain/DSP or fake hi-res audio.
audio = root / "controllers/streams/audio.py"
original = audio.read_text()
fmt_anchor = '        content_type: ContentType = ContentType.try_parse(output_format_str)\n'
fmt_prefix = """        frontier_pcm_rate = None
        frontier_pcm_bits = 24
        if player.provider.domain == "frontier_silicon" and output_format_str in (
            "pcm;frontier_rate=44100", "pcm;frontier_rate=48000",
            "pcm;frontier_rate=44100;frontier_bits=16",
            "pcm;frontier_rate=48000;frontier_bits=16",
        ):
            frontier_pcm_rate = int(output_format_str.split(";")[1].split("=")[1])
            if output_format_str.endswith(";frontier_bits=16"):
                frontier_pcm_bits = 16
            output_format_str = "pcm"
"""
if original.count(fmt_anchor) != 1:
    raise RuntimeError("Unexpected upstream format parser; stop build")
original = original.replace(fmt_anchor, fmt_prefix + fmt_anchor, 1)
anchor = '        if output_format_str == "pcm":\n'
addition = """        if (
            player.provider.domain == "frontier_silicon"
            and content_type == ContentType.FLAC
            and 24 in bit_depths_for_rate
        ):
            output_bit_depth = 24
        if frontier_pcm_rate is not None:
            output_sample_rate = frontier_pcm_rate
            output_bit_depth = frontier_pcm_bits
"""
if original.count(anchor) != 1:
    raise RuntimeError("Unexpected upstream audio format selection; stop build")
original = original.replace(anchor, addition + anchor, 1)
channels_anchor = '            channels=1 if output_channels_str != "stereo" else 2,\n'
if original.count(channels_anchor) != 1:
    raise RuntimeError("Unexpected output channel selection; stop build")
audio.write_text(original.replace(
    channels_anchor,
    '            channels=2 if frontier_pcm_rate is not None else (1 if output_channels_str != "stereo" else 2),\n',
    1,
))
py_compile.compile(str(audio), doraise=True)

# Use MA's existing large startup burst for finite Frontier WAV tracks.
# Do not remove the upstream rate controls or alter provider-side pacing:
# they protect real-time sources and the single-stream lifecycle. In
# particular, live, radio, Flow Mode and non-Frontier codecs are unchanged.
controller = root / "controllers/streams/controller.py"
original = controller.read_text()
pacing_anchor = "                elif not queue_item.streamdetails.is_realtime and player.needs_gapless_burst:\n"
pacing_replacement = """                elif not queue_item.streamdetails.is_realtime and (
                    player.needs_gapless_burst
                    or (
                        player.provider.domain == "frontier_silicon"
                        and queue_item.media_type == MediaType.TRACK
                        and request.match_info["fmt"] in (
                            "pcm;frontier_rate=44100", "pcm;frontier_rate=48000",
                            "pcm;frontier_rate=44100;frontier_bits=16",
                            "pcm;frontier_rate=48000;frontier_bits=16",
                        )
                    )
                ):
"""
if original.count(pacing_anchor) != 1:
    raise RuntimeError("Unexpected upstream playback pacing selection; stop build")
controller.write_text(original.replace(pacing_anchor, pacing_replacement, 1))
py_compile.compile(str(controller), doraise=True)
