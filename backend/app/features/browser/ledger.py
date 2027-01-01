"""The ledger: when EDITH deletes, sends, submits, buys or follows something, the harness checks the page itself and writes down what it found.

Why: she once reported items as deleted when they were not. One deletion
is a menu, an item and a confirm, each a model round trip; after a few dozen of them the older page reads are folded to a
line, the steps all look alike, and she filled the gap from expectation. Her own account of her work is not evidence. So
the click itself measures the page before and after, and the result goes outside the untrusted fence (it is the
harness's, not the site's), survives receipt folding, and is counted at the end of the turn.

A click counts as a removal when its label says so (Delete, Remove, Unlike, Undo repost...). If a confirm dialog is still
open afterwards it was only a step on the way; the click that closes it is the one that is checked. Evidence, any of:
  * a confirmation that was not on the page before ("Post removed.", "Comment deleted"),
  * the scrolling height shrank (a card left the feed),
  * the item's subject (the author named in the menu that was opened, "...post by Alex Moreau") shows fewer times.
None of them -> "unconfirmed": she must look again before saying it happened.
"""

import random
import re
import time
from dataclasses import asdict, dataclass

REMOVAL = re.compile(
    r"\b(delete|remove|unlike|unrepost|undo repost|unfollow|unsave|withdraw|discard|trash|unsend|unpin|hide)\b", re.I
)
DONE_TEXT = re.compile(
    r"\b(post|comment|repost|reaction|message|photo|item|activity|reply|tweet|story)?\s*(was |has been |got )?"
    r"(removed|deleted|unliked|undone|hidden|withdrawn)\b",
    re.I,
)
# "...post by Alex Moreau", "Open control menu for Rui Costa's comment", "More actions for Ana PEREIRA"
_BY = re.compile(r"\bby\s+(.+?)\s*$", re.I)
_OF = re.compile(r"\bfor\s+(.+?)['’]s\b", re.I)
_FOR = re.compile(r"\b(?:for|on)\s+(?:post\s+by\s+)?(.+?)\s*$", re.I)
SHRINK_PX = 120  # a card is taller than this; the page height wobbling by a few px while images load is not a removal


# LinkedIn's reaction button names its state: "Reaction button state: Love" while reacted, "...: no reaction" after.
# Clicking an active one takes the reaction back, so it is a removal too (unlikes).
REACTED = re.compile(r"reaction button state:\s*(?!no reaction)\w", re.I)


def is_removal(label: str) -> bool:
    return bool(REMOVAL.search(label or "") or REACTED.search(label or ""))


# Build 3, G1 (docs/51, docs/53): every click that changes something is checked, not only removals. The kind comes from the
# label; the order matters ("Remove from cart" is a removal, "Place order" a purchase, "Send" a send).
KINDS = (
    (
        "buy",
        re.compile(
            r"\b(buy|pay|purchase|place (?:your |the )?order|order now|checkout|check out|book now|book|confirm (?:booking|order|purchase|payment))\b",
            re.I,
        ),
    ),
    ("follow", re.compile(r"\b(follow|connect|like|subscribe|join)\b", re.I)),
    ("send", re.compile(r"\b(send|reply|comment|post|publish|tweet|share|message)\b", re.I)),
    (
        "submit",
        re.compile(
            r"\b(submit|apply|sign ?up|register|create (?:my |an |your )?account|save|confirm|continue to payment|update|request)\b",
            re.I,
        ),
    ),
)
NOUNS = {"remove": "removal", "send": "sent", "submit": "submitted", "buy": "purchase", "follow": "follow"}


def kind_of(label: str) -> str:
    """The action a click on this label is, or "" for a click that changes nothing (a menu, a tab, a link)."""
    if is_removal(label):
        return "remove"
    for kind, pattern in KINDS:
        if pattern.search(label or ""):
            return kind
    return ""


