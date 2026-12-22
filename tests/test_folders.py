"""Where the server looks for the player's builds: found, never created."""

from __future__ import annotations

import os
import platform
from pathlib import Path

import pytest
from support import write_fake_engine

from pob_mcp import locate
from pob_mcp.locate import locate_builds_dir, locate_pob

GAME = "Path of Building (PoE2)"


@pytest.fixture
def pob(tmp_path, monkeypatch):
    monkeypatch.delenv("POB_MCP_BUILDS_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    source, _ = write_fake_engine(tmp_path)
    return locate_pob(source_dir=str(source))


@pytest.fixture
def wsl(tmp_path, monkeypatch):
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "release", lambda: "6.6.0-MICROSOFT-standard-WSL2")
    monkeypatch.setattr(locate, "WSL_USERS_ROOT", tmp_path / "Users", raising=False)
    return tmp_path / "Users"


def _builds(base: Path, *parts: str, mtime: int = 1_000) -> Path:
    folder = base.joinpath(*parts, GAME, "Builds")
    folder.mkdir(parents=True)
    os.utime(folder, (mtime, mtime))
    return folder


@pytest.mark.parametrize("parts", [("Documents",), ("Documentos",), ("OneDrive", "Documents")])
def test_it_should_find_the_windows_builds_folder_from_wsl(pob, wsl, parts):
    folder = _builds(wsl, "ana", *parts)

    assert locate_builds_dir(pob) == folder


def test_it_should_pick_the_most_recently_modified_windows_builds_folder(pob, wsl):
    _builds(wsl, "ana", "Documents", mtime=1_000)
    newest = _builds(wsl, "bia", "OneDrive", "Documentos", mtime=3_000)
    _builds(wsl, "caio", "Documents", mtime=2_000)

    assert locate_builds_dir(pob) == newest


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores folder permissions")
def test_it_should_skip_windows_users_it_cannot_read(pob, wsl):
    mine = _builds(wsl, "ana", "Documents")
    _builds(wsl, "other", "Documents", mtime=3_000)
    (wsl / "other").chmod(0)

    try:
        assert locate_builds_dir(pob) == mine
    finally:
        (wsl / "other").chmod(0o755)


@pytest.mark.parametrize("documents", ["Documents", "Documentos"])
def test_it_should_find_a_onedrive_builds_folder_on_windows(pob, tmp_path, monkeypatch, documents):
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    folder = _builds(tmp_path / "home", "OneDrive", documents)

    assert locate_builds_dir(pob) == folder
