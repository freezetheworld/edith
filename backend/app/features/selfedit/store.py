"""In-memory staging store for self-edit proposals.

A proposal is a computed diff that has NOT been written yet. `stage` validates
and renders a diff; `apply` performs the write after owner approval. The store
is keyed by proposal id and carries the session id so the frontend panel can
list, approve and reject proposals for the right session.

This mirrors the code feature's session-scoped state (snapshots, read-tracking)
but is intentionally in-memory: a proposal either lives long enough to be
approved/rejected in the same session or it is discarded. Persistence of the
audit trail can be added later without changing the tool surface.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field

from app.features.code import codekit


class SelfEditError(ValueError):
    """Raised when a proposal cannot be staged or applied."""



@dataclass
class Proposal:
    """A staged, not-yet-written edit."""

    path: str
    old: str
    new: str
    diff: str
    summary: str
    session_id: int
    edits: list = field(default_factory=list)
    diff_input: str | None = None
    allow_broken: bool = False
    status: str = "pending"  # pending | applied | rejected
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])


class ProposalStore:
    """Thread-safe store of proposals. Single global instance per process."""

    def __init__(self) -> None:
        self._proposals: dict[str, Proposal] = {}
        self._lock = threading.Lock()

    def stage(
        self,
        session_id: int,
        path: str,
        edits: list | None = None,
        diff_input: str | None = None,
        allow_broken: bool = False,
    ) -> Proposal:
        with self._lock:
            prop = self._build(session_id, path, edits, diff_input, allow_broken)
            self._proposals[prop.id] = prop
            return prop

    def _build(
        self,
        session_id: int,
        path: str,
        edits: list | None,
        diff_input: str | None,
        allow_broken: bool,
    ) -> Proposal:
        try:
            p = codekit.guard_write(path)  # the protected list lives in codekit and covers every write tool
        except codekit.CodeError as exc:
            raise SelfEditError(str(exc)) from exc
        old = codekit.read_text(p)
        if diff_input and not edits:
            new = codekit.apply_unified(old, diff_input)
        elif isinstance(edits, list):
            new = codekit.apply_edits(p, old, edits)
        else:
            raise SelfEditError("Give edits (anchors) or a unified diff.")
        if new == old:
            raise SelfEditError("The proposed edit changes nothing.")
        if not allow_broken:
            bad = codekit.check_syntax(p, new)
            if bad and not codekit.check_syntax(p, old):
                raise SelfEditError(
                    "Refused: the result would be broken. " + bad + " Fix the edit, or pass allow_broken=true if intended."
                )
        d = codekit.diff(p.name, old, new)
        add, rem = sum(1 for ln in d.splitlines() if ln.startswith("+") and not ln.startswith("+++")), sum(
            1 for ln in d.splitlines() if ln.startswith("-") and not ln.startswith("---")
        )
        return Proposal(
            path=str(p),
            old=old,
            new=new,
            diff=d,
            summary=f"{p.name} (+{add} −{rem})",
            session_id=session_id,
            edits=edits,
            diff_input=diff_input,
            allow_broken=allow_broken,
        )

    def get(self, proposal_id: str) -> Proposal | None:
        with self._lock:
            return self._proposals.get(proposal_id)

    def list_pending(self, session_id: int) -> list[Proposal]:
        with self._lock:
            return [p for p in self._proposals.values() if p.session_id == session_id and p.status == "pending"]

    def apply(self, proposal_id: str) -> Proposal:
        with self._lock:
            prop = self._proposals.get(proposal_id)
            if not prop:
                raise SelfEditError("No such proposal.")
            if prop.status != "pending":
                raise SelfEditError(f"Proposal already {prop.status}.")
            # Re-check the file hasn't changed since staging.
            current = codekit.read_text(codekit.guard(prop.path))
            if current != prop.old:
                raise SelfEditError(
                    "The file changed on disk since this proposal was staged; restage it."
                )
            prop.status = "applied"
            return prop

    def reject(self, proposal_id: str) -> Proposal:
        with self._lock:
            prop = self._proposals.get(proposal_id)
            if not prop:
                raise SelfEditError("No such proposal.")
            if prop.status != "pending":
                raise SelfEditError(f"Proposal already {prop.status}.")
            prop.status = "rejected"
            return prop


# Single process-wide store (matching the code feature's module-level state).
store = ProposalStore()