SENT_TEXT = re.compile(
    r"\b(message |comment |reply |post )?(was |has been )?(sent|posted|published|delivered|shared)\b", re.I
)
CONFIRM_TEXT = re.compile(
    r"\b(thank you|thanks for|saved|submitted|received|success(?:fully)?|confirmed|we(?:'|’)ll be in touch|account (?:was |has been )?created|welcome)\b",
    re.I,
)
ERROR_TEXT = re.compile(
    r"\b(is required|required field|invalid|not valid|failed|try again|went wrong|error|declined|must be|too short|already (?:taken|exists|in use))\b",
    re.I,
)
ORDER_TEXT = re.compile(
    r"\b(order|booking|confirmation|reference|receipt)\s*(?:number|no\.?|#|id|code)?\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{3,})\b",
    re.I,
)
PLACED_TEXT = re.compile(
    r"\b(?:your )?(order|booking|purchase|payment)\s+(?:is|was|has been)\s+(placed|confirmed|received|complete(?:d)?|successful)\b",
    re.I,
)
FLIPPED = re.compile(
    r"\b(following|pending|unfollow|unlike|liked|subscribed|joined|requested|connected|message sent)\b", re.I
)


def _new(pattern: re.Pattern, before: str, after: str) -> str:
    """The first match on the page after that was not on it before ("" when nothing new)."""
    seen = {m.group(0).strip().lower() for m in pattern.finditer(before)}
    return next((m.group(0).strip() for m in pattern.finditer(after) if m.group(0).strip().lower() not in seen), "")


def _fields(snap: dict) -> int:
    return sum(1 for e in snap.get("elements") or [] if e.get("tag") in ("input", "textarea", "select"))


def _flipped(snap: dict) -> int:
    return sum(
        1
        for e in snap.get("elements") or []
        if FLIPPED.search(e.get("label") or "") or "pressed" in (e.get("state") or "")
    )


def _reacted(snap: dict) -> int:
    return sum(1 for e in snap.get("elements") or [] if REACTED.search(e.get("label") or ""))


def subject_of(label: str) -> str:
    """The person or thing a menu was opened for, from its label; "" when the label names nobody."""
    label = " ".join((label or "").split())
    for pattern in (_BY, _OF, _FOR):
        m = pattern.search(label)
        if m and 2 <= len(m.group(1)) <= 60:
            return m.group(1).strip(" .\"'")
    return ""


def _dialog_text(snap: dict) -> str:
    return " ".join(layer.get("text") or "" for layer in snap.get("layers") or [] if layer.get("kind") == "dialog")


def still_asking(snap: dict) -> bool:
    """A confirm dialog about removing is open: the click was a step towards it, not the removal."""
    return is_removal(_dialog_text(snap))


@dataclass
class Entry:
    action: str  # the label clicked
    subject: str  # whose item, when the menu said
    url: str
    status: str  # verified | failed | unconfirmed
    evidence: str
    kind: str = "remove"  # remove | send | submit | buy | follow

    def line(self) -> str:
        what = f"“{self.action[:50]}”" + (f" on {self.subject}'s item" if self.subject else "")
        if self.status == "verified":
            return f"[Checked by the browser: {what} took effect: {self.evidence}.]"
        if self.status == "failed":
            return (
                f"[Checked by the browser: {what} FAILED: {self.evidence}. It did not happen: fix what the page says and "
                "try again, or report it as not done.]"
            )
        if self.kind != "remove":
            return (
                f"[Checked by the browser: {what} is NOT confirmed: {self.evidence}. Read the page again before you say it "
                "was done, and count it as not done until the page shows it.]"
            )
        return (
            f"[Checked by the browser: {what} is NOT confirmed: {self.evidence}. Read the page again before you say it "
            "was done, and count it as not done until you see it gone.]"
        )


def check(label: str, subject: str, before: dict, after: dict) -> Entry:
    """Compare the page before and after a removal click."""
    text_before, text_after = before.get("text") or "", after.get("text") or ""
    proofs = []
    gone_before = {m.group(0).strip().lower() for m in DONE_TEXT.finditer(text_before)}
    said = next(
        (m.group(0).strip() for m in DONE_TEXT.finditer(text_after) if m.group(0).strip().lower() not in gone_before),
        "",
    )
    if said:
        proofs.append(f"the page now says “{said}”")
    h0, h1 = int(before.get("height") or 0), int(after.get("height") or 0)
    if h0 and h1 and h0 - h1 >= SHRINK_PX:
        proofs.append(f"the page got shorter ({h0} → {h1} px)")
    if REACTED.search(label):
        r0, r1 = _reacted(before), _reacted(after)
        if r1 < r0:
            proofs.append(f"active reactions on screen {r0} → {r1}")
    if subject:
        n0, n1 = text_before.count(subject), text_after.count(subject)
        if n0 > n1:
            proofs.append(f"“{subject}” shows {n1} time{'s' if n1 != 1 else ''} on screen, was {n0}")
    if proofs:
        return Entry(label, subject, after.get("url") or "", "verified", "; ".join(proofs))
    why = (
        "no confirmation, the page is the same height and the item still shows"
        if subject
        else ("no confirmation on the page and it is the same height")
    )
    return Entry(label, subject, after.get("url") or "", "unconfirmed", why)


