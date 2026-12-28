"""Build a standalone zipapp with the same dashboard assets as the wheel."""

import shutil
import sys
import tempfile
import tomllib
import zipapp
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def build(dest: Path) -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assets = config["tool"]["setuptools"]["package-data"]["agentop"]
    package = ROOT / "agentop"
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Copy only application files. A checkout can also contain a virtual
    # environment, local pricing files and generated distribution archives.
    with tempfile.TemporaryDirectory() as directory:
        stage = Path(directory)
        sources = sorted(package.glob("*.py")) + [package / name for name in assets]
        for source in sources:
            target = stage / source.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        zipapp.create_archive(stage, target=dest, main="agentop.__main__:_cli",
                              interpreter="/usr/bin/env python3", compressed=True)


if __name__ == "__main__":
    dest = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd() / "agentop.pyz"
    build(dest)
    print(dest)
