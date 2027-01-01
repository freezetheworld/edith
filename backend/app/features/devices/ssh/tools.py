"""SSH tools: run commands on, and move files to and from, other machines (servers, VMs, anything with sshd).

Approval follows the autonomy mode like shell_run: ask mode asks for each call, read-only refuses, yolo runs. A host the owner
marks "run here without asking" skips the question (never in read-only). Destructive commands are refused in every mode.
Engine and rules: app/features/devices/ssh/kit.py, app/features/devices/rules.py.
"""

from sqlmodel import Session, select

from app.agent.registry import tool
from app.agent.types import ACT, DANGER, READ, ToolContext, ToolResult
from app.features.devices import rules as devices
from app.features.devices.ssh import kit as sshkit
from app.foundation.db import engine
from app.foundation.models import AgentSession, SshHost

HOST_ARG = {
    "type": "string",
    "description": "A saved host's alias (see ssh_hosts) or user@host[:port] for a machine that is not saved.",
}


async def _run_risk(args: dict, ctx: ToolContext) -> str:
    """A saved host the owner trusts with 'run here without asking' is READ, but never when the chat is read-only."""
    try:
        t = sshkit.resolve(str(args.get("host", "")))
    except ValueError:
        return DANGER
    if not (t.registered and t.auto_approve):
        return DANGER
    with Session(engine) as s:
        current = s.get(AgentSession, ctx.session.id)
    return DANGER if (current.autonomy if current else ctx.session.autonomy) == "read_only" else READ


async def _describe_run(args: dict, ctx: ToolContext) -> str:
    try:
        t = sshkit.resolve(str(args.get("host", "")))
        where = t.label + ("" if t.registered else " (not a saved host)")
    except ValueError:
        where = str(args.get("host", ""))
    return f"SSH to {where}: {str(args.get('command', ''))[:300]}"


def _format(label: str, res: sshkit.Result, public_key: str = "") -> ToolResult:
    if res.kind:
        text = f"[{label}] could not complete ({res.kind}): {res.hint}\n{devices.trim(res.err, 1200)}"
        if res.kind == "auth" and public_key:
            text += f"\nEDITH's public key (authorize it with ssh-copy-id or authorized_keys): {public_key}"
        return ToolResult(text=text, ok=False, summary=f"{label}: {res.kind.replace('_', ' ')}")
    parts = [f"[{label}] exit {res.code} · {res.secs:.1f}s"]
    if res.out.strip():
        parts.append(devices.trim(res.out))
    if res.err.strip():
        parts += ["--- stderr ---", devices.trim(res.err, 2500)]
    return ToolResult(text="\n".join(parts), ok=res.code == 0, summary=f"{label}: exit {res.code}")


@tool(
    "ssh_hosts",
    "List the machines you can SSH into (saved hosts) and your own public SSH key. Start here before ssh_run.",
    {"type": "object", "properties": {}},
)
async def ssh_hosts(args: dict, ctx: ToolContext) -> ToolResult:
    public = await sshkit.ensure_identity()
    with Session(engine) as s:
        rows = s.exec(select(SshHost).order_by(SshHost.alias)).all()
    if not rows:
        lines = ["No saved hosts. You can still ssh_run to any user@host[:port] once its key is trusted."]
    else:
        lines = ["Saved hosts:"]
        for r in rows:
            extra = (
                [r.auth + " auth"]
                + ([f"via {r.jump}"] if r.jump else [])
                + (["runs without asking"] if r.auto_approve else [])
                + ([r.note] if r.note else [])
            )
            lines.append(
                f"- {r.alias}: {r.username}@{r.host}"
                + (f":{r.port}" if r.port != 22 else "")
                + " ("
                + "; ".join(extra)
                + ")"
            )
    lines.append(f"\nYour public key (a server must have it in authorized_keys for key auth): {public}")
    others = [k for k in sshkit.list_keys() if k["name"] != "default"]
    if others:
        lines.append("Other keys you made: " + ", ".join(k["name"] for k in others) + " (ssh_keys shows them).")
    return ToolResult(text="\n".join(lines), summary=f"{len(rows)} saved host(s)")