def _form_proofs(before: dict, after: dict, t0: str, t1: str) -> list[str]:
    proofs, url = [], after.get("url") or ""
    if (before.get("url") or "") != url and url:
        proofs.append(f"it moved to a new page ({url[:80]})")
    if said := _new(CONFIRM_TEXT, t0, t1):
        proofs.append(f"the page now says “{said}”")
    f0, f1 = _fields(before), _fields(after)
    if f0 >= 2 and f1 == 0:
        proofs.append(f"the form is gone ({f0} fields → none)")
    return proofs


def check_action(kind: str, label: str, before: dict, after: dict, typed: str = "") -> Entry:
    """Compare the page before and after a click (or Enter) that sends, submits, buys or follows (docs/51 G1)."""
    if kind == "remove":
        return check(label, "", before, after)
    t0, t1 = before.get("text") or "", after.get("text") or ""
    url = after.get("url") or ""
    if kind != "follow" and (err := _new(ERROR_TEXT, t0, t1)):
        return Entry(label, "", url, "failed", f"the page now says “{err}”", kind)
    proofs: list[str] = []
    if kind == "send":
        typed = " ".join((typed or "").split())[:60]
        if typed and t1.count(typed) > t0.count(typed):
            proofs.append(f"the text you typed now shows on the page (“{typed[:40]}”)")
        if said := _new(SENT_TEXT, t0, t1):
            proofs.append(f"the page now says “{said}”")
        if not proofs:  # a contact form's Send button submits the form: its proof is a form's (G3, 29 Nov)
            proofs += _form_proofs(before, after, t0, t1)
    elif kind == "submit":
        proofs += _form_proofs(before, after, t0, t1)
    elif kind == "buy":
        if number := _new(ORDER_TEXT, t0, t1):
            proofs.append(f"the page now shows “{number}”")
        elif said := _new(PLACED_TEXT, t0, t1):  # many shops confirm without a number (G3, 29 Nov)
            proofs.append(f"the page now says “{said}”")
    elif kind == "follow":
        n0, n1 = _flipped(before), _flipped(after)
        if n1 > n0:
            proofs.append(f"the control's state changed (active controls {n0} → {n1})")
    if proofs:
        return Entry(label, "", url, "verified", "; ".join(proofs), kind)
    need = {
        "send": "the text does not show on the page and there is no sent notice",
        "submit": "same page, no confirmation, and the form is still there",
        "buy": "no confirmation with an order or booking number",
        "follow": "the control's state did not change",
    }[kind]
    return Entry(label, "", url, "unconfirmed", need, kind)


def dialogs(snap: dict) -> int:
    return sum(1 for layer in snap.get("layers") or [] if layer.get("kind") == "dialog")


def opened_a_step(before: dict, after: dict, kind: str = "") -> bool:
    """The click opened a dialog (Share, Book, Message), or a buy word (Checkout) moved to a form: a step on the way,
    not the action itself (G3, 29 Nov)."""
    if dialogs(after) > dialogs(before):
        return True
    t0, t1 = before.get("text") or "", after.get("text") or ""
    moved = (after.get("url") or "") not in ("", before.get("url") or "")
    return (
        kind == "buy" and moved and _fields(after) >= 2
        and not (_new(ORDER_TEXT, t0, t1) or _new(PLACED_TEXT, t0, t1))
    )  # fmt: skip


_SEND_FIELD = re.compile(r"\b(message|comment|reply|write|chat|post|tweet|say something|what's on your mind)\b", re.I)


def typed_kind(field_label: str) -> str:
    """Enter in a message box sends; Enter anywhere else submits a form."""
    return "send" if _SEND_FIELD.search(field_label or "") else "submit"


def used_typed(session: int | None) -> None:
    _typed.pop(session, None)


# The last thing each chat typed: a later click on Send is checked against it.
_typed: dict[int | None, str] = {}


def saw_type(session: int | None, text: str) -> None:
    if text.strip():
        _typed[session] = text


def typed_for(session: int | None) -> str:
    return _typed.get(session, "")


