"""The DRSTool version. Release numbers are dates: YYYY.M.D, or YYYY.M.D.N for a second release
on one day.

VERSION is the only place the number is written: pyproject.toml reads it from here, because the
Gentoo and install.sh installs carry the Python modules but no pyproject.toml or wheel metadata."""
import subprocess
from functools import lru_cache
from pathlib import Path

VERSION = "2026.12.24"


@lru_cache(maxsize=1)
def git_commit() -> str:
    """Short commit when running from a git checkout ("+" = with local changes), else ""."""
    root = Path(__file__).resolve().parents[1]
    if not (root / ".git").exists():
        return ""
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=5)
    try:
        head = git("rev-parse", "--short=7", "HEAD")
        if head.returncode:
            return ""
        changed = git("diff", "--quiet", "HEAD").returncode == 1
    except (OSError, subprocess.SubprocessError):
        return ""
    return head.stdout.strip() + ("+" if changed else "")


def version_text() -> str:
    commit = git_commit()
    return f"{VERSION} ({commit})" if commit else VERSION