@tool(
    "ssh_run",
    "Run one non-interactive command on another machine over SSH and get its output (exit code, stdout, stderr). Connections are "
    "reused, so several calls to one host are fast. Each call is separate: use `cwd` or `cd x && y` instead of relying on a previous cd. "
    "No sudo password prompts or interactive programs. Catastrophic commands (wiping disks, rm -rf of system directories) are refused.",
    {
        "type": "object",
        "properties": {
            "host": HOST_ARG,
            "command": {"type": "string"},
            "cwd": {"type": "string", "description": "Directory to run it in."},
            "timeout": {
                "type": "integer",
                "description": "Seconds, 1-900 (default 60). The command is killed after this.",
            },
        },
        "required": ["host", "command"],
    },
    risk=_run_risk,
    describe=_describe_run,
)
async def ssh_run(args: dict, ctx: ToolContext) -> ToolResult:
    command = str(args.get("command", "")).strip()
    if not command:
        return ToolResult(text="Give a command to run.", ok=False, summary="No command")
    if why := devices.refuse_reason(command):
        return ToolResult(text=why, ok=False, summary="Blocked command")
    try:
        t = sshkit.resolve(str(args.get("host", "")))
        timeout = max(1, min(int(args.get("timeout") or 60), 900))
    except (ValueError, TypeError) as exc:
        return ToolResult(text=str(exc), ok=False, summary="Bad host")
    res = await sshkit.run(t, command, timeout, str(args.get("cwd") or ""))
    return _format(t.alias or t.label, res, await sshkit.ensure_identity())


