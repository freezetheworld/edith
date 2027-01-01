"""The panels the dashboard can show beside a chat. A plugin that provides one owns its entry here, so unloading the
plugin removes the panel (it leaves the list the agent sees and the one the dashboard draws).

The built-in panels come from the feature manifests (app/features/**/FEATURE.toml), the chat panel is defined here,
and the panels the agent publishes itself (publish.py) are loaded into the same registry at startup.
"""

from dataclasses import dataclass

from app.features import manifest


@dataclass(frozen=True)
class Panel:
    title: str
    summary: str  # one line the model reads: what is in it
    order: int = 90  # left-to-right default; the browser is 100 and always last
    icon: str = ""
    kind: str = ""  # react:<component> | markdown | table | iframe | artifact; "" = the dashboard renders it (chat)
    wide: bool = False
    auto_open_on: tuple[str, ...] = ()  # tools whose use in a chat opens the panel by itself
    source: str = ""  # the plugin that provides it


def _panel(spec: manifest.PanelSpec) -> Panel:
    return Panel(spec.title, spec.summary, spec.order, spec.icon, spec.kind, spec.wide, spec.auto_open_on, spec.source)


PANELS: dict[str, Panel] = {
    # The chat is a panel like the others for ordering and dragging, but it is always shown and cannot be closed.
    "chat": Panel("Chat", "the conversation with the agent", order=30, icon="chat"),
}
PANELS.update({spec.id: _panel(spec) for spec in manifest.panels()})
ORDER = tuple(sorted(PANELS, key=lambda pid: PANELS[pid].order))  # derived from `order`; fold sorts the same way
