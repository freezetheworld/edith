"use client";

// Settings → Devices: the machines EDITH may log in to over SSH (with her own public key to authorize), and the Android devices adb can see.
// Passwords are write-only here: they are stored encrypted and never shown again.

import { CheckIcon, CopyIcon, PlusIcon, RefreshCwIcon, ShieldCheckIcon } from "lucide-react";
import { useState } from "react";
import { ConfirmDialog, EmptyState, StatusBadge } from "@/components/kit";
import { fail, LoadError, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Dialog, DialogFooter, DialogHeader, DialogPanel, DialogPopup, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import type { AdbDevice, SshHost, SshKey, SshOverview, SshTest } from "@/lib/devices";

export function DevicesView() {
  const ssh = useApi<SshOverview>("/devices/ssh");
  const adb = useApi<AdbDevice[]>("/devices/adb", { pollMs: 8000 });
  const [editing, setEditing] = useState<SshHost | "new" | null>(null);
  const [removing, setRemoving] = useState<SshHost | null>(null);
  const [tests, setTests] = useState<Record<number, SshTest | "testing">>({});
  const [copied, setCopied] = useState<string | null>(null);
  const [keyName, setKeyName] = useState("");
  const [address, setAddress] = useState("");
  const [connecting, setConnecting] = useState(false);

  const test = async (host: SshHost) => {
    setTests((t) => ({ ...t, [host.id]: "testing" }));
    try {
      const result = await api<SshTest>(`/devices/ssh/${host.id}/test`, { method: "POST" });
      setTests((t) => ({ ...t, [host.id]: result }));
    } catch (error) {
      setTests((t) => ({ ...t, [host.id]: { ok: false, kind: "error", hint: error instanceof Error ? error.message : "Test failed.", secs: 0, detail: "", fingerprints: [] } }));
    }
  };

  const trust = async (host: SshHost, fingerprint: string) => {
    try {
      await api(`/devices/ssh/${host.id}/trust`, { method: "POST", body: { fingerprint } });
      notify(`Trusted ${host.alias}`);
      await test(host);
    } catch (error) {
      fail(error, "Could not trust that key");
    }
  };

  const copyKey = async (key: SshKey) => {
    try {
      await navigator.clipboard.writeText(key.public_key);
    } catch {
      /* the key is selectable below */
    }
    setCopied(key.name);
    setTimeout(() => setCopied(null), 1500);
  };

  const makeKey = async () => {
    try {
      await api("/devices/ssh/keys", { method: "POST", body: { name: keyName } });
      notify(`Key ${keyName} created`);
      setKeyName("");
      ssh.reload();
    } catch (error) {
      fail(error, "Could not make the key");
    }
  };

  const connect = async () => {
    setConnecting(true);
    try {
      const res = await api<{ ok: boolean; message: string }>("/devices/adb/connect", { method: "POST", body: { address } });
      if (res.ok) setAddress("");
      notify(res.message || (res.ok ? "Connected" : "Could not connect"));
      adb.reload();
    } catch (error) {
      fail(error, "Could not connect");
    } finally {
      setConnecting(false);
    }
  };

  const disconnect = async (device: AdbDevice) => {
    try {
      await api("/devices/adb/disconnect", { method: "POST", body: { address: device.serial } });
      adb.reload();
    } catch (error) {
      fail(error, "Could not disconnect");
    }
  };

  return (
    <section className="flex flex-col gap-8">
      <div>
        <h2 className="font-heading font-semibold text-xl">Devices</h2>
        <p className="max-w-xl text-muted-foreground text-sm">Machines and phones EDITH can work on. Every command she runs follows the autonomy mode of the chat; destructive ones (wiping disks, factory resets) are refused in every mode.</p>
      </div>

      {/* ---------------------------------------------------------------- SSH */}
      <div className="flex flex-col gap-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="font-medium">SSH hosts</h3>
            <p className="max-w-xl text-muted-foreground text-xs">She logs in with her own key, never yours. Any other <code>user@host</code> also works, but only after you approve it and trust its host key.</p>
          </div>
          <Button onClick={() => setEditing("new")}>
            <PlusIcon /> Add host
          </Button>
        </div>

        {ssh.error && <LoadError message={ssh.error} onRetry={ssh.reload} title="Devices unavailable" />}
        {ssh.loading && <Skeleton className="h-24" />}

        {ssh.data && (
          <div className="flex flex-col gap-2.5 rounded-xl border bg-card p-3">
            <span className="font-medium text-sm">EDITH’s public keys</span>
            {ssh.data.keys.map((key) => (
              <div className="flex flex-col gap-1" key={key.name}>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-muted-foreground text-xs">{key.name === "default" ? "Main key (used unless a host picks another)" : key.name}</span>
                  <Button onClick={() => void copyKey(key)} size="xs" variant="outline">
                    {copied === key.name ? <CheckIcon /> : <CopyIcon />} {copied === key.name ? "Copied" : "Copy"}
                  </Button>
                </div>
                <input aria-label={`Public SSH key ${key.name}`} className="w-full rounded-md border bg-background px-2 py-1.5 font-mono text-xs" onFocus={(e) => e.currentTarget.select()} readOnly value={key.public_key} />
              </div>
            ))}
            <p className="text-muted-foreground text-xs">
              Add a line to <code>~/.ssh/authorized_keys</code> on a server to let her in, or run <code>ssh-copy-id -f -i {ssh.data.key_path}.pub user@host</code>. Private halves stay on this machine and are never shown.
            </p>
            <form
              className="flex max-w-sm gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                if (keyName.trim()) void makeKey();
              }}
            >
              <Input aria-label="New key name" onChange={(e) => setKeyName(e.target.value.toLowerCase())} placeholder="Make another key: nas, work-vps…" size="sm" value={keyName} />
              <Button disabled={!keyName.trim()} size="sm" type="submit" variant="outline">
                Make key
              </Button>
            </form>
          </div>
        )}

        {ssh.data?.hosts.length === 0 && <EmptyState action={<Button onClick={() => setEditing("new")}>Add host</Button>} description="Save a server, a Raspberry Pi or a VM (Whonix needs sshd installed) so she can use it by name." title="No hosts yet" />}

        <ul className="flex flex-col divide-y rounded-xl border bg-card">
          {ssh.data?.hosts.map((host) => {
            const result = tests[host.id];
            return (
              <li className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3" key={host.id}>
                <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <span className="flex flex-wrap items-center gap-2 font-medium text-sm">
                    {host.alias}
                    <StatusBadge dot={false} label={host.auth === "key" ? "Key" : "Password"} size="sm" tone="neutral" />
                    {host.auto_approve && <StatusBadge dot={false} hint="Commands run on this host without asking, except in read-only chats." label="Runs without asking" size="sm" tone="warning" />}
                  </span>
                  <span className="truncate font-mono text-muted-foreground text-xs">
                    {host.username}@{host.host}
                    {host.port !== 22 ? `:${host.port}` : ""}
                    {host.jump ? ` via ${host.jump}` : ""}
                    {host.note ? ` · ${host.note}` : ""}
                  </span>
                  {result === "testing" && <span className="text-muted-foreground text-xs motion-safe:animate-pulse">Logging in…</span>}
                  {result && result !== "testing" && (
                    <span className="flex flex-col gap-1 text-xs" role="status">
                      <span className={result.ok ? "text-success-foreground" : "text-destructive-foreground"}>{result.ok ? `Logged in (${result.secs}s).` : result.hint || result.detail || "Could not log in."}</span>
                      {result.fingerprints.map((f) => (
                        <span className="flex flex-wrap items-center gap-2" key={f.fingerprint}>
                          <ShieldCheckIcon className="size-3.5 text-muted-foreground" />
                          <code className="break-all">{f.type} {f.fingerprint}</code>
                          <Button onClick={() => void trust(host, f.fingerprint)} size="xs" variant="outline">
                            Trust this key
                          </Button>
                        </span>
                      ))}
                      {result.fingerprints.length > 0 && <span className="text-muted-foreground">Compare it with the machine’s own (<code>ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</code>) before trusting.</span>}
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Button disabled={result === "testing"} onClick={() => void test(host)} size="sm" variant="outline">
                    Test
                  </Button>
                  <Button onClick={() => setEditing(host)} size="sm" variant="ghost">
                    Edit
                  </Button>
                  <Button onClick={() => setRemoving(host)} size="sm" variant="ghost">
                    Remove
                  </Button>
                </div>
              </li>
            );
          })}
        </ul>
      </div>

      {/* ---------------------------------------------------------------- ADB */}
      <div className="flex flex-col gap-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="font-medium">Android devices (adb)</h3>
            <p className="max-w-xl text-muted-foreground text-xs">Whatever the adb server sees, over USB or wireless debugging. Looking (getprop, dumpsys, pm list…) runs freely; changing anything asks first.</p>
          </div>
          <Button aria-label="Refresh devices" onClick={() => adb.reload()} size="icon-sm" variant="outline">
            <RefreshCwIcon />
          </Button>
        </div>
        {adb.data?.length === 0 && <p className="rounded-xl border bg-card px-4 py-6 text-center text-muted-foreground text-sm">No device connected. Plug one in with USB debugging on, or connect to a wireless one below.</p>}
        <ul className="flex flex-col divide-y rounded-xl border bg-card empty:hidden">
          {adb.data?.map((d) => (
            <li className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3" key={d.serial}>
              <div className="flex min-w-0 flex-1 flex-col">
                <span className="flex items-center gap-2 font-medium text-sm">
                  {d.model || d.product || "Android device"}
                  <StatusBadge label={d.state} size="sm" tone={d.state === "device" ? "success" : d.state === "unauthorized" ? "warning" : "danger"} />
                </span>
                <span className="font-mono text-muted-foreground text-xs">
                  {d.serial} · {d.transport}
                  {d.state === "unauthorized" ? " · unlock it and accept the debugging prompt" : ""}
                </span>
              </div>
              {d.transport === "network" && (
                <Button onClick={() => void disconnect(d)} size="sm" variant="ghost">
                  Disconnect
                </Button>
              )}
            </li>
          ))}
        </ul>
        <form
          className="flex max-w-md gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (address.trim()) void connect();
          }}
        >
          <Input aria-label="Device address" onChange={(e) => setAddress(e.target.value)} placeholder="Connect over the network: 192.168.0.214:5555" value={address} />
          <Button disabled={!address.trim() || connecting} type="submit" variant="outline">
            {connecting ? "Connecting…" : "Connect"}
          </Button>
        </form>
        <p className="text-muted-foreground text-xs">Files she pushes, pulls or uploads live in one folder (<code>~/.local/share/sanctuary/transfers</code>); she can’t read or write anywhere else on this machine through these tools.</p>
      </div>

      <HostDialog
        onClose={() => setEditing(null)}
        keys={ssh.data?.keys ?? []}
        onSaved={() => {
          setEditing(null);
          ssh.reload();
        }}
        target={editing}
      />
      <ConfirmDialog
        confirmLabel="Remove host"
        description="EDITH can no longer use it by name. The machine itself is untouched; its trusted host key stays on file."
        destructive
        facts={removing ? [{ label: "Host", value: `${removing.alias} (${removing.username}@${removing.host})` }] : undefined}
        onConfirm={async () => {
          if (!removing) return;
          await api(`/devices/ssh/${removing.id}`, { method: "DELETE" });
          notify(`${removing.alias} removed`);
          ssh.reload();
        }}
        onOpenChange={(open) => !open && setRemoving(null)}
        open={removing !== null}
        title="Remove SSH host"
      />
    </section>
  );
}

