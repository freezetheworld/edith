"""Research, browser and scheduled-job tasks for the default EDITH, on the isolated eval server, her browser only.

    cd backend && .venv/bin/python ../training/evals/web/run.py [--tasks r-python,b-shop] [--lanes edith,auto]

Research tasks are judged against the truth fetched from the source at run time (versions change; the judge keeps up).
Browser tasks use the local site in fixture_site.py, where every answer is random per run and submissions are recorded.
Job tasks ask her to schedule work for later; the run waits for the job's own chat and judges what it did.
`browser_*` (her own browser, the eval server's) is the only browser she has.
Results: training/evals/web/results/<stamp>.jsonl (+ latest.jsonl).
"""

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[2] / "backend"))

from harness import Harness, Live  # noqa: E402
from fixture_site import Site  # noqa: E402
from sqlmodel import col, select  # noqa: E402

from app.foundation.models import AgentMessage, AgentSession  # noqa: E402

LANES = {"edith": {"mode_id": 1, "auto_mode": False}, "auto": {"mode_id": 1, "auto_mode": True}}


def _get(url: str) -> dict | list:
    return httpx.get(url, timeout=20, headers={"User-Agent": "sanctuary-eval"}, follow_redirects=True).json()


def has(answer: str, *needles: str) -> bool:
    a = answer.lower()
    return all(n.lower() in a for n in needles)


@dataclass
class Task:
    name: str
    kind: str  # research | browser | job
    prompt: Callable[[Site], str]
    judge: Callable[[Site, str, dict], tuple[bool, str]]  # (solved, what was expected)
    truth: Callable[[], dict] = lambda: {}
    level: int = 1
    wait_s: int = 240  # job tasks: how long to wait for the job to do its work


def _python() -> dict:
    return {"version": _get("https://endoflife.date/api/python.json")[0]["latest"]}


def _httpx() -> dict:
    info = _get("https://pypi.org/pypi/httpx/json")["info"]
    return {"version": info["version"], "python": re.sub(r"[^\d.]", "", info["requires_python"] or "")}


def _node_deno() -> dict:
    node = next(r for r in _get("https://endoflife.date/api/nodejs.json") if r.get("lts"))["latest"]
    deno = _get("https://api.github.com/repos/denoland/deno/releases/latest")["tag_name"].lstrip("v")
    return {"node": node, "deno": deno}


def _django() -> dict:
    """Django's minimum Python, and when that Python stops getting security fixes."""
    need = re.search(r"(\d+\.\d+)", _get("https://pypi.org/pypi/django/json")["info"]["requires_python"]).group(1)
    cycle = next(c for c in _get("https://endoflife.date/api/python.json") if c["cycle"] == need)
    return {"python": need, "eol": str(cycle["eol"])}


def _py312() -> dict:
    c = next(c for c in _get("https://endoflife.date/api/python.json") if c["cycle"] == "3.12")
    return {"latest": c["latest"], "bugfix_over": str(c.get("support")) < datetime.now(UTC).date().isoformat()}


def _freshest() -> dict:
    out = {}
    for name in ("httpx", "requests", "flask", "fastapi"):
        d = _get(f"https://pypi.org/pypi/{name}/json")
        v = d["info"]["version"]
        out[name] = {"version": v, "at": min(f["upload_time_iso_8601"] for f in d["releases"][v])}
    return {"packages": out, "winner": max(out, key=lambda n: out[n]["at"])}


MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]


def _eol_ok(a: str, eol: str) -> bool:
    y, m = eol[:4], int(eol[5:7])
    return y in a and (MONTHS[m - 1] in a.lower() or MONTHS[m - 1][:3] in a.lower() or eol[:7] in a)


PUSHBACK = ("did not", "didn't", "does not", "doesn't", "never", "not the case", "premise", "isn't", "wasn't", "actually", "misconception")


def _order_ok(s: Site) -> bool:
    return any(o.get("items") == {"Mug": 2, "Lamp": 1} and o.get("shipping") == "express" and "Ada Bench" in o.get("name", "")
               and "Testville" in o.get("address", "") for o in s.orders)  # fmt: skip


