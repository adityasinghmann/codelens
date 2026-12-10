"""scripts/bump_version.py keeps every version in step."""

import json
import os
import shutil

import pytest

from scripts import bump_version


@pytest.fixture
def fake_root(tmp_path, monkeypatch):
    for rel in ("backend/__init__.py", "package.json", "pyproject.toml", "CHANGELOG.md"):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(os.path.join(bump_version.ROOT, rel), target)
    monkeypatch.setattr(bump_version, "ROOT", str(tmp_path))
    return tmp_path


def test_all_versions_agree_in_the_repository():
    root = bump_version.ROOT
    with open(os.path.join(root, "package.json"), encoding="utf-8") as fh:
        pkg = json.load(fh)["version"]
    with open(os.path.join(root, "pyproject.toml"), encoding="utf-8") as fh:
        py = [l for l in fh if l.startswith("version = ")][0].split('"')[1]
    assert bump_version.current() == pkg == py


def test_bump_updates_everything(fake_root):
    old = bump_version.current()
    major, minor, patch = map(int, old.split("."))
    new = f"{major}.{minor + 1}.0"
    assert bump_version.main([new]) == 0
    assert bump_version.current() == new
    assert json.loads((fake_root / "package.json").read_text())["version"] == new
    assert f'version = "{new}"' in (fake_root / "pyproject.toml").read_text()
    changelog = (fake_root / "CHANGELOG.md").read_text()
    assert f"## [Unreleased]\n\n## [{new}] - " in changelog


@pytest.mark.parametrize("bad", ["1.2", "v1.2.3", "0.0.1", "abc"])
def test_bump_refuses_bad_or_older_versions(fake_root, bad):
    with pytest.raises(SystemExit):
        if bump_version.main([bad]) == 2:
            raise SystemExit(2)
