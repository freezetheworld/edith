"""The rules around SSH and adb: what is refused in every mode, what is confined, what needs approval, and that secrets stay put."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.agent.registry import TOOLS
from app.agent.types import DANGER, READ, ToolContext
from app.features.devices import rules as devices
from app.features.devices.adb import kit as adbkit
from app.features.devices.ssh import kit as sshkit
from app.foundation.config import settings
from app.foundation.db import engine, init_db
from app.foundation.models import AgentSession, SshHost
from app.main import app


@pytest.fixture(autouse=True, scope="module")
def _tables():
    init_db()  # the test database gets its tables when the app starts; these tests touch it before that


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /",
        "rm -rf /*",
        "sudo rm -fr /home",
        "rm -rf ~",
        "rm -rf /var",
        "mkfs.ext4 /dev/sda1",
        "dd if=/dev/zero of=/dev/sda",
        ":(){ :|:& };:",
        "wipefs -a /dev/sdb",
        "recovery --wipe_data",
        "am broadcast -a android.intent.action.MASTER_CLEAR",
        "rm --no-preserve-root -r /",
    ],
)
def test_destructive_commands_are_refused_in_every_mode(command):
    assert devices.refuse_reason(command)


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /tmp/build",
        "rm file.txt",
        "ls -la /",
        "dd if=a of=b",
        "echo hi > /dev/null",
        "systemctl status nginx",
        "rm -r /var/log/old",
    ],
)
def test_ordinary_commands_are_not_refused(command):
    assert devices.refuse_reason(command) is None


def test_file_tools_are_confined_to_the_transfers_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "transfers_dir", str(tmp_path / "t"))
    assert devices.local_file("a.bin", must_exist=False).parent == (tmp_path / "t").resolve()
    assert devices.local_file("sub/b.bin", must_exist=False).is_relative_to((tmp_path / "t").resolve())
    for bad in ["../x", "/etc/passwd", "~/.ssh/id_ed25519", "a/../../x", "", "nul\x00"]:
        with pytest.raises(ValueError):
            devices.local_file(bad, must_exist=False)
    with pytest.raises(ValueError):
        devices.local_file("missing.bin", must_exist=True)


def test_a_symlink_cannot_lead_out_of_the_transfers_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "transfers_dir", str(tmp_path / "t"))
    root = devices.transfers()
    (tmp_path / "secret").write_text("x")
    (root / "link").symlink_to(tmp_path / "secret")
    with pytest.raises(ValueError):
        devices.local_file("link", must_exist=True)


@pytest.mark.parametrize(
    ("command", "risk"),
    [
        ("getprop ro.product.model", "read"),
        ("getprop | grep ro.build", "read"),
        ("dumpsys battery", "read"),
        ("pm list packages -3", "read"),
        ("settings get secure android_id", "read"),
        ("logcat -d -t 100", "read"),
        ("cat /proc/cpuinfo", "read"),
        ("ps -A | grep chrome | head -5", "read"),
        ("pm uninstall com.x", "danger"),
        ("settings put global x 1", "danger"),
        ("input tap 5 5", "danger"),
        ("am start -n a/b", "danger"),
        ("logcat -c", "danger"),
        ("cat /sdcard/private.txt", "danger"),
        ("getprop; reboot", "danger"),
        ("ls > /sdcard/x", "danger"),
        ("echo $(id)", "danger"),
        ("ls && rm x", "danger"),
        ("", "danger"),
    ],
)
def test_adb_classifier_lets_only_looking_through(command, risk):
    assert adbkit.classify(command) == risk


@pytest.mark.parametrize(
    "spec", ["-oProxyCommand@host", "user@-oProxyCommand", "user@host;id", "nouser", "u@h:99999x", "a b@c"]
)
def test_ssh_targets_cannot_smuggle_options(spec):
    with pytest.raises(ValueError):
        sshkit._adhoc(spec)


def test_ssh_target_parsing():
    t = sshkit._adhoc("me@10.0.0.5:2222")
    assert (t.user, t.host, t.port) == ("me", "10.0.0.5", 2222)
    assert sshkit._adhoc("root@box.example.com").port == 22


def test_ssh_options_ignore_personal_config_and_never_forward():
    opts, env = sshkit._options(sshkit.Target(host="h", user="u"))
    joined = " ".join(opts)
    assert (
        "-F /dev/null" in joined
        and "ForwardAgent=no" in joined
        and "IdentityAgent=none" in joined
        and "StrictHostKeyChecking=yes" in joined
    )
    assert "BatchMode=yes" in joined and str(sshkit.key_path()) in joined
    assert "SANCTUARY_SSH_PASSWORD" not in env


def test_passwords_travel_only_in_the_child_environment():
    opts, env = sshkit._options(sshkit.Target(host="h", user="u", auth="password", password="hunter2"))
    assert "hunter2" not in " ".join(opts)
    assert env["SANCTUARY_SSH_PASSWORD"] == "hunter2" and env["SSH_ASKPASS_REQUIRE"] == "force"


def test_approval_follows_the_risk_of_each_call():
    assert TOOLS["ssh_hosts"].risk == READ and TOOLS["adb_devices"].risk == READ
    for name in ("ssh_upload", "ssh_download", "adb_push", "adb_pull", "adb_install", "adb_screenshot", "adb_connect"):
        assert TOOLS[name].risk == DANGER, name


def _ctx():
    with Session(engine) as s:
        a = AgentSession(title="t", autonomy="ask")
        s.add(a)
        s.commit()
        s.refresh(a)
        return a


def test_ssh_run_asks_in_ask_mode_unless_the_owner_trusted_that_host_and_never_in_read_only():
    agent = _ctx()
    ctx = ToolContext(session=agent)
    with Session(engine) as s:
        s.add(SshHost(alias="t-trusted", host="h", username="u", auto_approve=True))
        s.add(SshHost(alias="t-normal", host="h2", username="u"))
        s.commit()
    try:
        risk = TOOLS["ssh_run"].risk
        assert asyncio.run(risk({"host": "t-normal"}, ctx)) == DANGER
        assert asyncio.run(risk({"host": "u@some.new.host"}, ctx)) == DANGER  # a machine that is not saved always asks
        assert asyncio.run(risk({"host": "t-trusted"}, ctx)) == READ
        with Session(engine) as s:
            row = s.get(AgentSession, agent.id)
            row.autonomy = "read_only"
            s.add(row)
            s.commit()
        assert asyncio.run(risk({"host": "t-trusted"}, ctx)) == DANGER  # read-only still refuses (policy denies DANGER)
    finally:
        with Session(engine) as s:
            for row in s.exec(select(SshHost).where(SshHost.alias.in_(["t-trusted", "t-normal"]))).all():
                s.delete(row)
            s.delete(s.get(AgentSession, agent.id))
            s.commit()


def test_a_blocked_command_never_reaches_ssh_or_adb():
    ctx = ToolContext(session=AgentSession(id=999999, autonomy="yolo"))
    for name, args in (
        ("ssh_run", {"host": "u@h", "command": "rm -rf /"}),
        ("adb_shell", {"command": "rm -rf /sdcard"}),
    ):
        result = asyncio.run(TOOLS[name].handler(args, ctx))
        assert not result.ok and "Refused" in result.text, name


def test_approval_cards_say_what_will_happen():
    ctx = ToolContext(session=AgentSession(id=999999))
    text = asyncio.run(TOOLS["ssh_run"].describe({"host": "u@h.example", "command": "uptime"}, ctx))
    assert "u@h.example" in text and "uptime" in text and "not a saved host" in text
    assert "getprop" in asyncio.run(TOOLS["adb_shell"].describe({"command": "getprop"}, ctx))


def test_hosts_api_never_returns_a_password_and_validates():
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/devices/ssh",
            json={"alias": "t-pw", "host": "10.9.9.9", "username": "root", "auth": "password", "password": "s3cret"},
        )
        assert r.status_code == 201
        data = r.json()["data"]
        try:
            assert (
                data["has_password"] is True
                and "password" not in data
                and "password_enc" not in data
                and "s3cret" not in r.text
            )
            assert "s3cret" not in client.get("/api/v1/devices/ssh").text
            assert (
                client.post("/api/v1/devices/ssh", json={"alias": "Bad Name", "host": "x", "username": "u"}).status_code
                == 422
            )
            assert (
                client.post(
                    "/api/v1/devices/ssh", json={"alias": "t-pw2", "host": "x", "username": "u", "auth": "password"}
                ).status_code
                == 422
            )
            assert (
                client.post(
                    "/api/v1/devices/ssh", json={"alias": "t-opt", "host": "x", "username": "-oProxyCommand"}
                ).status_code
                == 422
            )
            assert (
                client.post("/api/v1/devices/ssh", json={"alias": "t-pw", "host": "x", "username": "u"}).status_code
                == 409
            )
            assert (
                client.patch(f"/api/v1/devices/ssh/{data['id']}", json={"note": "hi"}).json()["data"]["has_password"]
                is True
            )  # a patch keeps the password
        finally:
            client.delete(f"/api/v1/devices/ssh/{data['id']}")


def test_the_approval_flow_denies_a_declined_ssh_call():
    agent = _ctx()
    try:

        async def decline(*_):
            return False

        from app.core import Bus, Event
        from app.features.safety import plugin as ext_policy

        bus = Bus()
        ext_policy.install(bus, decline)
        out = asyncio.run(
            bus.emit(
                Event(
                    "tool.call",
                    agent.id,
                    {"id": "c", "name": "ssh_run", "args": {"host": "u@never.contacted.example", "command": "uptime"}},
                )
            )
        )
        assert out.deny and "declined" in out.deny.reason
    finally:
        with Session(engine) as s:
            s.delete(s.get(AgentSession, agent.id))
            s.commit()


def test_keys_are_named_safely_and_never_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ssh_dir", str(tmp_path / "ssh"))
    pub = asyncio.run(sshkit.new_key("nas"))
    assert pub.startswith("ssh-ed25519 ") and "PRIVATE" not in pub
    assert (tmp_path / "ssh" / "keys" / "nas").exists() and (tmp_path / "ssh" / "keys" / "nas.pub").exists()
    for bad in ["nas", "default", "Bad Name", "../x", "a/b", ""]:
        with pytest.raises(ValueError):
            asyncio.run(sshkit.new_key(bad))
    assert sshkit.key_file("nas") == tmp_path / "ssh" / "keys" / "nas"
    for bad in ["../nas", "missing", "a/../../x"]:
        with pytest.raises(ValueError):
            sshkit.key_file(bad)
    assert all("PRIVATE" not in k["public_key"] for k in sshkit.list_keys())


def test_the_agent_can_save_hosts_but_never_grant_itself_no_approval_or_a_password():
    from app.features.devices.ssh import tools

    props = TOOLS["ssh_add_host"].parameters["properties"]
    assert "auto_approve" not in props and "password" not in props and "identity_file" not in props
    ctx = ToolContext(session=AgentSession(id=999999, autonomy="ask"))
    run = lambda **a: asyncio.run(tools.ssh_add_host(a, ctx))  # noqa: E731
    try:
        ok = run(alias="t-agent", host="10.1.2.3", username="pi", password="hunter2", auto_approve=True)
        assert ok.ok and "ignored" in ok.text
        with Session(engine) as s:
            row = s.exec(select(SshHost).where(SshHost.alias == "t-agent")).first()
            assert row.auth == "key" and row.auto_approve is False and row.password_enc == ""
        assert not run(alias="t-agent", host="10.1.2.3", username="pi").ok  # name taken
        assert not run(alias="Bad Name", host="h", username="u").ok
        assert not run(alias="t-x", host="-oProxyCommand=y", username="u").ok
        assert not run(alias="t-x", host="h", username="u", key="no-such-key").ok
    finally:
        with Session(engine) as s:
            for row in s.exec(select(SshHost).where(SshHost.alias == "t-agent")).all():
                s.delete(row)
            s.commit()


def test_installing_a_key_refuses_anything_that_is_not_a_public_key():
    t = sshkit.Target(host="h", user="u")
    for bad in ["", "rm -rf /", "ssh-ed25519 AAAA'; rm -rf / #", "ssh-ed25519 AAAA\nssh-ed25519 BBBB"]:
        with pytest.raises(ValueError):
            asyncio.run(sshkit.install_key(t, bad))
