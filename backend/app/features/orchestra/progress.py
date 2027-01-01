"""How far a ticket is, in three honest parts (§14.4): work, verified, reviewed. Pure: no database, no model.

The bar is segmented so the owner sees WHY it is where it is: a half-finished plan (work), checks that actually passed
(verified), and a review that approved it (reviewed). `done` is always 100 and `wont_do` is left out of a mission's total.
"""

POINTS = {"S": 1, "M": 2, "L": 4, "XL": 8}
WORK, VERIFIED, REVIEWED = 50, 35, 15


def points(ticket) -> int:
    return POINTS.get(str(ticket.size), 2)


def criteria(ticket) -> list[dict]:
    return [c for c in ticket.criteria or [] if isinstance(c, dict)]


def criteria_counts(ticket) -> tuple[int, int, int]:
    """(total, passed, failed) from the latest results stored on each criterion."""
    items = criteria(ticket)
    passed = sum(1 for c in items if (c.get("result") or {}).get("passed") is True)
    failed = sum(1 for c in items if (c.get("result") or {}).get("passed") is False)
    return len(items), passed, failed


def all_passed(ticket) -> bool:
    """Every criterion has a passing result. A criterion without a result has not passed (nor failed) yet."""
    total, passed, _ = criteria_counts(ticket)
    return total == passed


def has_failing(ticket) -> bool:
    return criteria_counts(ticket)[2] > 0


def review_required(ticket) -> bool:
    """Small and non-writing tickets need no second pair of eyes; a ticket can also say so itself."""
    if (ticket.review or {}).get("mode") == "none":
        return False
    return not (str(ticket.size) == "S" or str(ticket.kind) in ("chore", "research", "spike"))


def progress(ticket, plan: list | None = None) -> dict:
    """The three segments, the total, and the numbers behind them. `plan` is the latest build/fix attempt's plan."""
    done = sum(1 for item in plan or [] if isinstance(item, dict) and item.get("done"))
    total_plan = len([item for item in plan or [] if isinstance(item, dict)])
    total_c, passed_c, failed_c = criteria_counts(ticket)
    if ticket.state == "wont_do":
        return {
            "work": 0,
            "verified": 0,
            "reviewed": 0,
            "total": 0,
            "plan": {"done": done, "total": total_plan},
            "criteria": {"passed": passed_c, "failed": failed_c, "total": total_c},
        }
    work = round(WORK * done / total_plan) if total_plan else 0
    verified = round(VERIFIED * passed_c / total_c) if total_c else VERIFIED  # nothing to prove: it is verified
    reviewed = REVIEWED if ticket.state == "approved" else 0
    if ticket.state == "done":
        work, verified, reviewed = WORK, VERIFIED, REVIEWED
    return {
        "work": work,
        "verified": verified,
        "reviewed": reviewed,
        "total": max(0, min(100, work + verified + reviewed)),
        "plan": {"done": done, "total": total_plan},
        "criteria": {"passed": passed_c, "failed": failed_c, "total": total_c},
    }


def mission_progress(tickets, plans: dict[int, list] | None = None) -> int:
    """Σ(points × progress) ÷ Σ points over every ticket except wont_do."""
    plans = plans or {}
    live = [t for t in tickets if t.state != "wont_do"]
    total = sum(points(t) for t in live)
    if not total:
        return 0
    return round(sum(points(t) * progress(t, plans.get(t.id))["total"] for t in live) / total)
