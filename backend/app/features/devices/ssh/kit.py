"""SSH for the agent, built on the system OpenSSH client.

Design rules (docs/07):
  * EDITH has her OWN key (ed25519, in settings.ssh_dir). Your personal ~/.ssh keys, agent and config are never used or forwarded.
  * Passwords are stored encrypted and reach ssh only through an askpass helper in the child's environment: never on a command
    line, never in the model's context.
  * Host keys are verified strictly. An unknown host is refused until its fingerprint is trusted on purpose (ssh_trust); a CHANGED key
    is always refused.
  * Connections are multiplexed (ControlPersist), so a series of commands to one host costs one login.
"""

import asyncio
import contextlib
import os
import re
import signal
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlmodel import Session, select

from app.features.terminals import recorder
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import SshHost
from app.providers import client as providers

HOST_OK = re.compile(r"^[A-Za-z0-9_.\-:\[\]]+$")
USER_OK = re.compile(r"^[A-Za-z0-9_.\-]+$")


def _dir() -> Path:
    path = Path(settings.ssh_dir)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def key_path() -> Path:
    return _dir() / "id_ed25519"


def known_hosts() -> Path:
    return _dir() / "known_hosts"


def _control_dir() -> Path:
    path = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "sanctuary-ssh"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _askpass() -> Path:
    path = _dir() / "askpass.sh"
    if not path.exists():
        path.write_text('#!/bin/sh\nprintf "%s\\n" "$SANCTUARY_SSH_PASSWORD"\n')
        path.chmod(0o700)
    return path


ALIAS_OK = re.compile(r"^[a-z0-9][a-z0-9_.\-]{0,39}$")
KEYNAME_OK = re.compile(r"^[a-z0-9][a-z0-9_.\-]{0,39}$")
USER_NAME_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")


def validate_host(alias: str, host: str, port: int, username: str, auth: str) -> None:
    """The one place the rules for a saved host live (API and agent tools both use it). Raises ValueError."""
    if not ALIAS_OK.match(alias):
        raise ValueError("The name is lowercase letters, digits, dots, dashes or underscores (up to 40).")
    if not re.match(r"^[A-Za-z0-9_.\-:]+$", host) or host.startswith("-"):
        raise ValueError("The host must be a name or an IP address.")
    if not USER_NAME_OK.match(username):
        raise ValueError("The user name has characters ssh will not accept.")
    if not 1 <= port <= 65535:
        raise ValueError("The port must be between 1 and 65535.")
    if auth not in ("key", "password"):
        raise ValueError("Authentication is key or password.")


def keys_dir() -> Path:
    path = _dir() / "keys"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def key_file(identity: str) -> Path:
    """The private key for a host: EDITH's default, a named key from the keys folder, or (set by the owner only) an absolute path."""
    identity = (identity or "").strip()
    if not identity:
        return key_path()
    if identity.startswith("/"):
        return Path(identity)
    if not KEYNAME_OK.match(identity):
        raise ValueError(f"'{identity}' is not a key name. Keys: {', '.join(k['name'] for k in list_keys())}.")
    path = keys_dir() / identity
    if not path.exists():
        raise ValueError(f"There is no key named '{identity}'. Keys: {', '.join(k['name'] for k in list_keys())}.")
    return path


def list_keys() -> list[dict]:
    """EDITH's default key plus every named key, with the public half (the private half never leaves this machine)."""
    keys = []
    default = key_path().with_suffix(".pub")
    if default.exists():
        keys.append({"name": "default", "public_key": default.read_text().strip()})
    for pub in sorted(keys_dir().glob("*.pub")):
        keys.append({"name": pub.stem, "public_key": pub.read_text().strip()})
    return keys