# The menu each chat opened last: its label names whose item the next removal is about. Cleared when used.
_menu: dict[int | None, str] = {}


def saw_click(session: int | None, label: str) -> None:
    """Remember a non-removal click's label (opening "Open control menu for post by X")."""
    if (s := subject_of(label)) and not is_removal(label):
        _menu[session] = s


def subject_for(session: int | None) -> str:
    return _menu.get(session, "")


def used(session: int | None) -> None:
    _menu.pop(session, None)


# Removals in a row that did not take effect, per chat. Chat 155 clicked stale numbers for minutes; two misses is a stop.
_misses: dict[int | None, int] = {}
STOP_AFTER = 2


def count(session: int | None, entries: list[Entry]) -> str:
    """Track misses in a row; past STOP_AFTER, a line that tells her to look before the next removal."""
    for e in entries:
        _misses[session] = 0 if e.status == "verified" else _misses.get(session, 0) + 1
    n = _misses.get(session, 0)
    if n < STOP_AFTER:
        return ""
    what = "removals" if all(e.kind == "remove" for e in entries) else "actions"
    return (
        f"[Checked by the browser: {n} {what} in a row did not take effect. Stop clicking: browser_read the page, find "
        "the item again by name, and only then try once more.]"
    )


# Pacing (docs/51 §4). Chat 161 took back two reactions 14 s apart although its job said 25-70 s: the model sets the pace by
# accident. On account sites the click itself waits until a varied gap since the chat's last removal has passed.
PACED_HOSTS = ("linkedin.com", "facebook.com", "instagram.com", "x.com", "twitter.com", "threads.net", "tiktok.com")
GAP_S = (25.0, 70.0)
SUBMIT_GAP_S = (5.0, 15.0)  # a form submit on an account site: shorter, but never instant (docs/51 G2)
_last_removal: dict[int | None, tuple[float, float]] = {}  # chat -> (when, the gap drawn for the next one)


