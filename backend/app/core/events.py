"""Event types and subscriber verdicts.

Core event types (closed set; extensions may add their own, the core never needs to know them):
  input         {text, ...}                          something asked the agent to work (a person, a loop, a timer)
  turn.start    {}
  step.start    {used, limit}                        ephemeral; before each model call: a safe place to hand the agent new input
  step.end      {calls: [{name,args,ok}]}            ephemeral; a round finished; a subscriber may set free to not charge it
  budget.limit  {used, limit}                        ephemeral; out of steps; Continue with data {extra} grants more, or set handoff to ask for a closing message
  model.request {messages, tools}                    ephemeral; subscribers rewrite it to add context
  model.delta   {text}                               ephemeral; streamed text
  model.reasoning {text}                             ephemeral; the hidden thinking some models stream before their answer
  model.reply   {content, tool_calls: [{id,name,args}], asks?, reasoning?}   reasoning: the hidden thinking, sent back where the provider wants it
  model.<kind>  {...}                                anything else a model adapter reports (route, fallback)
  tool.call     {id, name, args}                     a subscriber may Deny it
  tool.result   {id, name, args, text, summary, ok, status, ms, ...}   status: ok | denied | error
  panel.request {panel, action, by, reason, position?, refused?}   a panel was opened, closed or moved by the person or the agent; refused when the person's choice blocked the agent
  terminal.start, terminal.end   a command the agent ran and how it ended, for the Terminals panel; never read back with the log
  budget.note   {text}                               a warning the model must see, folded onto the latest tool result
  context.checkpoint {summary, upto}                 replaces the events up to id upto in what the model reads
  notice, error {text}
  turn.end      {reason}   answered | waiting | stopped | error | budget; a subscriber may Continue it
"""

import itertools
import time
from dataclasses import dataclass, field
from typing import Any

EPHEMERAL = frozenset(
    {"model.request", "model.delta", "model.reasoning", "step.start", "step.end", "budget.limit"}
)  # delivered to subscribers, never stored

_ids = itertools.count(1)


@dataclass
class Event:
    type: str
    session: int
    data: dict[str, Any] = field(default_factory=dict)
    id: int = 0  # assigned by the Store when it is appended
    ts: float = field(default_factory=time.time)
    seq: int = field(default_factory=lambda: next(_ids))  # process-wide order, for stores that do not number events


@dataclass
class Deny:
    """Subscriber verdict: do not do this. The reason is what the model is told."""

    reason: str
    summary: str = ""  # shown to the person on the step line


@dataclass
class Continue:
    """Subscriber verdict on turn.end: keep going; the message becomes the next input.
    An empty message means the input is already in the log (the person's mid-turn words): just run another round."""

    message: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Stop:
    """Subscriber verdict: end here (turn.end: no further Continue is honoured)."""

    reason: str = ""


@dataclass
class ToolResult:
    text: str  # what the model sees
    summary: str = ""  # what the person sees on the step line
    ok: bool = True
    ends_turn: bool = False
    reply: str = ""  # shown as the agent's message when the turn ends here
    waits: bool = False  # the turn ends waiting on the person
    extra: dict[str, Any] = field(default_factory=dict)  # tab, sources, ... carried onto tool.result untouched

    def extras(self) -> dict[str, Any]:
        """What goes onto the tool.result event beside the core fields. A richer result type adds its own here."""
        return self.extra


class ModelError(Exception):
    """A model adapter raises this when the model cannot be reached or answered. The turn ends with an error."""