@tool(
    "ssh_trust",
    "Trust a machine's SSH host key, which is required once before the first login. Call with only `host` to read the key fingerprints "
    "the machine presents (nothing is trusted yet), show them to the owner, then call again with `fingerprint` to trust that exact key.",
    {
        "type": "object",
        "properties": {
            "host": HOST_ARG,
            "fingerprint": {"type": "string", "description": "SHA256:… exactly as shown."},
        },
        "required": ["host"],
    },
    risk=lambda args, ctx: _trust_risk(args),
    describe=lambda args, ctx: _describe_trust(args),
)
async def ssh_trust(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        t = sshkit.resolve(str(args.get("host", "")))
    except ValueError as exc:
        return ToolResult(text=str(exc), ok=False, summary="Bad host")
    fingerprint = str(args.get("fingerprint") or "").strip()
    if not fingerprint:
        keys = await sshkit.scan_keys(t)
        if not keys:
            return ToolResult(
                text=f"{t.label} did not answer on port {t.port}: no SSH host keys could be read.",
                ok=False,
                summary="No host keys",
            )
        lines = [f"{t.label} presents:"] + [f"- {k['type']}  {k['fingerprint']}" for k in keys]
        lines.append(
            "Check one against the real machine (e.g. `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on it), then call ssh_trust again with that fingerprint."
        )
        return ToolResult(text="\n".join(lines), summary=f"{len(keys)} host key(s) from {t.host}")
    try:
        trusted = await sshkit.trust(t, fingerprint)
    except ValueError as exc:
        return ToolResult(text=str(exc), ok=False, summary="Fingerprint mismatch")
    return ToolResult(text=f"Trusted {t.label}: {trusted}.", summary=f"Trusted {t.host}")


async def _trust_risk(args: dict) -> str:
    return DANGER if str(args.get("fingerprint") or "").strip() else READ  # reading fingerprints trusts nothing


async def _describe_trust(args: dict) -> str:
    return f"Trust SSH host key {args.get('fingerprint', '')} for {args.get('host', '')}"


@tool(
    "ssh_upload",
    "Copy a file from the transfers folder to another machine over SSH. `file` is a plain name inside the transfers folder (the only local place "
    "this tool reads); `remote_path` is the destination path on the machine.",
    {
        "type": "object",
        "properties": {"host": HOST_ARG, "file": {"type": "string"}, "remote_path": {"type": "string"}},
        "required": ["host", "file", "remote_path"],
    },
    risk=DANGER,
    describe=lambda args, ctx: _describe_copy("Upload", args),
)
async def ssh_upload(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        t = sshkit.resolve(str(args.get("host", "")))
        local = devices.local_file(str(args.get("file", "")), must_exist=True)
    except ValueError as exc:
        return ToolResult(text=str(exc), ok=False, summary="Can't upload")
    if not local.is_file():
        return ToolResult(
            text=f"{args.get('file')} is a directory; pack it first (tar) and upload the archive.",
            ok=False,
            summary="Not a file",
        )
    res = await sshkit.upload(t, local, str(args.get("remote_path", "")))
    if res.kind or res.code:
        return _format(t.alias or t.label, res, await sshkit.ensure_identity())
    return ToolResult(
        text=f"Uploaded {local.name} ({local.stat().st_size:,} bytes) to {t.label}:{args.get('remote_path')}.",
        summary=f"Uploaded {local.name} to {t.alias or t.host}",
    )


@tool(
    "ssh_download",
    "Copy a file from another machine over SSH into the transfers folder. `remote_path` is on the machine; `file` is the plain name to save it as.",
    {
        "type": "object",
        "properties": {"host": HOST_ARG, "remote_path": {"type": "string"}, "file": {"type": "string"}},
        "required": ["host", "remote_path", "file"],
    },
    risk=DANGER,
    describe=lambda args, ctx: _describe_copy("Download", args),
)
async def ssh_download(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        t = sshkit.resolve(str(args.get("host", "")))
        local = devices.local_file(str(args.get("file", "")), must_exist=False)
    except ValueError as exc:
        return ToolResult(text=str(exc), ok=False, summary="Can't download")
    res = await sshkit.download(t, str(args.get("remote_path", "")), local)
    if res.kind or res.code:
        return _format(t.alias or t.label, res, await sshkit.ensure_identity())
    size = local.stat().st_size if local.exists() else 0
    return ToolResult(
        text=f"Downloaded {args.get('remote_path')} from {t.label} to transfers/{local.name} ({size:,} bytes).",
        summary=f"Downloaded {local.name} from {t.alias or t.host}",
    )


async def _describe_copy(verb: str, args: dict) -> str:
    return f"{verb} {args.get('file', '')} {'to' if verb == 'Upload' else 'from'} {args.get('host', '')}:{args.get('remote_path', '')}"


# ---------------------------------------------------------------------------------------------- hosts and keys


@tool(
    "ssh_add_host",
    "Save a machine so you can use it by name. Key authentication only: passwords are never given to you, the owner enters them in Settings → Devices. "
    "You cannot make a host 'run without asking'; only the owner can. After saving, the machine must have your public key (ssh_keys) and its host key must be trusted (ssh_trust).",
    {
        "type": "object",
        "properties": {
            "alias": {"type": "string", "description": "Short lowercase name, e.g. nas, vm-dev."},
            "host": {"type": "string", "description": "IP address or host name."},
            "username": {"type": "string"},
            "port": {"type": "integer", "description": "Default 22."},
            "key": {"type": "string", "description": "Name of one of your keys (ssh_keys). Default: your main key."},
            "jump": {"type": "string", "description": "A saved alias or user@host to hop through."},
            "note": {"type": "string"},
        },
        "required": ["alias", "host", "username"],
    },
    risk=ACT,
    describe=lambda args, ctx: _describe_add(args),
)
async def ssh_add_host(args: dict, ctx: ToolContext) -> ToolResult:
    alias = str(args.get("alias", "")).strip().lower()
    host, user = str(args.get("host", "")).strip(), str(args.get("username", "")).strip()
    try:
        port = int(args.get("port") or 22)
        sshkit.validate_host(alias, host, port, user, "key")
        key = str(args.get("key") or "").strip().lower()
        if key and key != "default":
            sshkit.key_file(key)  # must be one of your own keys
        else:
            key = ""
    except (ValueError, TypeError) as exc:
        return ToolResult(text=str(exc), ok=False, summary="Can't save that host")
    with Session(engine) as s:
        if s.exec(select(SshHost).where(SshHost.alias == alias)).first():
            return ToolResult(
                text=f"There is already a host named {alias}. Use another name, or ask the owner to edit it in Settings → Devices.",
                ok=False,
                summary="Name taken",
            )
        s.add(
            SshHost(
                alias=alias,
                host=host,
                port=port,
                username=user,
                auth="key",
                identity_file=key,
                jump=str(args.get("jump") or "").strip(),
                note=str(args.get("note") or "").strip(),
            )
        )
        s.commit()
    pub = next((k["public_key"] for k in sshkit.list_keys() if k["name"] == (key or "default")), "")
    note = (
        " A password was ignored: passwords are only set by the owner in Settings → Devices."
        if args.get("password")
        else ""
    )
    return ToolResult(
        text=f"Saved {alias} ({user}@{host}:{port}, key {key or 'default'}).{note}\nNext: the machine must trust that key: add this line to ~/.ssh/authorized_keys on it (or ssh_install_key if you can already log in):\n{pub}\nThen ssh_trust {alias} to verify its host key.",
        summary=f"Saved host {alias}",
    )


async def _describe_add(args: dict) -> str:
    return f"Save SSH host {args.get('alias', '')}: {args.get('username', '')}@{args.get('host', '')}:{args.get('port') or 22}"


@tool(
    "ssh_remove_host",
    "Forget a saved SSH host (the machine itself is not touched).",
    {"type": "object", "properties": {"alias": {"type": "string"}}, "required": ["alias"]},
    risk=ACT,
    describe=lambda args, ctx: _describe_remove(args),
)
async def ssh_remove_host(args: dict, ctx: ToolContext) -> ToolResult:
    alias = str(args.get("alias", "")).strip().lower()
    with Session(engine) as s:
        row = s.exec(select(SshHost).where(SshHost.alias == alias)).first()
        if not row:
            return ToolResult(text=f"No saved host named {alias}.", ok=False, summary="No such host")
        s.delete(row)
        s.commit()
    return ToolResult(text=f"Removed {alias}.", summary=f"Removed host {alias}")


async def _describe_remove(args: dict) -> str:
    return f"Forget SSH host {args.get('alias', '')}"


@tool(
    "ssh_keys",
    "Show your SSH public keys (the main one and any you made) and how to authorize one on a machine. Only public keys are shown; private keys never leave this computer.",
    {"type": "object", "properties": {}},
)
async def ssh_keys(args: dict, ctx: ToolContext) -> ToolResult:
    await sshkit.ensure_identity()
    keys = sshkit.list_keys()
    lines = ["Your public keys:"] + [f"- {k['name']}: {k['public_key']}" for k in keys]
    lines.append(
        "\nTo authorize one: append its line to ~/.ssh/authorized_keys on the machine (as the user you log in as), or run ssh_install_key on a host you can already log in to."
    )
    return ToolResult(text="\n".join(lines), summary=f"{len(keys)} key(s)")


@tool(
    "ssh_keygen",
    "Make a new SSH key pair (ed25519) and give the owner its PUBLIC half to add to a machine, e.g. a dedicated key per server. The private key stays on this "
    "computer and is never shown. Optionally attach it to a saved host. Keys are never overwritten.",
    {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "e.g. nas, work-vps"},
            "host": {"type": "string", "description": "A saved host's alias to use this key for."},
            "comment": {"type": "string"},
        },
        "required": ["name"],
    },
    risk=ACT,
    describe=lambda args, ctx: _describe_keygen(args),
)
async def ssh_keygen(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        public = await sshkit.new_key(str(args.get("name", "")), str(args.get("comment") or ""))
    except (ValueError, RuntimeError) as exc:
        return ToolResult(text=str(exc), ok=False, summary="Could not make the key")
    name = str(args.get("name", "")).strip().lower()
    attached = ""
    alias = str(args.get("host") or "").strip().lower()
    if alias:
        with Session(engine) as s:
            row = s.exec(select(SshHost).where(SshHost.alias == alias)).first()
            if row:
                row.identity_file, row.auth = name, "key"
                s.add(row)
                s.commit()
                attached = f" It is now the key for {alias}."
            else:
                attached = f" (There is no saved host named {alias}, so it was not attached.)"
    return ToolResult(
        text=f"Made key '{name}'.{attached}\nPublic key to add to the machine's ~/.ssh/authorized_keys:\n{public}",
        summary=f"New SSH key '{name}'",
    )


async def _describe_keygen(args: dict) -> str:
    return f"Create SSH key '{args.get('name', '')}'" + (f" for {args['host']}" if args.get("host") else "")


@tool(
    "ssh_install_key",
    "Put one of your public keys on a machine you can ALREADY log in to (for example one saved with a password), so it accepts your key from then on. "
    "With switch_to_key, the saved host is moved to key login and its stored password is deleted once the key is proven to work.",
    {
        "type": "object",
        "properties": {
            "host": HOST_ARG,
            "key": {"type": "string", "description": "Key name from ssh_keys (default: your main key)."},
            "switch_to_key": {"type": "boolean"},
        },
        "required": ["host"],
    },
    risk=DANGER,
    describe=lambda args, ctx: _describe_install(args),
)
async def ssh_install_key(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        t = sshkit.resolve(str(args.get("host", "")))
        name = str(args.get("key") or "default").strip().lower()
        public = next((k["public_key"] for k in sshkit.list_keys() if k["name"] == name), "")
        if not public:
            raise ValueError(f"There is no key named {name}. ssh_keys lists them.")
        res = await sshkit.install_key(t, public)
    except (ValueError, TypeError) as exc:
        return ToolResult(text=str(exc), ok=False, summary="Can't install the key")
    if res.kind or res.code or "key-installed" not in res.out:
        return _format(t.alias or t.label, res, await sshkit.ensure_identity())
    msg = f"Installed key '{name}' on {t.label}."
    if args.get("switch_to_key") and t.registered:
        proof = sshkit.Target(
            host=t.host,
            user=t.user,
            port=t.port,
            alias=t.alias,
            auth="key",
            identity="" if name == "default" else name,
            jump=t.jump,
        )
        check = await sshkit.run(proof, "echo key-works", 15)
        if check.code == 0 and "key-works" in check.out:
            with Session(engine) as s:
                row = s.exec(select(SshHost).where(SshHost.alias == t.alias)).first()
                if row:
                    row.auth, row.identity_file, row.password_enc = "key", "" if name == "default" else name, ""
                    s.add(row)
                    s.commit()
            msg += f" {t.alias} now logs in with the key and its stored password was deleted."
        else:
            msg += " The key did not work for login yet, so the password setup was left as it was."
    return ToolResult(text=msg, summary=f"Installed key on {t.alias or t.host}")


async def _describe_install(args: dict) -> str:
    return f"Add SSH key '{args.get('key') or 'default'}' to {args.get('host', '')} (authorized_keys)" + (
        " and switch it to key login" if args.get("switch_to_key") else ""
    )
