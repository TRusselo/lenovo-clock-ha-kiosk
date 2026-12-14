"""Write a release tag's version into lck/__init__.py and pyproject.toml.

The release workflow runs this on tag builds only, before PyInstaller: the repository keeps the last
hand-set version, and a tagged build gets the tag's, so `lck --version` and the log always match the release.

    python scripts/set_version.py v0.1.12 [repo-folder]

Exits non-zero, naming the file, if the tag isn't a version or a file has no version line to replace.
"""
import re
import sys
from pathlib import Path

VERSION_RE = re.compile(r"^v?(\d+\.\d+\.\d+)$")
INIT_RE = re.compile(r'^__version__ = "[^"]*"$', re.M)
PYPROJECT_RE = re.compile(r'^version = "[^"]*"$', re.M)


def set_version(tag: str, repo: Path = Path(".")) -> str:
    m = VERSION_RE.match(tag)
    if not m:
        sys.exit(f"set_version: {tag!r} is not a version tag like v1.2.3")
    version = m.group(1)
    for rel, pattern, line in (("lck/__init__.py", INIT_RE, f'__version__ = "{version}"'),
                               ("pyproject.toml", PYPROJECT_RE, f'version = "{version}"')):
        path = Path(repo) / rel
        text = path.read_text(encoding="utf-8")
        new, n = pattern.subn(line, text, count=1)
        if n != 1:
            sys.exit(f"set_version: no version line to replace in {path}")
        path.write_text(new, encoding="utf-8", newline="\n")
        print(f"{rel}: {line}")
    return version


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    set_version(sys.argv[1], Path(sys.argv[2]) if len(sys.argv) == 3 else Path("."))