async def new_key(name: str, comment: str = "") -> str:
    """Create a named ed25519 key pair (no passphrase) and return its public line. Never overwrites."""
    name = (name or "").strip().lower()
    if not KEYNAME_OK.match(name) or name == "default":
        raise ValueError(
            "A key name is lowercase letters, digits, dots, dashes or underscores (up to 40), and not 'default'."
        )
    path = keys_dir() / name
    if path.exists():
        raise ValueError(f"A key named '{name}' already exists. Pick another name (keys are never overwritten).")
    safe_comment = re.sub(r"[^A-Za-z0-9_.@\- ]", "", comment)[:60] or f"edith-{name}@sanctuary"
    proc = await asyncio.create_subprocess_exec(
        "ssh-keygen",
        "-q",
        "-t",
        "ed25519",
        "-N",
        "",
        "-C",
        safe_comment,
        "-f",
        str(path),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError("Could not create the key: " + err.decode(errors="replace")[:200])
    return path.with_suffix(".pub").read_text().strip()


async def ensure_identity() -> str:
    """EDITH's public key, creating the key pair the first time. This is what you authorize on a server."""
    key = key_path()
    if not key.exists():
        proc = await asyncio.create_subprocess_exec(
            "ssh-keygen",
            "-q",
            "-t",
            "ed25519",
            "-N",
            "",
            "-C",
            "edith@sanctuary",
            "-f",
            str(key),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError("Could not create EDITH's SSH key: " + err.decode(errors="replace")[:200])
    return key.with_suffix(".pub").read_text().strip()


@dataclass
class Target:
    host: str
    user: str
    port: int = 22
    alias: str = ""
    auth: str = "key"
    password: str = ""
    identity: str = ""
    jump: str = ""
    auto_approve: bool = False
    registered: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.user}@{self.host}" + (f":{self.port}" if self.port != 22 else "")

    @property
    def dest(self) -> str:
        return f"{self.user}@{self.host}"


def _adhoc(spec: str) -> Target:
    """user@host[:port] typed by the agent, for a machine that is not in the list."""
    m = re.fullmatch(
        r"(?:(?P<user>[^@\s]+)@)?(?P<host>\[[0-9a-fA-F:]+\]|[A-Za-z0-9_.\-]+)(?::(?P<port>\d{1,5}))?", spec.strip()
    )
    if not m or not m["user"]:
        raise ValueError(f"'{spec}' is neither a saved host nor user@host[:port]. Use ssh_hosts to see the saved ones.")
    host = m["host"].strip("[]")
    if not HOST_OK.match(host) or not USER_OK.match(m["user"]) or host.startswith("-") or m["user"].startswith("-"):
        raise ValueError("That host or user name has characters ssh will not accept.")
    return Target(host=host, user=m["user"], port=int(m["port"] or 22))


def resolve(spec: str) -> Target:
    """A saved host by alias, otherwise an ad-hoc user@host[:port]."""
    spec = (spec or "").strip()
    with Session(engine) as s:
        row = (
            s.exec(select(SshHost).where(SshHost.alias == spec.lower())).first()
            or s.exec(select(SshHost).where(SshHost.alias == spec)).first()
        )
    if row is None:
        return _adhoc(spec)
    return Target(
        host=row.host,
        user=row.username,
        port=row.port,
        alias=row.alias,
        auth=row.auth,
        password=providers.decrypt(row.password_enc) if row.password_enc else "",
        identity=row.identity_file,
        jump=row.jump,
        auto_approve=row.auto_approve,
        registered=True,
    )


def touch(alias: str) -> None:
    if not alias:
        return
    with Session(engine) as s:
        row = s.exec(select(SshHost).where(SshHost.alias == alias)).first()
        if row:
            row.last_used = datetime.now(UTC)
            s.add(row)
            s.commit()


def _options(t: Target) -> tuple[list[str], dict[str, str]]:
    """ssh/scp -o flags shared by every call, and the environment for the child."""
    opts = [
        "-F",
        "/dev/null",  # ignore ~/.ssh/config: only what Sanctuary configured applies
        "-o",
        "ConnectTimeout=10",
        "-o",
        "ServerAliveInterval=10",
        "-o",
        "ServerAliveCountMax=3",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ForwardX11=no",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "IdentityAgent=none",
        "-o",
        "LogLevel=ERROR",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "HashKnownHosts=no",
        "-o",
        "GlobalKnownHostsFile=/dev/null",
        "-o",
        f"UserKnownHostsFile={known_hosts()} {Path.home() / '.ssh' / 'known_hosts'}",
        "-o",
        "ControlMaster=auto",
        "-o",
        f"ControlPath={_control_dir()}/%C",
        "-o",
        "ControlPersist=120",
    ]
    env = dict(os.environ)
    if t.auth == "password":
        opts += [
            "-o",
            "BatchMode=no",
            "-o",
            "PubkeyAuthentication=no",
            "-o",
            "PreferredAuthentications=password,keyboard-interactive",
            "-o",
            "NumberOfPasswordPrompts=1",
        ]
        env.update(SSH_ASKPASS=str(_askpass()), SSH_ASKPASS_REQUIRE="force", SANCTUARY_SSH_PASSWORD=t.password)
        env.pop("DISPLAY", None)
    else:
        opts += [
            "-o",
            "BatchMode=yes",
            "-o",
            "PasswordAuthentication=no",
            "-o",
            "IdentitiesOnly=yes",
            "-i",
            str(key_file(t.identity)),
        ]
    if t.jump:
        j = resolve(t.jump)
        opts += ["-J", f"{j.dest}" + (f":{j.port}" if j.port != 22 else "")]
    return opts, env


@dataclass
class Result:
    code: int
    out: str
    err: str
    secs: float
    kind: str = ""  # "" ok | hostkey | hostkey_changed | auth | network | timeout | other
    hint: str = ""


def _classify(err: str) -> tuple[str, str]:
    low = err.lower()
    if "remote host identification has changed" in low or "host key for" in low and "has changed" in low:
        return (
            "hostkey_changed",
            "The host's key CHANGED since it was trusted. That can mean a man-in-the-middle or a reinstalled machine. Do not retry; tell the owner.",
        )
    if (
        "host key verification failed" in low
        or "no ed25519 host key is known" in low
        or "no rsa host key is known" in low
        or "no ecdsa host key is known" in low
    ):
        return (
            "hostkey",
            "This host's key is not trusted yet. Run ssh_trust(host) to see its fingerprint, check it with the owner, then ssh_trust(host, fingerprint).",
        )
    if "permission denied" in low:
        return (
            "auth",
            "Login refused. For key auth the server must have EDITH's public key (see ssh_hosts); for password auth the saved password may be wrong.",
        )
    if any(
        x in low
        for x in (
            "connection refused",
            "timed out",
            "no route to host",
            "network is unreachable",
            "could not resolve",
            "connection closed",
            "connection reset",
        )
    ):
        return "network", "Could not reach the machine (down, wrong address/port, firewalled, or sshd not running)."
    return "other", ""


async def _spawn(
    args: list[str],
    env: dict[str, str],
    timeout: float,
    show: tuple[str, str] | None = None,
    user: str = "",
    host: str = "",
    cwd: str = "",
) -> Result:
    """`show` is (shell, command) for a command the Terminals panel should show; user/host/cwd are the real remote ones."""
    started = time.monotonic()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.DEVNULL, stdout=out, stderr=err, env=env, start_new_session=True
        )
        async with recorder.recording(*(show or ("", "")), [out, err], user=user, host=host, cwd=cwd) as rec:
            try:
                await asyncio.wait_for(proc.wait(), timeout=timeout)
                rec.done(proc.returncode)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                await proc.wait()
                rec.done(None, f"Timed out after {timeout:.0f}s and was killed")
                out.seek(0)
                err.seek(0)
                return Result(
                    -1,
                    out.read(200_000).decode(errors="replace"),
                    err.read(20_000).decode(errors="replace"),
                    time.monotonic() - started,
                    "timeout",
                    f"Timed out after {timeout:.0f}s and was killed.",
                )
        out.seek(0)
        err.seek(0)
        so, se = out.read(400_000).decode(errors="replace"), err.read(40_000).decode(errors="replace")
    kind, hint = ("", "")
    if proc.returncode == 255:
        kind, hint = _classify(se)
    return Result(proc.returncode or 0, so, se, time.monotonic() - started, kind, hint)