def paced_site(url: str) -> bool:
    from urllib.parse import urlsplit

    host = (urlsplit(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in PACED_HOSTS)


def pace_s(session: int | None, url: str, now: float | None = None, kind: str = "remove") -> float:
    """Seconds to wait before this action: what is left of the gap since the last one, on an account site. A submit
    waits a shorter gap, but waits even when it is the first action of the chat there."""
    if not paced_site(url) or not kind:
        return 0.0
    t = time.monotonic() if now is None else now
    if kind == "submit":
        at, _ = _last_removal.get(session, (t, 0.0))
        return (
            max(0.0, at + random.uniform(*SUBMIT_GAP_S) - t)
            if session in _last_removal
            else random.uniform(*SUBMIT_GAP_S)
        )
    if session not in _last_removal:
        return 0.0
    at, gap = _last_removal[session]
    return max(0.0, at + gap - t)


def removed(session: int | None, now: float | None = None) -> None:
    """An account-changing action happened now (any kind): the next one waits a fresh varied gap."""
    _last_removal[session] = (time.monotonic() if now is None else now, random.uniform(*GAP_S))


acted = removed


def as_data(entries: list[Entry]) -> list[dict]:
    return [asdict(e) for e in entries]


# --- the end of a turn: count what the browser checked, tell the owner, and hold the answer to it --------------------

_NUM_DONE = re.compile(
    r"\b(\d{1,3})\s+(?:\w+\s+){0,2}?(?:were\s+|got\s+|have been\s+)?(deleted|removed|unliked|unreposted|undone)\b"
    r"|\b(?:deleted|removed|unliked|unreposted)\s+(\d{1,3})\b"
    r"|\b(\d{1,3})\s+(?:unlikes|unreposts|un-likes)\b",
    re.I,
)


def claimed(answer: str) -> int:
    """The largest count of removals the answer states ("deleted 6 comments", "4 unlikes were removed")."""
    best = 0
    for m in _NUM_DONE.finditer(answer or ""):
        n = int(m.group(1) or m.group(3) or m.group(4) or 0)
        best = max(best, n)
    return best


def entries_since_owner(events) -> list[dict]:
    out: list[dict] = []
    for e in reversed(events):
        if e.type == "input" and not e.data.get("auto"):
            break
        if e.type == "tool.result":
            out[:0] = e.data.get("ledger") or []
    return out


def tally(entries: list[dict]) -> str:
    ok = [e for e in entries if e["status"] == "verified"]
    failed = [e for e in entries if e["status"] == "failed"]
    unsure = [e for e in entries if e["status"] == "unconfirmed"]
    kinds = {e.get("kind", "remove") for e in entries}
    if kinds == {"remove"}:
        line = f"Browser check: {len(ok)} removal{'s' if len(ok) != 1 else ''} verified on the page"
    else:
        per: dict[str, int] = {}
        for e in ok:
            per[e.get("kind", "remove")] = per.get(e.get("kind", "remove"), 0) + 1
        parts = ", ".join(f"{n} {NOUNS.get(k, k)}" for k, n in sorted(per.items())) or "nothing"
        line = f"Browser check: {parts} verified on the page"
    if failed:
        line += f", {len(failed)} failed ({', '.join(sorted({e['action'][:30] for e in failed}))[:200]})"
    if unsure:
        names = ", ".join(sorted({e["subject"] or e["action"][:30] for e in unsure}))[:200]
        line += f", {len(unsure)} not confirmed ({names})"
    return line + "."


# An answer that says an action of this kind happened. Held to the ledger the way file claims are held to tool calls.
DONE_VERBS = {
    "send": re.compile(r"\b(i(?:'ve| have)? )?(sent|replied|posted|published|commented)\b", re.I),
    "submit": re.compile(
        r"\b(submitted|signed up|registered|applied|saved the|account (?:is|was) created|form (?:is|was) (?:sent|submitted))\b",
        re.I,
    ),
    "buy": re.compile(
        r"\b(ordered|purchased|bought|booked|placed (?:the|an|your) order|order (?:is|was|has been) placed)\b", re.I
    ),
    "follow": re.compile(r"\b(followed|connected with|liked|subscribed)\b", re.I),
}
_NEGATED = re.compile(r"\b(not|n't|never|could ?not|couldn't|unable|failed to|did not|didn't)\b[^.\n]{0,40}$", re.I)


def unbacked(answer: str, entries: list[dict]) -> list[str]:
    """Action kinds the answer claims as done that the browser checked but never verified this request."""
    out = []
    for kind, verb in DONE_VERBS.items():
        mine = [e for e in entries if e.get("kind", "remove") == kind]
        if not mine or any(e["status"] == "verified" for e in mine):
            continue
        for m in verb.finditer(answer or ""):
            if not _NEGATED.search((answer or "")[max(0, m.start() - 60) : m.start()]):
                out.append(kind)
                break
    return out


def install(scope, store) -> None:
    from app.agent.adapters import rows
    from app.core import Continue

    pushed_back: set[int] = set()

    def reset(e) -> None:
        if not e.data.get("auto"):
            pushed_back.discard(e.session)

    def end(e):
        if e.data.get("reason") != "answered":
            return None
        events = store.read(e.session)
        entries = entries_since_owner(events)
        if not entries:
            return None
        answer = next(
            (x.data.get("content", "") for x in reversed(events) if x.type == "model.reply" and x.data.get("content")),
            "",
        )
        verified = sum(1 for x in entries if x["status"] == "verified" and x.get("kind", "remove") == "remove")
        removals = sum(1 for x in entries if x.get("kind", "remove") == "remove")
        kinds = unbacked(answer, entries)
        if kinds and e.session not in pushed_back:
            pushed_back.add(e.session)
            names = " and ".join(NOUNS.get(k, k) for k in kinds)
            return Continue(
                f"Your answer says a {names} happened, but the browser did not verify it on the page (it found: "
                f"{tally(entries)[len('Browser check: ') :]}). Look at the page, then say plainly what was done and what was "
                "not, and give the final answer.",
                {"ledger": True, "display": "Checking what was done…"},
            )
        if claimed(answer) > verified and e.session not in pushed_back:
            pushed_back.add(e.session)  # once per request; the owner still gets the tally below
            return Continue(
                f"Your answer counts {claimed(answer)} removals, but the browser verified {verified} "
                f"({removals - verified} not confirmed). Correct the numbers to what was verified, name the ones that "
                "are not confirmed (anything the browser does not check, such as removed reactions, say separately with how you "
                "saw it), and give the final answer.",
                {"ledger": True, "display": "Checking the count…"},
            )
        rows.add(e.session, "notice", tally(entries), {"ledger": entries})
        return None

    scope.on("input", reset)
    scope.on("turn.end", end)


def setup(scope) -> None:
    install(scope, scope.service("store"))
