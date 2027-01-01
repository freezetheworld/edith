"""The progress formula (§14.4): work + verified + reviewed, done is 100, wont_do is left out of the mission total."""

from app.features.orchestra import progress
from app.features.orchestra.models import Ticket


def ticket(state="in_progress", size="M", criteria=None):
    return Ticket(key="TST-1", title="t", size=size, state=state, criteria=criteria or [])


def result(passed):
    return {"passed": passed, "exit": 0 if passed else 1, "ms": 1, "tail": ""}


def test_the_three_segments_explain_the_number():
    plain = ticket()
    assert progress.progress(plain) == {
        "work": 0,
        "verified": 35,
        "reviewed": 0,
        "total": 35,
        "plan": {"done": 0, "total": 0},
        "criteria": {"passed": 0, "failed": 0, "total": 0},
    }
    half = progress.progress(plain, [{"text": "a", "done": True}, {"text": "b", "done": False}])
    assert (half["work"], half["total"]) == (25, 60)

    two = ticket(criteria=[{"id": "c1", "result": result(True)}, {"id": "c2", "result": result(False)}])
    checked = progress.progress(two, [{"text": "a", "done": True}, {"text": "b", "done": True}])
    assert (checked["work"], checked["verified"], checked["total"]) == (50, 18, 68)

    # a regression is visible: verified drops when a check that passed now fails
    two.criteria[1]["result"] = result(True)
    before = progress.progress(two, [{"text": "a", "done": True}])["total"]
    two.criteria[1]["result"] = result(False)
    after = progress.progress(two, [{"text": "a", "done": True}])["total"]
    assert after < before

    approved = ticket(state="approved", criteria=[{"id": "c1", "result": result(True)}])
    assert progress.progress(approved, [{"text": "a", "done": True}])["total"] == 100
    assert progress.progress(ticket(state="done"))["total"] == 100


def test_wont_do_is_excluded_and_points_weight_the_mission():
    done = ticket(state="done", size="S")
    dropped = ticket(state="wont_do", size="XL")
    assert progress.progress(dropped)["total"] == 0
    assert progress.mission_progress([done, dropped]) == 100  # only the S ticket counts

    half = ticket(
        state="in_progress",
        size="L",
        criteria=[{"id": "c1", "result": result(True)}, {"id": "c2", "result": result(True)}],
    )
    plans = {half.id: [{"text": "a", "done": True}, {"text": "b", "done": True}]}
    # S done = 100, L = 50 + 35 + 0 = 85 -> (1*100 + 4*85) / 5 = 88
    assert progress.mission_progress([done, half], plans) == 88
