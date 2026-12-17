"""Install bundled providers and exact, reviewable hooks into the pinned MA build."""
import argparse
import json
from pathlib import Path
import shutil

parser = argparse.ArgumentParser()
parser.add_argument("root", type=Path, help="directory containing the music_assistant package")
args = parser.parse_args()
here = Path(__file__).resolve().parents[1]
edits = json.loads((here / "patches/edits.json").read_text())
pending = {}
for edit in edits:
    path = args.root / edit["path"]
    source = pending.get(path, path.read_text())
    if source.count(edit["old"]) != 1:
        raise RuntimeError(f"Upstream hook changed: {path}. Review the port before building.")
    pending[path] = source.replace(edit["old"], edit["new"], 1)
for provider in (here / "providers").iterdir():
    target = args.root / "providers" / provider.name
    if target.exists():
        raise RuntimeError(f"Provider domain already exists: {target}")
for path, source in pending.items():
    path.write_text(source)
for provider in (here / "providers").iterdir():
    shutil.copytree(provider, args.root / "providers" / provider.name)