type Form = { alias: string; host: string; port: string; username: string; auth: "key" | "password"; password: string; identity_file: string; jump: string; auto_approve: boolean; note: string };
const EMPTY: Form = { alias: "", host: "", port: "22", username: "", auth: "key", password: "", identity_file: "", jump: "", auto_approve: false, note: "" };

function HostDialog({ target, keys, onClose, onSaved }: { target: SshHost | "new" | null; keys: SshKey[]; onClose: () => void; onSaved: () => void }) {
  return (
    <Dialog onOpenChange={(open) => !open && onClose()} open={target !== null}>
      {target !== null && <HostForm keys={keys} key={target === "new" ? "new" : target.id} onClose={onClose} onSaved={onSaved} target={target} />}
    </Dialog>
  );
}

function HostForm({ target, keys, onClose, onSaved }: { target: SshHost | "new"; keys: SshKey[]; onClose: () => void; onSaved: () => void }) {
  const editing = target !== "new" ? target : null;
  const [form, setForm] = useState<Form>(editing ? { alias: editing.alias, host: editing.host, port: String(editing.port), username: editing.username, auth: editing.auth, password: "", identity_file: editing.identity_file, jump: editing.jump, auto_approve: editing.auto_approve, note: editing.note } : EMPTY);
  const [saving, setSaving] = useState(false);
  const set = (patch: Partial<Form>) => setForm((f) => ({ ...f, ...patch }));
  const valid = form.alias.trim() && form.host.trim() && form.username.trim() && (form.auth === "key" || form.password || editing?.has_password);

  const save = async () => {
    setSaving(true);
    try {
      const body = { ...form, port: Number(form.port) || 22 };
      if (editing) await api(`/devices/ssh/${editing.id}`, { method: "PATCH", body });
      else await api("/devices/ssh", { method: "POST", body });
      notify(editing ? "Host saved" : "Host added");
      onSaved();
    } catch (error) {
      fail(error, "Could not save the host");
    } finally {
      setSaving(false);
    }
  };

  return (
    <DialogPopup>
      <DialogHeader>
        <DialogTitle>{editing ? `Edit ${editing.alias}` : "Add SSH host"}</DialogTitle>
      </DialogHeader>
      <DialogPanel className="flex flex-col gap-4">
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">Name</span>
          <Input onChange={(e) => set({ alias: e.target.value.toLowerCase() })} placeholder="nas, vm-dev, pi" value={form.alias} />
          <span className="text-muted-foreground text-xs">What EDITH calls it. Lowercase letters, digits, dots, dashes.</span>
        </label>
        <div className="grid grid-cols-[1fr_6rem] gap-3">
          <label className="flex flex-col gap-1.5 text-sm">
            <span className="font-medium">Host</span>
            <Input onChange={(e) => set({ host: e.target.value })} placeholder="192.168.0.20 or server.example.com" value={form.host} />
          </label>
          <label className="flex flex-col gap-1.5 text-sm">
            <span className="font-medium">Port</span>
            <Input inputMode="numeric" onChange={(e) => set({ port: e.target.value })} value={form.port} />
          </label>
        </div>
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">User</span>
          <Input autoComplete="off" onChange={(e) => set({ username: e.target.value })} placeholder="root, pi, user" value={form.username} />
        </label>
        <div className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">Sign in with</span>
          <div className="flex gap-1.5" role="group">
            <Button onClick={() => set({ auth: "key" })} size="sm" type="button" variant={form.auth === "key" ? "default" : "outline"}>EDITH’s key</Button>
            <Button onClick={() => set({ auth: "password" })} size="sm" type="button" variant={form.auth === "password" ? "default" : "outline"}>Password</Button>
          </div>
        </div>
        {form.auth === "key" && keys.length > 1 && (
          <label className="flex flex-col gap-1.5 text-sm">
            <span className="font-medium">Key</span>
            <select className="h-9 rounded-lg border bg-transparent px-2 text-sm" onChange={(e) => set({ identity_file: e.target.value === "default" ? "" : e.target.value })} value={form.identity_file || "default"}>
              {keys.map((k) => (
                <option key={k.name} value={k.name}>{k.name === "default" ? "Main key" : k.name}</option>
              ))}
            </select>
          </label>
        )}
        {form.auth === "password" && (
          <label className="flex flex-col gap-1.5 text-sm">
            <span className="font-medium">Password</span>
            <Input autoComplete="new-password" onChange={(e) => set({ password: e.target.value })} placeholder={editing?.has_password ? "Saved. Type to replace." : "Password"} type="password" value={form.password} />
            <span className="text-muted-foreground text-xs">Stored encrypted on this machine and never shown to EDITH or on screen again. A key is safer when you can use one.</span>
          </label>
        )}
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">Hop through (optional)</span>
          <Input onChange={(e) => set({ jump: e.target.value })} placeholder="another saved host, or user@bastion" value={form.jump} />
        </label>
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">Note (optional)</span>
          <Input onChange={(e) => set({ note: e.target.value })} value={form.note} />
        </label>
        <label className="flex items-start gap-2.5 text-sm">
          <Switch checked={form.auto_approve} onCheckedChange={(auto_approve) => set({ auto_approve })} />
          <span>
            Run commands here without asking
            <span className="block text-muted-foreground text-xs">Skips the approval card for this host, even in “ask first” chats. Never applies in read-only chats. Only for machines you fully trust her on.</span>
          </span>
        </label>
      </DialogPanel>
      <DialogFooter>
        <Button onClick={onClose} variant="outline">
          Cancel
        </Button>
        <Button disabled={!valid || saving} onClick={() => void save()}>
          {editing ? "Save changes" : "Add host"}
        </Button>
      </DialogFooter>
    </DialogPopup>
  );
}
