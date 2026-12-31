"""Assemble the GitHub Pages site from the files in site/."""

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
DEST = ROOT / "_site"


def main() -> None:
    if DEST.exists():
        shutil.rmtree(DEST)
    shutil.copytree(
        SITE, DEST, ignore=shutil.ignore_patterns("build_site.py", "__pycache__")
    )
    (DEST / ".nojekyll").touch()
    if not (DEST / "index.html").is_file():
        raise SystemExit("site/index.html is missing")
    print("Pages site assembled in _site/")


if __name__ == "__main__":
    main()
