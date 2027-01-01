"""Files shown in the chat: cards with a title and preview, and the whole file for the viewer."""

import pytest
from fastapi.testclient import TestClient

from app.features.vault import store as vault
from app.foundation.config import settings
from app.main import app

REPORT = """---
title: ignored front matter
---
# Jane Doe

## Summary
Frontend and UX developer and **solo product builder** in Lisbon, Portugal.

- Builds the task planner Tasklet
- Writes on Medium
"""


@pytest.fixture
def places(tmp_path, monkeypatch):
    vault_dir, work = tmp_path / "vault", tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(settings, "vault_dir", str(vault_dir))
    monkeypatch.setattr(settings, "code_root", str(work))
    vault.root()
    (vault_dir / "notes" / "people").mkdir(parents=True)
    (vault_dir / "notes" / "people" / "jane-doe.md").write_text(REPORT)
    (vault_dir / "notes" / "plain.txt").write_text("first line\nsecond line\n")
    (work / "data.json").write_text('{"name": "tasklet", "platforms": ["ios", "watch"], "year": 2026}')
    (work / "list.json").write_text("[1, 2, 3]")
    (work / "tool.py").write_text("print('hi')\n")
    (work / ".env").write_text("SECRET=1")
    (work / "pic.bin").write_bytes(b"\x00\x01")
    (work / "huge.txt").write_text("x" * 1_100_000)
    return work


def test_preview_gives_a_title_and_a_readable_preview_for_each_kind(places):
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/files/preview",
            json={
                "paths": [
                    "notes/people/jane-doe.md",
                    "notes/plain.txt",
                    str(places / "data.json"),
                    "list.json",
                    "tool.py",
                ]
            },
        )
        cards = {c["path"].split("/")[-1]: c for c in r.json()["data"]}
    md = cards["jane-doe.md"]
    assert (md["title"], md["kind"], md["where"], md["name"]) == ("Jane Doe", "markdown", "vault", "jane-doe.md")
    assert md["preview"].startswith(
        "Summary Frontend and UX developer and solo product builder"
    )  # markers stripped, title not repeated
    assert "title: ignored" not in md["preview"] and md["bytes"] == len(REPORT.encode()) and md["lines"] > 5
    assert (
        cards["plain.txt"]["kind"] == "text"
        and cards["plain.txt"]["title"] == "plain.txt"
        and cards["plain.txt"]["preview"] == "first line second line"
    )
    assert cards["data.json"]["kind"] == "json" and cards["data.json"]["where"] == "workspace"
    assert (
        cards["data.json"]["preview"] == "3 keys: name, platforms, year" and cards["list.json"]["preview"] == "3 items"
    )
    assert cards["tool.py"]["kind"] == "code" and cards["tool.py"]["lang"] == "python"


def test_things_that_are_not_showable_files_are_left_out_instead_of_failing(places):
    with TestClient(app) as client:
        paths = [
            "notes/missing.md",
            ".env",
            "../outside.md",
            "/etc/passwd.txt",
            "pic.bin",
            "huge.txt",
            "notes/people/jane-doe.md",
            "notes/people/jane-doe.md",
            "https://x.test/a.md",
            "",
            "dir/",
        ]
        cards = client.post("/api/v1/files/preview", json={"paths": paths}).json()["data"]
        assert [c["path"] for c in cards] == ["notes/people/jane-doe.md"]  # one card, once
        many = client.post("/api/v1/files/preview", json={"paths": [f"n{i}.md" for i in range(40)]})
        assert many.status_code == 200 and many.json()["data"] == []


def test_content_returns_the_whole_file_and_refuses_what_it_should(places):
    with TestClient(app) as client:
        full = client.get("/api/v1/files/content", params={"path": "notes/people/jane-doe.md"}).json()["data"]
        assert full["text"] == REPORT and full["title"] == "Jane Doe" and "_text" not in full
        assert (
            client.get("/api/v1/files/content", params={"path": str(places / "data.json")})
            .json()["data"]["text"]
            .startswith('{"name"')
        )
        for bad in (".env", "../outside.md", "pic.bin", "huge.txt", "nope.md", "/etc/hostname.txt"):
            assert client.get("/api/v1/files/content", params={"path": bad}).status_code == 404, bad