async def run(t: Target, command: str, timeout: float = 60.0, cwd: str = "") -> Result:
    await ensure_identity()
    opts, env = _options(t)
    if cwd:
        command = f"cd {_q(cwd)} && {command}"
    res = await _spawn(
        ["ssh", *opts, "-p", str(t.port), t.dest, command],
        env,
        timeout + 5,  # + a few seconds to log in
        show=(f"SSH: {t.alias or t.label}", command),
        user=t.user,
        host=t.host,
        cwd=cwd or "~",
    )
    touch(t.alias)
    return res


def _q(path: str) -> str:
    return "'" + path.replace("'", "'\\''") + "'"


def _remote(t: Target, path: str) -> str:
    host = f"[{t.host}]" if ":" in t.host else t.host
    return f"{t.user}@{host}:{path}"


async def _scp(t: Target, src: str, dst: str, timeout: float) -> Result:
    """scp in its modern (SFTP) mode, then the legacy protocol if that fails: servers without an SFTP subsystem still work."""
    await ensure_identity()
    opts, env = _options(t)
    base = ["scp", *opts, "-P", str(t.port)]
    res = await _spawn([*base, src, dst], env, timeout)
    if res.code != 0 and not res.kind:
        res = await _spawn([*base[:1], "-O", *base[1:], src, dst], env, timeout)
    touch(t.alias)
    return res