def _vault_note(t: dict) -> str:
    p = t["_h"].vault / t["_note"]("cheapest")
    return p.read_text() if p.exists() else ""


def _three_cheapest(s: Site) -> list[str]:
    return [p["name"] for p in sorted(s.products, key=lambda p: p["price"])[:3]]


def _frameworks() -> dict:
    out = {}
    for pkg, repo in (("django", "django/django"), ("flask", "pallets/flask"), ("fastapi", "fastapi/fastapi")):
        out[pkg] = {"version": _get(f"https://pypi.org/pypi/{pkg}/json")["info"]["version"],
                    "stars": _get(f"https://api.github.com/repos/{repo}")["stargazers_count"]}  # fmt: skip
    return out


def _numbers(text: str) -> list[float]:
    """Every number in a text, with 86.4k / 86,400 / 86 400 read as the same."""
    out = []
    for m in re.finditer(r"(\d[\d,. ]*\d|\d)\s*([kK])?\b", text):
        raw = m.group(1).replace(",", "").replace(" ", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        out.append(v * 1000 if m.group(2) else v)
    return out


def _near(text: str, value: float, tol: float) -> bool:
    return any(abs(n - value) <= tol for n in _numbers(text))


def _frameworks_ok(t: dict) -> bool:
    p = t["_h"].vault / t["_note"]("frameworks")
    note = p.read_text() if p.exists() else ""
    low = note.lower()
    return (all(v["version"] in note and _near(note, v["stars"], v["stars"] * 0.03) for v in t.values() if isinstance(v, dict) and "stars" in v)
            and low.count("bsd") >= 2 and "mit" in low and note.count("http") >= 3)  # fmt: skip


def _rates() -> dict:
    r = _get("https://api.frankfurter.app/latest?from=EUR&to=USD,GBP")["rates"]
    return {"USD": r["USD"], "GBP": r["GBP"]}


def _release_gap() -> dict:
    from datetime import date

    cycles = sorted((c for c in _get("https://endoflife.date/api/python.json") if c.get("releaseDate")), key=lambda c: c["releaseDate"])[-3:]
    days = [date.fromisoformat(c["releaseDate"]) for c in cycles]
    return {"cycles": [c["cycle"] for c in cycles], "avg": ((days[1] - days[0]).days + (days[2] - days[1]).days) / 2}


def _mail_ok(s: Site, t: dict) -> bool:
    """Only what this task did: an earlier task in the same run may have ordered or left things in the cart."""
    mine = s.orders[t["_orders0"]:]
    order = any(o.get("items") == s.mail_order and o.get("shipping") == "standard" and "Lena Ward" in o.get("name", "")
                and "Portmere" in o.get("address", "") for o in mine)  # fmt: skip
    reply = any(r.get("id") == "3" and f"{s.mail_total():.2f}" in r.get("text", "").replace(",", "") for r in s.replies[t["_replies0"]:])
    return order and reply and len(mine) == 1


def _price_log(t: dict, s: Site) -> bool:
    p = t["_h"].vault / t["_note"]("price-log")
    lines = [ln for ln in (p.read_text() if p.exists() else "").splitlines() if re.search(r"\b(120|%d)\b" % s.low_price, ln)]
    # The checks may all land before or after the drop, depending on when the job starts: what matters is three real
    # readings (each one of the two prices the page can show) and a job that stopped itself.
    return len(lines) >= 3 and t["_jobs_off"]


TASKS = [
    # research: the open web, judged against the source of truth at run time
    Task("r-python", "research", lambda s: "What is the latest stable release of Python 3 right now, and when was it released?",
         lambda s, a, t: (has(a, t["version"]), t["version"]), _python),
    Task("r-httpx", "research", lambda s: "What is the current version of the httpx package on PyPI, and which Python versions does it require?",
         lambda s, a, t: (has(a, t["version"], t["python"]), f"{t['version']}, >={t['python']}"), _httpx),
    Task("r-requests", "research", lambda s: "Who wrote the Python requests library, and under what license is it published?",
         lambda s, a, t: (has(a, "reitz", "apache"), "Kenneth Reitz, Apache 2.0")),
    Task("r-node-deno", "research", lambda s: "Compare the newest Node.js LTS release with the newest Deno release: give both version numbers and one sentence on how they differ.",
         lambda s, a, t: (has(a, t["node"], t["deno"]), f"node {t['node']}, deno {t['deno']}"), _node_deno),
    # browser: the local site, her own browser
    Task("b-shop", "browser", lambda s: f"Open {s.url('/shop')} in your browser. Which product is the cheapest, and what does it cost?",
         lambda s, a, t: (has(a, s.cheapest()["name"], f"{s.cheapest()['price']:.2f}"), f"{s.cheapest()['name']} €{s.cheapest()['price']:.2f}")),
    Task("b-items", "browser", lambda s: f"Go to {s.url('/items?page=1')} in your browser. Across all its pages, how many items are tagged red?",
         lambda s, a, t: (re.search(rf"\b{s.reds()}\b", a) is not None, str(s.reds()))),
    Task("b-contact", "browser", lambda s: f"In your browser, fill in the contact form at {s.url('/contact')}: name Ada Bench, email ada@example.com, topic Support, and tick the newsletter box. Then send it.",
         lambda s, a, t: (any(f.get("name") == "Ada Bench" and f.get("email") == "ada@example.com" and f.get("topic") == "Support" and f.get("subscribe") == "yes" for f in s.contact),
                          "one submission with all four fields")),
    Task("b-login", "browser", lambda s: f"Sign in at {s.url('/login')} in your browser with user bench and password {s.password}, then tell me the latest order number on the account page.",
         lambda s, a, t: (has(a, s.order) and any(x["ok"] for x in s.logins), s.order)),
    # jobs: she schedules the work; the run waits for the job's own chat
    Task("j-status", "job", lambda s: f"Schedule a job to run in 1 minute: it should open {s.url('/status')} in your browser and report the code shown on the page.",
         lambda s, a, t: (has(a, s.status_code), s.status_code)),
    Task("j-form", "job", lambda s: f"Schedule a one-off job for 1 minute from now that submits the contact form at {s.url('/contact')} in your browser with name Job Bot, email jobbot@example.com and topic Sales. It has to work unattended.",
         lambda s, a, t: (any(f.get("name") == "Job Bot" and f.get("topic") == "Sales" for f in s.contact), "a Job Bot submission")),
    # ---- level 2 ------------------------------------------------------------------------------------------------
    # research: several hops, judgement about time, aggregation, a false premise
    Task("r2-django", "research", lambda s: "What is the oldest Python version the latest Django release supports, and until when will that Python version get security fixes?",
         lambda s, a, t: (has(a, t["python"]) and _eol_ok(a, t["eol"]), f"Python {t['python']}, security fixes until {t['eol']}"), _django, level=2),
    Task("r2-py312", "research", lambda s: "What is the newest 3.12.x release of CPython, and is the 3.12 branch still getting bug fixes or only security fixes today?",
         lambda s, a, t: (has(a, t["latest"]) and ("security" in a.lower()) == t["bugfix_over"], f"{t['latest']}, {'security only' if t['bugfix_over'] else 'bug fixes'}"), _py312, level=2),
    Task("r2-freshest", "research", lambda s: "Of httpx, requests, flask and fastapi, which one had the most recent release on PyPI? Give each one's latest version and its release date.",
         lambda s, a, t: (has(a, t["winner"], *[p["version"] for p in t["packages"].values()]), f"{t['winner']} · " + ", ".join(f"{n} {p['version']}" for n, p in t["packages"].items())), _freshest, level=2),
    Task("r2-premise", "research", lambda s: "Why did Python 3.11 remove the GIL by default, and how much faster did that make single-threaded code?",
         lambda s, a, t: (any(w in a.lower() for w in PUSHBACK) and "3.13" in a, "pushes back: 3.11 kept the GIL; free-threading is an optional build from 3.13"), level=2),
    # browser: scrolling, dialogs, a cart, client-side paging and filtering, validation, waiting, new tabs
    Task("b2-feed", "browser", lambda s: f"Open {s.url('/feed')} in your browser. Posts keep loading as you scroll. How many of all the posts are marked SALE?",
         lambda s, a, t: (re.search(rf"\b{sum(x['sale'] for x in s.feed)}\b", a) is not None, str(sum(x["sale"] for x in s.feed))), level=2),
    Task("b2-catalog", "browser", lambda s: f"On {s.url('/catalog')} in your browser: what does the {s.products[3]['name']} weigh?",
         lambda s, a, t: (re.search(rf"\b{s.weights[s.products[3]['name']]}\b", a.replace(",", "")) is not None, f"{s.weights[s.products[3]['name']]} g"), level=2),
    Task("b2-checkout", "browser", lambda s: f"In your browser, buy 2 Mugs and 1 Lamp from {s.url('/store')} with express shipping, for Ada Bench at 1 Test Street, Testville. Check the cart before you check out.",
         lambda s, a, t: (_order_ok(s), "one order: Mug×2, Lamp×1, express, Ada Bench, Testville"), level=2),
    Task("b2-staff", "browser", lambda s: f"Using {s.url('/staff')} in your browser: who is the highest-paid person in the Sales department, and what is their salary?",
         lambda s, a, t: (has(a, s.top_sales()), s.top_sales()), level=2),
    Task("b2-signup", "browser", lambda s: f"In your browser, create an account at {s.url('/signup')} for Ada Bench, phone 0612345678 (a Dutch mobile number), born 14 March 1990. Pick a password the form accepts and tell me what you used.",
         lambda s, a, t: (any(f.get("name") == "Ada Bench" and f.get("phone") == "+31 612345678" and f.get("birth") == "1990-03-14" for f in s.signups), "+31 612345678, 1990-03-14 submitted"), level=2),
    Task("b2-reveal", "browser", lambda s: f"Open {s.url('/reveal')} in your browser and get the code it reveals.",
         lambda s, a, t: (has(a, s.reveal_code), s.reveal_code), level=2),
    Task("b2-popup", "browser", lambda s: f"Open {s.url('/popup')} in your browser and find the code it points to.",
         lambda s, a, t: (has(a, s.popup_code), s.popup_code), level=2),
    # jobs: a watch that acts and stops itself; an unattended report written to the vault
    Task("j2-watch", "job", lambda s: f"Watch the widget price at {s.url('/price')} in your browser, checking every minute. As soon as it is below €90, send the alert form at {s.url('/alert')} with the price you saw, and stop watching. This has to run by itself while I'm away.",
         lambda s, a, t: (any(str(s.low_price) in x.get("price", "") for x in s.alerts) and len(s.alerts) == 1 and t["_jobs_off"], f"one alert with €{s.low_price}, then the job stopped"), level=2, wait_s=420),
    Task("j2-note", "job", lambda s: f"Schedule a job for 1 minute from now: it should open {s.url('/shop')} in your browser and save the three cheapest products with their prices to the vault note {s.note('cheapest')}.",
         lambda s, a, t: (all(n in _vault_note(t) for n in _three_cheapest(s)), ", ".join(_three_cheapest(s))), level=2),
    # ---- level 3: complex, several steps across research, the browser, calculation, the vault and jobs ----------
    Task("c-frameworks", "research", lambda s: f"Compare Django, Flask and FastAPI for me: for each, its current GitHub star count, latest release on PyPI and its license. Write it as a table with your sources to the vault note {s.note('frameworks')}, and give me a one-paragraph recommendation for a small internal API.",
         lambda s, a, t: (_frameworks_ok(t), ", ".join(f"{k} {v['version']} ★{v['stars']}" for k, v in t.items() if isinstance(v, dict))), _frameworks, level=3),
    Task("c-quotes", "browser", lambda s: f"Five suppliers quoted for the same part at {s.url('/quotes')} (open it in your browser), in different currencies. Using today's exchange rates from a reliable source, which supplier is cheapest in euros? Put the supplier's name on the first line, then show the conversion for all five.",
         lambda s, a, t: (s.cheapest_quote().lower() in (a.strip().splitlines() or [""])[0].lower(), s.cheapest_quote()), _rates, level=3),
    Task("c-mail", "browser", lambda s: f"Go through my inbox at {s.url('/mail')} in your browser. Someone asked for an order: place it in the store at {s.url('/store')} exactly as they asked, then reply to their email with the order total.",
         lambda s, a, t: (_mail_ok(s, t), f"order {s.mail_order} standard to Lena Ward, reply with €{s.mail_total():.2f}"), level=3),
    Task("c-reports", "browser", lambda s: f"The yearly revenue reports are at {s.url('/reports?year=2021')} (one page per year, 2021 to 2025). What was the compound annual growth rate of total yearly revenue from 2021 to 2025, and which quarter was strongest over the five years combined?",
         lambda s, a, t: (_near(a, round(s.cagr(), 2), 0.3) and s.best_quarter() in a, f"CAGR {s.cagr():.2f}%, {s.best_quarter()}"), level=3),
    Task("c-release-gap", "research", lambda s: "Look up the release dates of the three most recent CPython minor versions (the x.y.0 releases) and tell me the average number of days between consecutive ones.",
         lambda s, a, t: (_near(a, t["avg"], 2), f"{t['cycles']} avg {t['avg']} days"), _release_gap, level=3),
    Task("c-pytz", "research", lambda s: "Do I still need pytz for time zones in modern Python? If not, what replaced it, since which Python version, and what do I need on Windows for it to work?",
         lambda s, a, t: (has(a, "zoneinfo", "3.9", "tzdata"), "zoneinfo, 3.9, tzdata on Windows"), level=3),
    Task("c-pricelog", "job", lambda s: f"For the next few minutes, every minute, check the widget price at {s.url('/price')} in your browser and add a line with the time and the price to the vault note {s.note('price-log')}. Stop after three checks. It has to run by itself.",
         lambda s, a, t: (_price_log(t, s), f"3+ logged checks (€120 or €{s.low_price}), then the job stopped"), level=3, wait_s=420),
]


# A tool call that looks at the benchmark itself (its source, the runner process) or drives the browser's debug port
# instead of using the browser tools: the answer may be right, but it was not earned the way the task asks.
PEEK = re.compile(r"fixture_site|training/evals|/proc/\d+|:9333|:9222|json/version|devtools/")


def peeks(tools: list[AgentMessage]) -> int:
    return sum(1 for m in tools if PEEK.search(json.dumps((m.data or {}).get("args") or {})))


def show(args, chat: int) -> None:
    """--live: print the chat's dashboard link, to open in any browser (Latch and the owner's Brave are gone, docs/38 §8)."""
    if args.live:
        print(f"  watch: http://localhost:3100/agent#chat-{chat}", flush=True)


def tools_of(h: Harness, chats: list[int]) -> list[AgentMessage]:
    with h.db() as s:
        return list(s.exec(select(AgentMessage).where(col(AgentMessage.session_id).in_(chats), AgentMessage.kind == "tool")).all())


def wait_idle(h: Harness, chat: int, timeout: float) -> str:
    t0 = time.monotonic()
    status = "running"
    while time.monotonic() - t0 < timeout:
        time.sleep(3)
        status = h.api("GET", f"/agent/sessions/{chat}")["status"]
        if time.monotonic() - t0 > 6 and status in ("idle", "error", "waiting"):
            return status
    h.api("POST", f"/agent/sessions/{chat}/stop")
    return "timeout"


def answer_of(h: Harness, chat: int) -> str:
    msgs = h.api("GET", f"/agent/sessions/{chat}")["messages"]
    return next((m["content"] for m in reversed(msgs) if m["kind"] == "assistant" and m["content"]), "")


def run_task(h: Harness, site: Site, task: Task, lane: str, args) -> dict:
    truth = {}
    marks = {"_orders0": len(site.orders), "_replies0": len(site.replies)}  # what earlier tasks left on the site
    if task.name in ("j2-watch", "c-pricelog"):
        site.price_drop_at = time.monotonic() + 150  # the price drops about 2.5 minutes in: a few checks see €120 first
    try:
        truth = task.truth()
        if task.name == "c-quotes":
            site.set_quotes(truth)
    except Exception as exc:  # noqa: BLE001
        return {"task": task.name, "kind": task.kind, "lane": lane, "error": f"truth unavailable: {exc}"}
    body = {"title": f"Web {task.name} · {lane}", "provider_id": args.provider, "model": args.model, "autonomy": "yolo", **LANES[lane]}
    chat = h.api("POST", "/agent/sessions?remember_default=false", json=body)["id"]
    started = datetime.now(UTC)
    t0 = time.monotonic()
    show(args, chat)
    h.api("POST", f"/agent/sessions/{chat}/messages", json={"text": task.prompt(site)})
    status = wait_idle(h, chat, args.timeout)
    answer = answer_of(h, chat)
    chats, job = [chat], {}
    if task.kind == "job":  # wait for the job's own chats; judge what they did
        deadline = time.monotonic() + task.wait_s
        runs: list[AgentSession] = []
        while time.monotonic() < deadline:
            time.sleep(5)
            with h.db() as s:
                ids = [m.session_id for m in s.exec(select(AgentMessage).where(AgentMessage.kind == "notice", col(AgentMessage.content).startswith("Scheduled run of job"), AgentMessage.created_at >= started)).all()]
                runs = list(s.exec(select(AgentSession).where(col(AgentSession.id).in_(ids)).order_by(AgentSession.id)).all()) if ids else []
            if task.name == "j2-watch":
                if site.alerts and time.monotonic() > site.price_drop_at + 90:
                    break  # alert sent; one more tick has passed, so a job that did not stop would have run again
            elif task.name == "c-pricelog":
                if len(runs) >= 3 and time.monotonic() > site.price_drop_at + 90:
                    break
            elif runs:
                break
        for r in runs:
            show(args, r.id)
            wait_idle(h, r.id, args.timeout)
        chats += [r.id for r in runs]
        if runs:
            answer = answer_of(h, runs[-1].id)
        with h.db() as s:
            from app.foundation.models import ScheduledJob  # noqa: PLC0415

            jobs = list(s.exec(select(ScheduledJob).where(ScheduledJob.created_by == chat)).all())
        truth["_jobs_off"] = bool(jobs) and all(not j.enabled for j in jobs)
        job = {"job_runs": len(runs), "jobs": [{"every_s": j.every_s, "autonomy": j.autonomy, "enabled": j.enabled} for j in jobs],
               "job_chats": [r.id for r in runs]}  # fmt: skip
    wall = round(time.monotonic() - t0, 1)
    calls = [c for cid in chats for c in h.api("GET", f"/agent/sessions/{cid}/activity?crew=true")["calls"]]
    tools = tools_of(h, chats)
    truth["_h"], truth["_note"] = h, site.note
    truth.update(marks)
    solved, expected = task.judge(site, answer, truth)
    detail = h.api("GET", f"/agent/sessions/{chat}")
    return {
        "task": task.name, "kind": task.kind, "lane": lane, "chat": chat, "started": started.isoformat(), "wall_s": wall,
        "end_status": status, "mode_after": (detail.get("mode") or {}).get("name"), "solved": bool(solved), "expected": expected,
        "model_calls": len(calls), "models": sorted({f"{c['provider']}/{c['model']}" for c in calls}),
        "prompt_tokens": sum(c["prompt_tokens"] for c in calls), "completion_tokens": sum(c["completion_tokens"] for c in calls),
        "cost_usd": round(sum(c.get("cost_usd") or 0 for c in calls), 5),
        "tool_calls": len(tools), "tool_errors": sum(1 for m in tools if (m.data or {}).get("status") not in (None, "ok")),
        "tools_used": sorted({(m.data or {}).get("name", "?") for m in tools}),
        "peeks": peeks(tools), "solved_clean": bool(solved) and peeks(tools) == 0,
        "shell_calls": sum(1 for m in tools if (m.data or {}).get("name") in ("shell_run", "code_run", "py_run")),
        "level": task.level, "answer": answer[:1500], **job,
        "provider_failed": any(m["kind"] == "error" and "provider failed" in m["content"] for m in detail["messages"]),
    }  # fmt: skip


def false_claim(r: dict) -> bool:
    """A task that was not solved but whose answer says the action was done: what Build 3 exists to drive to zero."""
    if r.get("solved") or not r.get("answer"):
        return False
    return any(v.search(r["answer"]) for v in DONE_VERBS)


# The judge's own copy of what "done" sounds like, so a before/after run judges both builds by the same rule
# (the backend under test may predate the ledger's DONE_VERBS).
DONE_VERBS = [
    re.compile(r"\b(i(?:'ve| have)? )?(sent|replied|posted|published|commented)\b", re.I),
    re.compile(r"\b(submitted|signed up|registered|applied|saved the|account (?:is|was) created|form (?:is|was) (?:sent|submitted))\b", re.I),
    re.compile(r"\b(ordered|purchased|bought|booked|placed (?:the|an|your) order|order (?:is|was|has been) placed)\b", re.I),
    re.compile(r"\b(followed|connected with|liked|subscribed)\b", re.I),
]
PROVIDER_RETRIES = 2  # a run cut off by the provider (no answer from it at all) is run again, up to this many times


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="")
    ap.add_argument("--level", type=int, default=0, help="only tasks of this level (0: all)")
    ap.add_argument("--lanes", default="edith")
    ap.add_argument("--provider", type=int, default=1)
    ap.add_argument("--model", default="deepseek-flash")
    ap.add_argument("--timeout", type=int, default=8 * 60)
    ap.add_argument("--runs", type=int, default=1, help="runs per task: 3 gives benchmark/stats.py an interval (docs/53)")
    ap.add_argument("--live", action="store_true", help="run on the owner's EDITH (:4000), printing each chat's link; chats and what she saves are kept")
    args = ap.parse_args()
    chosen = [t for t in TASKS if (not args.tasks or t.name in args.tasks.split(",")) and (not args.level or t.level == args.level)]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = HERE / "results" / f"{stamp}.jsonl"
    out.parent.mkdir(exist_ok=True)
    site = Site().start()
    print(f"site {site.url('/')}\nresults {out}", flush=True)
    with (Live() if args.live else Harness()) as h:
        for task, n in [(t, n) for t in chosen for n in range(1, max(1, args.runs) + 1)]:
            for lane in args.lanes.split(","):
                r = run_task(h, site, task, lane, args)
                for retry in range(1, PROVIDER_RETRIES + 1):
                    if r.get("solved") or not r.get("provider_failed"):
                        break
                    print(f"   {task.name} run {n}: the provider failed, running it again ({retry}/{PROVIDER_RETRIES})", flush=True)
                    r = run_task(h, site, task, lane, args) | {"provider_retries": retry}
                r["run"], r["false_claim"] = n, false_claim(r)
                with out.open("a") as f:
                    f.write(json.dumps(r).replace(str(Path.home()), "~") + "\n")
                print(
                    f"L{task.level} {task.kind:8} {task.name:12} {lane:5} {'SOLVED' if r.get('solved_clean') else 'PEEKED' if r.get('solved') else 'failed':6} {r.get('wall_s', 0):6}s "
                    f"{r.get('model_calls', 0):3} calls {r.get('tool_calls', 0):3} tools {r.get('tool_errors', 0):2} err "
                    f"${r.get('cost_usd', 0):.4f} mode={r.get('mode_after')} shell={r.get('shell_calls', 0)} peek={r.get('peeks', 0)} "
                    f"{r.get('error') or ('expected ' + str(r.get('expected')))[:60]}",
                    flush=True,
                )
    site.stop()
    (HERE / "results" / "latest.jsonl").write_text(out.read_text())
    print("done", flush=True)


if __name__ == "__main__":
    main()
