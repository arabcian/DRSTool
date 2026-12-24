#!/usr/bin/env python3
"""Checks a release tag and prints the release notes. Used by .github/workflows/release.yml.

    python scripts/release_check.py v2026.12.24 > notes.md

Fails if the tag is not a date version, is not the version the package will have, or has no
entry in CHANGELOG.md."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from drstool_core.version import VERSION  # noqa: E402

TAG = re.compile(r"v(\d{4}\.[1-9]\d?\.[1-9]\d?(?:\.[1-9]\d*)?)")


def notes(changelog: str, version: str) -> str:
    """The text below "## <version>" up to the next version heading."""
    m = re.search(rf"^## {re.escape(version)}(?:[ \t][^\n]*)?\n(.*?)(?=^## |\Z)", changelog, re.M | re.S)
    return m.group(1).strip() if m else ""


def check(tag: str, version: str, changelog: str) -> str:
    m = TAG.fullmatch(tag)
    if not m:
        raise ValueError(f'"{tag}" is not a release tag (vYYYY.M.D or vYYYY.M.D.N)')
    if m.group(1) != version:
        raise ValueError(f"tag {tag} does not match the package version {version} (drstool_core/version.py)")
    text = notes(changelog, version)
    if not text:
        raise ValueError(f"CHANGELOG.md has no entry for {version}")
    return text


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        print(check(sys.argv[1], VERSION, (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")))
    except ValueError as ex:
        sys.exit(f"release_check: {ex}")
