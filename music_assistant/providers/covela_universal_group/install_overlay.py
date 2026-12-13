"""Install just the optional provider into the official Stable container image."""

from __future__ import annotations

import importlib.metadata
import json
import shutil
import sysconfig
from pathlib import Path
from typing import Any


def add_strings(strings: dict[str, Any], target: dict[str, str], prefix: str) -> None:
    """Flatten the provider's own source strings into Stable's translation catalog."""
    for key, value in strings.items():
        full_key = f"{prefix}.{key}"
        if isinstance(value, dict):
            add_strings(value, target, full_key)
        else:
            target[full_key] = value


def main() -> None:
    """Apply the overlay to exactly the stable version for which it was made."""
    version = importlib.metadata.version("music-assistant")
    if version != "2.10.16":
        raise RuntimeError(f"Expected MA 2.10.16, found {version}")
    root = Path(sysconfig.get_path("purelib")) / "music_assistant"
    name = "covela_universal_group"
    destination = root / "providers" / name
    destination.mkdir(exist_ok=False)
    source = Path(__file__).parent
    for filename in ("__init__.py", "player.py", "provider.py", "manifest.json", "strings.json"):
        shutil.copyfile(source / filename, destination / filename)
    english = root / "translations" / "en.json"
    catalog = json.loads(english.read_text(encoding="utf-8"))
    own_strings = json.loads((source / "strings.json").read_text(encoding="utf-8"))
    add_strings(own_strings, catalog, f"provider.{name}")
    english.write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
