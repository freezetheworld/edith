"""Auto mode routing is rules only: no model call, no tokens, and it must not thrash between modes."""

import pytest

from app.agent import modes
from app.features.modes import automode
from app.foundation.models import AgentMode


@pytest.fixture
def catalog(monkeypatch):
    edith = AgentMode(id=1, slug="edith", name="EDITH", profile_id="assistant", is_builtin=True, is_default=True)
    coding = AgentMode(
        id=2,
        slug="coding-edith",
        name="Coding EDITH",
        description="EDITH focused on code: reads, patches, tests and undoes inside the workspace, with docs lookup.",
        instructions="Explore with code_search and code_read, then change files with code_patch. Run the tests.",
        profile_id="mode-coding-edith",
        packs_start=["code", "web", "selfedit"],
        packs_allowed=["code", "web", "delegate", "shell", "author", "selfedit"],
    )
    research = AgentMode(
        id=3,
        slug="research-edith",
        name="Research EDITH",
        description="EDITH built for research: searches, reads, verifies and compiles sources into notes with citations.",
        instructions="Start with web_search, then web_fetch. Cite every claim as [n].",
        profile_id="mode-research-edith",
        packs_start=["web", "browser", "delegate", "recall"],
    )
    monkeypatch.setattr(modes, "MODES", {1: edith, 2: coding, 3: research})
    return {"coding": coding, "research": research}


def test_a_coding_task_chooses_coding(catalog):
    mode, hits = automode.choose("analyze your code and check how the UI panels are created, then create a skill")
    assert mode is not None and mode.slug == "coding-edith"
    assert "code" in hits and "panel" in hits


def test_a_research_task_chooses_research(catalog):
    mode, _ = automode.choose("research the latest sources and cite them in a note")
    assert mode is not None and mode.slug == "research-edith"


def test_casual_text_stays_on_edith(catalog):
    assert automode.choose("hello, how are you today")[0] is None


def test_naming_a_mode_wins(catalog):
    mode, _ = automode.choose("please use coding edith for this")
    assert mode is not None and mode.slug == "coding-edith"


def test_a_specialised_mode_is_not_thrashed_by_a_task_it_already_fits(catalog):
    assert automode.choose("fix the bug in this code", catalog["coding"])[0] is None


def test_a_research_mode_steps_aside_for_a_clear_coding_task(catalog):
    mode, _ = automode.choose("fix the bug in this code", catalog["research"])
    assert mode is not None and mode.slug == "coding-edith"


def test_no_custom_modes_means_no_switch(monkeypatch):
    monkeypatch.setattr(modes, "MODES", {1: AgentMode(id=1, slug="edith", name="EDITH", is_builtin=True)})
    assert automode.choose("fix the bug in this code")[0] is None


@pytest.mark.parametrize(
    ("text", "want"),
    [
        # 9 Nov live test and review (docs/18 §3, §6.7): real coding asks that stayed on EDITH, and chores that did not
        ("Fix the failing test in ~/Desktop/edith-coding-trial", "coding-edith"),
        ("add a docstring to can_order in orders.py and run the tests.", "coding-edith"),
        ("TypeError: cannot read properties of undefined in page.tsx line 40", "coding-edith"),
        ("the dashboard crashes with a traceback when I open it", "coding-edith"),
        ("Edith, test the microphone", None),
        ("my yoga class is next week, fix the calendar", None),
        ("write a blog post about my python project", None),
    ],
)
def test_routing_table(catalog, text, want):
    mode, _ = automode.choose(text)
    assert (mode.slug if mode else None) == want


def test_a_task_only_edith_can_do_leaves_a_custom_mode(catalog):
    edith = automode.modes.MODES[1]
    edith.packs_allowed = ["brave", "browser", "ssh", "adb", "code"]
    mode, _ = automode.choose("check my gmail inbox for the invoice", catalog["coding"])
    assert mode is not None and mode.slug == "edith"
    assert automode.choose("now run the tests again", catalog["coding"])[0] is None


@pytest.mark.parametrize(
    ("text", "want"),
    [
        # 12 Nov benchmark: a coding mode that only ALLOWED web took "latest news" from Research EDITH
        ("what's the latest news on the EU AI Act? find current sources", "research-edith"),
        # "renames" was folded to "renam" and missed "rename"; "module" and "unit" were not coding words
        ("write a python script that renames my photos by date", "coding-edith"),
        ("refactor the auth module and add unit tests", "coding-edith"),
        # a task about files never goes to a mode that cannot open them
        ("read docs/notes.md and cite the sources for each claim", None),
        # chat 16: a UI change to EDITH's own page, given as a localhost URL, is code work
        ("http://localhost:3100/settings/ai-providers design this page so the cards of the providers are better designed, "
         "better layout, and check what buttons can move inside the modal that opens on details", "coding-edith"),
    ],
)
def test_allowed_packs_do_not_lend_their_words_and_file_tasks_need_file_tools(monkeypatch, text, want):
    edith = AgentMode(id=1, slug="edith", name="EDITH", profile_id="assistant", is_builtin=True, is_default=True)
    coding = AgentMode(
        id=2, slug="coding-edith", name="Coding EDITH", profile_id="mode-coding-edith",
        description="Writes, fixes and refactors code in the agent workspace: find the code, change it, run the tests.",
        packs_start=["code"], packs_allowed=["shell", "exec", "web", "delegate", "recall", "selfedit"],
    )  # fmt: skip
    research = AgentMode(
        id=3, slug="research-edith", name="Research EDITH", profile_id="mode-research-edith",
        description="Researches questions on the web: finds current news, facts and sources, compares them, with citations.",
        packs_start=["web"], packs_allowed=["browser", "brave", "recall", "delegate", "media"],
    )  # fmt: skip
    monkeypatch.setattr(modes, "MODES", {1: edith, 2: coding, 3: research})
    mode, _ = automode.choose(text, edith)
    assert (mode.slug if mode else None) == want
