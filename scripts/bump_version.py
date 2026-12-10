"""
Set one version everywhere it lives.

    python -m scripts.bump_version 0.6.0

Updates backend/__init__.py (__version__), package.json, pyproject.toml, and
turns the CHANGELOG's "Unreleased" section into "[0.6.0] - <today>" with a
fresh empty "Unreleased" above it. Refuses a version that is not
MAJOR.MINOR.PATCH or not greater than the current one.
"""

import datetime
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def current() -> str:
    with open(os.path.join(ROOT, "backend", "__init__.py"), encoding="utf-8") as fh:
        return re.search(r'__version__ = "([^"]+)"', fh.read()).group(1)


def sub(path: str, pattern: str, repl: str) -> None:
    full = os.path.join(ROOT, path)
    with open(full, encoding="utf-8") as fh:
        text = fh.read()
    new, n = re.subn(pattern, repl, text, count=1, flags=re.M)
    if n != 1:
        raise SystemExit(f"could not find the version in {path}")
    with open(full, "w", encoding="utf-8") as fh:
        fh.write(new)


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) != 1 or not SEMVER.match(argv[0]):
        print(__doc__)
        return 2
    new, old = argv[0], current()
    if tuple(map(int, new.split("."))) <= tuple(map(int, old.split("."))):
        raise SystemExit(f"{new} is not greater than the current {old}")

    sub("backend/__init__.py", r'^__version__ = "[^"]+"', f'__version__ = "{new}"')
    sub("pyproject.toml", r'^version = "[^"]+"', f'version = "{new}"')
    pkg_path = os.path.join(ROOT, "package.json")
    with open(pkg_path, encoding="utf-8") as fh:
        pkg = json.load(fh)
    pkg["version"] = new
    with open(pkg_path, "w", encoding="utf-8") as fh:
        json.dump(pkg, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    today = datetime.date.today().isoformat()
    sub("CHANGELOG.md", r"^## \[Unreleased\]\n", f"## [Unreleased]\n\n## [{new}] - {today}\n")
    print(f"{old} -> {new}. Now: git commit -am 'Release {new}' && git tag v{new} && git push --tags")
    return 0


if __name__ == "__main__":
    sys.exit(main())
