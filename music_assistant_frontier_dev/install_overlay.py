"""Install the exact tested Covela Python and translation files over Stable 2.10.16."""

from __future__ import annotations

import importlib.metadata
import py_compile
import shutil
import sysconfig
from pathlib import Path


def main() -> None:
    version = importlib.metadata.version("music-assistant")
    if version != "2.10.16":
        raise RuntimeError(f"Expected Music Assistant 2.10.16, found {version}")
    root = Path(sysconfig.get_path("purelib")) / "music_assistant"
    if not (root / "controllers/streams/controller.py").is_file():
        raise RuntimeError("The stable Music Assistant package is missing")
    source = Path("/tmp/covela-overlay")
    files = sorted(path for path in source.rglob("*") if path.is_file())
    if len(files) != 32:
        raise RuntimeError(f"Expected 32 pinned overlay files, got {len(files)}")
    for path in files:
        dest = root / path.relative_to(source)
        if not dest.parent.is_dir():
            if path.relative_to(source).parts[:2] != ("providers", "frontier_silicon"):
                raise RuntimeError(f"Missing package directory {dest.parent}")
            dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        if dest.suffix == ".py":
            py_compile.compile(str(dest), doraise=True)


if __name__ == "__main__":
    main()
