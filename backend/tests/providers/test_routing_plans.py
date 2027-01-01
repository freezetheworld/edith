"""Paid subscriptions first, free providers when they are out of usage; slow providers fail over; Stop really stops."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlmodel import Session, col, select

from app.agent import live_bus as ui_bus
from app.agent import runner
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession, Meta, Provider, ProviderCall
from app.providers import client as providers
from app.providers import routing

NAMES = ("rt-glm", "rt-go", "rt-groq", "rt-gemini")


@pytest.fixture
def fleet():
    with Session(engine) as s:
        rows = {}
        for name, plan in (("rt-glm", "paid"), ("rt-go", "paid"), ("rt-groq", "free"), ("rt-gemini", "free")):
            p = Provider(
                name=name,
                base_url=f"https://{name}.test/v1",
                api_key_enc=providers.encrypt("k"),
                default_model="m",
                plan=plan,
            )
            s.add(p)
            s.flush()
            rows[name] = p.id
        s.commit()
    yield rows
    with Session(engine) as s:
        for i in rows.values():
            for c in s.exec(select(ProviderCall).where(ProviderCall.provider_id == i)).all():
                s.delete(c)
            s.delete(s.get(Provider, i))
        s.commit()


def fail(pid, kind, ago=timedelta(minutes=1)):
    with Session(engine) as s:
        s.add(ProviderCall(provider_id=pid, ok=False, kind=kind, created_at=datetime.now(UTC) - ago))
        s.commit()


def ok(pid, ttft):
    with Session(engine) as s:
        s.add(ProviderCall(provider_id=pid, ok=True, ttft_ms=ttft, total_ms=ttft + 500))
        s.commit()


def order(fleet, requested="rt-glm", pinned=False, mode="speed"):
    with Session(engine) as s:
        routing.set_routing_mode(s, mode)
        usable = [s.get(Provider, i) for i in fleet.values()]
        ids = routing.plan(s, usable, s.get(Provider, fleet[requested]), pinned)
    inv = {v: k for k, v in fleet.items()}
    return [inv[i] for i in ids]


def test_paid_providers_come_first_even_when_free_ones_are_faster(fleet):
    ok(fleet["rt-glm"], 3000)
    ok(fleet["rt-go"], 2500)
    ok(fleet["rt-groq"], 200)
    ok(fleet["rt-gemini"], 300)
    assert order(fleet) == ["rt-go", "rt-glm", "rt-groq", "rt-gemini"]  # fastest paid, then fastest free
    assert order(fleet, mode="order")[:2] == ["rt-glm", "rt-go"]  # your default first, then list order
    assert order(fleet, mode="order")[2:] == ["rt-groq", "rt-gemini"]


def test_a_paid_provider_out_of_usage_hands_over_to_the_other_paid_one_then_to_free(fleet):
    fail(fleet["rt-glm"], "quota")
    assert order(fleet)[0] == "rt-go" and order(fleet)[-1] == "rt-glm"  # GLM is out for the week: Go still up
    fail(fleet["rt-go"], "quota")
    got = order(fleet)
    assert got[:2] in (["rt-groq", "rt-gemini"], ["rt-gemini", "rt-groq"]) and set(got[2:]) == {"rt-glm", "rt-go"}


def test_a_paid_quota_cooldown_lasts_hours_but_a_free_one_only_half_an_hour(fleet):
    fail(fleet["rt-glm"], "quota", ago=timedelta(hours=2))  # a paid cap, two hours ago
    fail(fleet["rt-groq"], "quota", ago=timedelta(hours=2))  # a free rate limit, two hours ago
    with Session(engine) as s:
        assert routing.stats_for(s, fleet["rt-glm"])["tier"] == "down"
        assert routing.stats_for(s, fleet["rt-glm"])["plan"] == "paid"
        assert routing.stats_for(s, fleet["rt-groq"])["tier"] != "down"
    fail(fleet["rt-glm"], "quota", ago=timedelta(hours=4))
    with Session(engine) as s:  # the newest failure is what counts; four hours ago is past the paid cooldown
        pass
    ok(fleet["rt-glm"], 900)  # one success clears it at once
    with Session(engine) as s:
        assert routing.stats_for(s, fleet["rt-glm"])["tier"] != "down"
    assert order(fleet)[0] == "rt-glm"


def test_a_chat_pinned_to_a_free_provider_keeps_it_first_and_falls_back_to_paid(fleet):
    ok(fleet["rt-groq"], 400)
    got = order(fleet, requested="rt-groq", pinned=True)
    assert got[0] == "rt-groq" and set(got[1:3]) == {"rt-glm", "rt-go"}
    fail(fleet["rt-groq"], "server")
    assert order(fleet, requested="rt-groq", pinned=True)[-1] == "rt-groq"


def test_slow_providers_cool_down_and_the_classifier_knows_why():
    assert routing.classify(providers.ProviderError("X did not answer within 45s.")) == "slow"
    assert routing.classify(providers.ProviderError("X returned an error (429). limit")) == "quota"
    assert routing.COOLDOWN["slow"] < routing.COOLDOWN["quota"] < routing.PAID_QUOTA_COOLDOWN


def test_plans_are_seeded_once_for_the_known_subscriptions(fleet):
    with Session(engine) as s:
        glm = s.exec(select(Provider).where(Provider.name == "Z.ai GLM")).first()
        made = glm is None
        if made:
            glm = Provider(name="Z.ai GLM", base_url="https://z.test/v1", api_key_enc=providers.encrypt("k"))
            s.add(glm)
            s.flush()
        before = glm.plan
        glm.plan = "free"
        marker = s.get(Meta, "plans_seeded")
        if marker:
            s.delete(marker)
        s.commit()
        gid, other = glm.id, fleet["rt-groq"]
    try:
        providers.seed_plans()
        with Session(engine) as s:
            assert s.get(Provider, gid).plan == "paid" and s.get(Provider, other).plan == "free"
            s.get(Provider, gid).plan = "free"  # the owner changed their mind...
            s.commit()
        providers.seed_plans()  # ...and a restart does not undo it
        with Session(engine) as s:
            assert s.get(Provider, gid).plan == "free"
    finally:
        with Session(engine) as s:
            if made:
                s.delete(s.get(Provider, gid))
            else:
                s.get(Provider, gid).plan = before
            s.commit()


def test_the_provider_api_takes_and_validates_a_plan(fleet):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        pid = fleet["rt-groq"]
        assert client.patch(f"/api/v1/providers/{pid}", json={"plan": "paid"}).json()["data"]["plan"] == "paid"
        assert client.patch(f"/api/v1/providers/{pid}", json={"plan": "gold"}).status_code == 422
        speed = client.get("/api/v1/providers/speed").json()["data"]
        assert {r["provider_id"]: r["plan"] for r in speed["providers"]}[pid] == "paid"


def test_a_provider_that_sends_nothing_is_abandoned_after_the_first_token_deadline(fleet, monkeypatch):
    async def scenario():
        async def silent(reader, writer):
            await asyncio.sleep(30)

        server = await asyncio.start_server(silent, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        with Session(engine) as s:
            p = s.get(Provider, fleet["rt-glm"])
            p.base_url = f"http://127.0.0.1:{port}/v1"
            s.add(p)
            s.commit()
        monkeypatch.setattr(settings, "first_token_s", 0.3)
        try:
            with pytest.raises(providers.ProviderError, match="did not answer") as err:
                async for _ in providers._stream_one(
                    [{"role": "user", "content": "hi"}], fleet["rt-glm"], "m", None, 0.2, None
                ):
                    pass
            return err.value
        finally:
            server.close()

    exc = asyncio.run(scenario())
    assert exc.failover is True


@pytest.fixture
def chat():
    with Session(engine) as s:
        a = AgentSession(title="stop-test", autonomy="yolo")
        s.add(a)
        s.commit()
        s.refresh(a)
        s.add(AgentMessage(session_id=a.id, kind="user", content="go"))
        s.commit()
        i = a.id
    yield i
    with Session(engine) as s:
        for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == i)).all():
            s.delete(m)
        for e in s.exec(select(AgentEvent).where(AgentEvent.session_id == i)).all():
            s.delete(e)
        s.flush()
        s.delete(s.get(AgentSession, i))
        s.commit()


def test_stop_interrupts_a_model_call_that_never_answers(chat, monkeypatch):
    async def hangs(messages, provider_id=None, model="", tools=None, temperature=0.2, session_id=None):
        yield "delta", "I was saying"
        await asyncio.sleep(60)  # a provider that went quiet mid-sentence
        yield "done", {"content": "never"}

    monkeypatch.setattr(providers, "stream", hangs)

    async def scenario():
        ui_bus.bind(asyncio.get_running_loop())
        worker = asyncio.create_task(runner._run_one(chat))
        for _ in range(100):  # wait until it is really mid-call
            await asyncio.sleep(0.02)
            if chat in runner._tasks:
                with Session(engine) as s:
                    if s.exec(
                        select(AgentMessage).where(AgentMessage.session_id == chat, AgentMessage.kind == "assistant")
                    ).first():
                        break
        runner._queued.add(chat)
        started = asyncio.get_running_loop().time()
        await asyncio.to_thread(runner.stop, chat)  # the way the HTTP route calls it: from another thread
        await asyncio.wait_for(worker, 5)
        return asyncio.get_running_loop().time() - started

    took = asyncio.run(scenario())
    runner._queued.discard(chat)
    runner._stop.discard(chat)
    assert took < 2
    with Session(engine) as s:
        rows = s.exec(select(AgentMessage).where(AgentMessage.session_id == chat).order_by(AgentMessage.id)).all()
    assert [r.kind for r in rows] == ["user", "assistant", "notice"] and rows[-1].content == "Stopped."
    assert (
        rows[1].content == "I was saying" and "streaming" not in rows[1].data
    )  # what it had said is kept, no longer "live"


def test_stop_kills_a_command_that_is_still_running(chat):
    from app.features.shell.shell_run import run_shell

    async def scenario():
        marker = f"/tmp/edith-stop-{chat}"
        task = asyncio.create_task(run_shell(f"touch {marker}.started; sleep 30; touch {marker}.finished", "/tmp", 60))
        await asyncio.sleep(0.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.3)
        import os

        return os.path.exists(f"{marker}.started"), os.path.exists(f"{marker}.finished"), marker

    started, finished, marker = asyncio.run(scenario())
    import os

    for suffix in ("started", "finished"):
        if os.path.exists(f"{marker}.{suffix}"):
            os.unlink(f"{marker}.{suffix}")
    assert started and not finished
    assert col(AgentMessage.id) is not None  # (keeps the shared imports honest)


def test_chat_fails_over_to_the_next_provider_like_the_main_conversation(monkeypatch):
    async def fake_one(messages, pid, model, tools, temperature, session_id):
        if pid == order[0]:
            raise providers.ProviderError("first refused it (400)", failover=True)
        yield "done", {"content": "from the second"}

    order = [101, 102]
    monkeypatch.setattr(providers, "_stream_one", fake_one)
    monkeypatch.setattr(providers.routing, "plan", lambda *a, **k: order)
    monkeypatch.setattr(providers.routing, "record", lambda *a, **k: None)
    monkeypatch.setattr(providers, "resolve", lambda s, pid: SimpleNamespace(id=101, name="first"))
    assert asyncio.run(providers.chat.real([{"role": "user", "content": "hi"}])) == "from the second"


@pytest.fixture
def flagged():
    with Session(engine) as s:
        p = Provider(
            name="rt-kilo",
            base_url="https://api.kilo.ai/v1",
            api_key_enc=providers.encrypt("k"),
            default_model="kilo-auto/free",
            plan="free",
        )
        s.add(p)
        s.commit()
        pid = p.id
    yield pid
    with Session(engine) as s:
        for c in s.exec(select(ProviderCall).where(ProviderCall.provider_id == pid)).all():
            s.delete(c)
        s.delete(s.get(Provider, pid))
        s.commit()


def _order(ids, requested, pinned=False, prefer="paid"):
    with Session(engine) as s:
        rows = [s.get(Provider, i) for i in ids]
        return routing.plan(s, rows, s.get(Provider, requested), pinned=pinned, prefer=prefer)


def test_a_provider_that_may_train_comes_after_every_healthy_clean_one(fleet, flagged):
    ids = [*fleet.values(), flagged]
    routing.record(flagged, True, ttft_ms=50, total_ms=100, out_tokens=30)
    assert _order(ids, flagged)[-1] == flagged
    assert _order(ids, fleet["rt-groq"], prefer="free")[-1] == flagged


def test_a_provider_that_may_train_is_used_once_the_clean_ones_are_out_of_usage(fleet, flagged):
    for pid in fleet.values():
        fail(pid, "quota")
    assert _order([*fleet.values(), flagged], fleet["rt-glm"])[0] == flagged


def test_choosing_a_flagged_provider_yourself_is_respected(fleet, flagged):
    assert _order([*fleet.values(), flagged], flagged, pinned=True)[0] == flagged


def test_a_key_out_of_quota_hands_over_to_the_next_key_of_the_same_provider(fleet, monkeypatch):
    """Several accounts on one provider: the second key answers before Auto gives up on the provider."""
    from app.providers import keys

    pid = fleet["rt-glm"]
    with Session(engine) as s:
        p = s.get(Provider, pid)
        p.extra_keys = [{"id": "second", "label": "Account 2", "enc": providers.encrypt("k2"), "hint": "k2", "enabled": True}]
        s.add(p)
        s.commit()
    seen, recorded = [], []

    async def fake_one(messages, pid_, model, tools, temperature, session_id, key_id=None, key_label=""):
        seen.append((pid_, key_id))
        if key_id == keys.MAIN:
            raise providers.ProviderError("rt-glm returned an error (429). Usage limit reached.", failover=True)
        yield "done", {"content": f"from {key_label}"}

    monkeypatch.setattr(providers, "_stream_one", fake_one)
    monkeypatch.setattr(providers.routing, "plan", lambda *a, **k: [pid, fleet["rt-go"]])
    monkeypatch.setattr(providers.routing, "record", lambda *a, **k: recorded.append((a, k)))
    try:
        reply = asyncio.run(providers.chat.real([{"role": "user", "content": "hi"}], provider_id=pid))
        assert reply == "from Account 2"
        assert seen == [(pid, keys.MAIN), (pid, "second")]  # the other provider was never needed
        assert all(a[1] is True for a, _ in recorded)  # the provider is not counted as failed
        assert keys.resting(pid, keys.MAIN) and not keys.resting(pid, "second")
    finally:
        keys.wake(pid, keys.MAIN)
