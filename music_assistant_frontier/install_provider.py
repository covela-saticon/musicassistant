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
anchor = '        if output_format_str == "pcm":\n'
addition = """        if (
            player.provider.domain == "frontier_silicon"
            and content_type == ContentType.FLAC
            and 24 in bit_depths_for_rate
        ):
            output_bit_depth = 24
"""
if original.count(anchor) != 1:
    raise RuntimeError("Unexpected upstream audio format selection; stop build")
audio.write_text(original.replace(anchor, addition + anchor, 1))
py_compile.compile(str(audio), doraise=True)
