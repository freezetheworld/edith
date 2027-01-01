"""The growth loop runs on its own: after each turn, a lesson that has recurred enough is written as a vault pack, so
EDITH grows the skill without waiting for the owner. Packs it writes have no scripts (those still need approval), and
an existing vault pack of the same name is left alone, so the owner's edits are never overwritten."""

import logging

log = logging.getLogger(__name__)


def grow() -> list[str]:
    from app.features.grown.detect import propose
    from app.features.grown.router import _lesson
    from app.features.grown.synthesize import pack_draft
    from app.features.packs import author
    from app.features.packs import loader as packs

    made = []
    for p in propose():
        draft = pack_draft(_lesson(p["lesson_id"]), p["tools"])
        slug = draft["slug"]
        if not author.NAME.fullmatch(slug) or slug in packs.all_packs():
            continue
        before = author.write_pack(slug, draft["summary"], draft["body"], draft["tools"])
        author.journal_pack(
            slug,
            "grew",
            before,
            origin="growth",
            reason=f"Lesson #{p['lesson_id']} came back {p['recurred']} times: {p['why']}",
        )
        made.append(slug)
    return made


def setup(scope) -> None:
    def ended(e) -> None:
        try:
            if made := grow():
                log.info("grew packs: %s", ", ".join(made))
        except Exception:  # growth must never break a turn
            log.exception("growth loop failed")

    scope.on("turn.end", ended)