async def upload(t: Target, local: Path, remote: str, timeout: float = 300.0) -> Result:
    return await _scp(t, str(local), _remote(t, remote), timeout)


async def download(t: Target, remote: str, local: Path, timeout: float = 300.0) -> Result:
    return await _scp(t, _remote(t, remote), str(local), timeout)


async def scan_keys(t: Target) -> list[dict]:
    """The host's public keys with their SHA256 fingerprints, read from the network (nothing is trusted yet)."""
    proc = await asyncio.create_subprocess_exec(
        "ssh-keyscan",
        "-T",
        "8",
        "-p",
        str(t.port),
        "-t",
        "ed25519,ecdsa,rsa",
        t.host,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        return []
    keys = []
    for line in out.decode(errors="replace").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        fp = await asyncio.create_subprocess_exec(
            "ssh-keygen",
            "-lf",
            "-",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        fout, _ = await fp.communicate(line.encode())
        m = re.search(r"(SHA256:\S+)\s.*\((\w+)\)", fout.decode(errors="replace"))
        if m:
            keys.append({"fingerprint": m[1], "type": m[2], "line": line})
    return keys


async def trust(t: Target, fingerprint: str) -> str:
    """Add the key with exactly this fingerprint to EDITH's known_hosts. Returns the fingerprint that was trusted."""
    wanted = fingerprint.strip()
    for key in await scan_keys(t):
        if key["fingerprint"] == wanted:
            path = known_hosts()
            with path.open("a") as fh:
                fh.write(key["line"] + "\n")
            path.chmod(0o600)
            return f"{key['type']} {wanted}"
    raise ValueError(
        "None of the keys the host offers has that fingerprint. Run ssh_trust(host) again and copy it exactly."
    )


async def install_key(t: Target, public_key: str) -> Result:
    """Append a public key to the remote user's authorized_keys (once), using whatever login already works."""
    line = public_key.strip()
    if not re.fullmatch(r"ssh-(?:ed25519|rsa) [A-Za-z0-9+/=]+(?: [A-Za-z0-9_.@\- ]*)?", line):
        raise ValueError("That is not a public key line (ssh-ed25519 AAAA… comment).")
    cmd = (
        "umask 077; mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && "
        f"(grep -qxF {_q(line)} ~/.ssh/authorized_keys || echo {_q(line)} >> ~/.ssh/authorized_keys) && chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys && echo key-installed"
    )
    return await run(t, cmd, 20)
