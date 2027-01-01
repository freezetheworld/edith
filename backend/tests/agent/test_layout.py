"""The folders stay easy to read: old locations stay gone, and no folder grows past a size you can scan."""

from pathlib import Path

import pytest

BACKEND = Path(__file__).parents[2]
APP = BACKEND / "app"
MAX_FILES = 12


def folders(root: Path) -> list[Path]:
    return [p for p in [root, *root.rglob("*")] if p.is_dir() and p.name != "__pycache__"]


@pytest.mark.parametrize("root", [APP, BACKEND / "tests"], ids=["app", "tests"])
def test_no_folder_is_too_big_to_scan(root):
    sizes = {p: sum(f.is_file() and f.name != "__init__.py" for f in p.iterdir()) for p in folders(root)}
    assert {str(p.relative_to(BACKEND)): n for p, n in sizes.items() if n > MAX_FILES} == {}


def test_old_locations_are_gone():
    python_files = [f.name for d in ("harness", "ext", "adapters", "routers", "web") for f in (APP / d).rglob("*.py")]
    assert python_files == []


def test_nothing_imports_an_old_location():
    old = ("app.harness", "app.ext", "app.adapters", "app.routers", "app.web", "from app import config", "from app import db")
    found = [
        str(path.relative_to(BACKEND))
        for base in (APP, BACKEND / "tests")
        for path in base.rglob("*.py")
        if path.name != "test_layout.py" and any(o in path.read_text() for o in old)
    ]
    assert found == []


CORE_BUDGET = 1200  # docs/53 Phase 3: the loop, bus, kernel and ports stay small enough to hold in your head


def test_the_core_stays_inside_its_line_budget():
    lines = sum(len(p.read_text().splitlines()) for p in (APP / "core").glob("*.py"))
    assert lines <= CORE_BUDGET, f"app/core is {lines} lines; move what grew into a feature, or raise the budget in docs/53"


def test_extensions_start_off_until_the_owner_switches_them_on(monkeypatch):
    from sqlmodel import Session

    from app.agent import plugin_catalog
    from app.foundation.db import engine
    from app.foundation.models import Meta

    monkeypatch.delenv("SANCTUARY_EXTENSIONS", raising=False)
    with Session(engine) as s:
        for key in (plugin_catalog.OFF_KEY, plugin_catalog.ON_KEY):
            if row := s.get(Meta, key):
                s.delete(row)
        s.commit()
    monkeypatch.setattr(plugin_catalog, "_used_before", lambda: False)  # a fresh install
    assert "tools.orchestra" in plugin_catalog.switched_off()
    assert not plugin_catalog.switched_off() & {"policy", "context", "projector"}  # the core is never off by default
    plugin_catalog.remember("tools.orchestra", off=False)
    assert "tools.orchestra" not in plugin_catalog.switched_off()
    plugin_catalog.remember("tools.orchestra", off=True)
    assert "tools.orchestra" in plugin_catalog.switched_off()
    for key in (plugin_catalog.OFF_KEY, plugin_catalog.ON_KEY):
        plugin_catalog._store(key, set())


def test_an_install_from_before_tiers_keeps_its_extensions_on(monkeypatch):
    """docs/55: upgrading a database that has chats but no plugins_on must not switch off what it was using."""
    from sqlmodel import Session

    from app.agent import plugin_catalog
    from app.foundation.db import engine
    from app.foundation.models import AgentSession, Meta

    monkeypatch.delenv("SANCTUARY_EXTENSIONS", raising=False)
    with Session(engine) as s:
        for key in (plugin_catalog.OFF_KEY, plugin_catalog.ON_KEY):
            if row := s.get(Meta, key):
                s.delete(row)
        s.add(Meta(key=plugin_catalog.OFF_KEY, value='["tools.youtube"]'))
        s.add(AgentSession(title="from before tiers"))
        s.commit()
    off = plugin_catalog.switched_off()
    assert "tools.orchestra" not in off and "tools.youtube" in off  # what it used stays on, what it had off stays off
    assert plugin_catalog._names(plugin_catalog.ON_KEY)  # written once, so later switches behave as usual
    for key in (plugin_catalog.OFF_KEY, plugin_catalog.ON_KEY):
        plugin_catalog._store(key, set())
