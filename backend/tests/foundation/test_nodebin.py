"""node is found even when the service PATH has no nvm (the cause of tools that shell out to node failing with ENOENT)."""

import os
import stat

from app.foundation import nodebin
from app.foundation.config import settings


def fake_node(root, version):
    path = root / ".nvm" / "versions" / "node" / version / "bin" / "node"
    path.parent.mkdir(parents=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def test_node_is_found_in_nvm_when_it_is_not_on_path_newest_first(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("NVM_DIR", raising=False)
    monkeypatch.setattr(settings, "node_bin", "")
    fake_node(tmp_path, "v18.20.4")
    new = fake_node(tmp_path, "v26.13.0")
    fake_node(tmp_path, "v9.11.2")  # 9 > 26 as text, but not as a version
    assert nodebin.node_bin() == str(new)
    env = nodebin.node_env()
    assert env["PATH"].startswith(str(new.parent) + os.pathsep)


def test_path_wins_then_the_setting_overrides_everything(tmp_path, monkeypatch):
    onpath = tmp_path / "bin" / "node"
    onpath.parent.mkdir()
    onpath.write_text("#!/bin/sh\n")
    onpath.chmod(onpath.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(onpath.parent))
    monkeypatch.setattr(settings, "node_bin", "")
    assert nodebin.node_bin() == str(onpath)
    pinned = tmp_path / "custom-node"
    pinned.write_text("#!/bin/sh\n")
    monkeypatch.setattr(settings, "node_bin", str(pinned))
    assert nodebin.node_bin() == str(pinned)


def test_no_node_anywhere_gives_none(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("NVM_DIR", raising=False)
    monkeypatch.setattr(settings, "node_bin", "")
    assert nodebin.node_bin() is None
