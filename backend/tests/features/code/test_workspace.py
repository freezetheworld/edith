"""The code workspace is a runtime setting: the owner's Desktop by default, changeable from Settings."""

import pytest

from app.features.code import codekit, workspace
from app.foundation.config import settings


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "code_root", str(tmp_path))
    workspace.reset()
    yield
    workspace.reset()


def test_the_workspace_can_change_at_runtime(tmp_path):
    target = tmp_path / "work"
    target.mkdir()
    assert codekit.root() == tmp_path.resolve()
    workspace.save(str(target))
    assert codekit.root() == target.resolve()
    assert workspace.status()["root"] == str(target.resolve())
    workspace.reset()
    assert codekit.root() == tmp_path.resolve()


def test_a_workspace_must_be_an_existing_absolute_folder(tmp_path):
    with pytest.raises(ValueError):
        workspace.save(str(tmp_path / "nope"))
    with pytest.raises(ValueError):
        workspace.save("relative/path")
