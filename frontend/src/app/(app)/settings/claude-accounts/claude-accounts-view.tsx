"use client";

// Settings → Claude accounts (docs/49): the claude.ai logins Claude Code runs on, which one is active, and logging one
// in from here: the server runs `claude auth login`, you open its link, sign in and paste the code the page shows.

import { CheckIcon, CopyIcon, ExternalLinkIcon, PlusIcon } from "lucide-react";
import { useState } from "react";
import { ConfirmDialog, EmptyState, StatusBadge } from "@/components/kit";
import { fail, LoadError, notify } from "@/components/studio-ui";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";

type Account = {
  name: string;
  active: boolean;
  logged_in: boolean;
  email?: string;
  plan?: string;
  expires_at?: string;
  limited_until?: string;
  limit?: string;
  login_pending?: boolean;
  error?: string;
};
type Overview = { accounts: Account[]; active: string; failover: boolean };
type Pending = { name: string; url: string };

const when = (iso?: string) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "");

export function ClaudeAccountsView() {
  const list = useApi<Overview>("/claude/accounts");
  const [pending, setPending] = useState<Pending | null>(null);
  const [code, setCode] = useState("");
  const [newName, setNewName] = useState("");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [removing, setRemoving] = useState<Account | null>(null);

  const run = async (key: string, fn: () => Promise<void>, failure: string) => {
    setBusy(key);
    try {
      await fn();
    } catch (error) {
      fail(error, failure);
    } finally {
      setBusy(null);
      list.reload();
    }
  };

  const startLogin = (name: string, mail = "") =>
    run(
      `login:${name}`,
      async () => {
        const res = await api<{ name: string; url: string }>(`/claude/accounts/${encodeURIComponent(name)}/login`, { method: "POST", body: { email: mail } });
        setPending({ name: res.name, url: res.url });
        setCode("");
        setNewName("");
        setEmail("");
      },
      "Could not start the login",
    );

  const sendCode = () =>
    pending &&
    run(
      "code",
      async () => {
        const res = await api<Account>(`/claude/accounts/${encodeURIComponent(pending.name)}/code`, { method: "POST", body: { code } });
        notify(`${res.name} is logged in${res.email ? ` as ${res.email}` : ""}`);
        setPending(null);
        setCode("");
      },
      "The login did not finish",
    );

  const cancel = () =>
    pending &&
    run(
      "cancel",
      async () => {
        await api(`/claude/accounts/${encodeURIComponent(pending.name)}/cancel`, { method: "POST" });
        setPending(null);
      },
      "Could not cancel",
    );

  const use = (a: Account) =>
    run(`use:${a.name}`, async () => {
      await api(`/claude/accounts/${encodeURIComponent(a.name)}/use`, { method: "POST" });
      notify(`Claude now runs on ${a.name}`);
    }, "Could not switch");

  const logout = (a: Account) =>
    run(`logout:${a.name}`, async () => {
      await api(`/claude/accounts/${encodeURIComponent(a.name)}/logout`, { method: "POST" });
      notify(`${a.name} logged out`);
    }, "Could not log out");

  const setFailover = (on: boolean) =>
    run("failover", async () => {
      await api("/claude/accounts/settings", { method: "PUT", body: { failover: on } });
    }, "Could not save");

  const copy = async () => {
    if (!pending) return;
    try {
      await navigator.clipboard.writeText(pending.url);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* the link is selectable below */
    }
  };

  return (
    <section className="flex flex-col gap-8">
      <div>
        <h2 className="font-heading font-semibold text-xl">Claude accounts</h2>
        <p className="max-w-xl text-muted-foreground text-sm">The claude.ai logins Claude Code runs on: EDITH’s Claude tasks, mission leads and reviews. Every new Claude session uses the active account. EDITH can do all of this for you in chat too.</p>
      </div>

      {list.data && (
        <label className="flex max-w-xl items-start gap-3 rounded-xl border bg-card p-3">
          <Switch checked={list.data.failover} disabled={busy === "failover"} onCheckedChange={(on) => void setFailover(on)} />
          <span className="flex flex-col gap-0.5">
            <span className="font-medium text-sm">Switch accounts on a usage limit</span>
            <span className="text-muted-foreground text-xs">When the active account hits its 5-hour or weekly limit, Claude moves to the next logged-in account and runs the task again there. The limited account is used again after it resets.</span>
          </span>
        </label>
      )}

      {pending && (
        <div className="flex max-w-2xl flex-col gap-3 rounded-xl border border-primary/40 bg-card p-4" role="status">
          <span className="font-medium text-sm">Log in {pending.name}</span>
          <ol className="flex list-decimal flex-col gap-2 ps-5 text-sm">
            <li>
              Open this link, then sign in to the Claude account you want as <b>{pending.name}</b>.
              <div className="mt-1.5 flex gap-2">
                <input aria-label="Login link" className="min-w-0 flex-1 rounded-md border bg-background px-2 py-1.5 font-mono text-xs" onFocus={(e) => e.currentTarget.select()} readOnly value={pending.url} />
                <Button onClick={() => void copy()} size="sm" variant="outline">
                  {copied ? <CheckIcon /> : <CopyIcon />} {copied ? "Copied" : "Copy"}
                </Button>
                <Button render={<a href={pending.url} rel="noreferrer" target="_blank" />} size="sm">
                  <ExternalLinkIcon /> Open
                </Button>
              </div>
            </li>
            <li>
              Paste the code the page shows (it has a # in the middle).
              <form
                className="mt-1.5 flex gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (code.trim()) void sendCode();
                }}
              >
                <Input aria-label="Login code" autoComplete="off" onChange={(e) => setCode(e.target.value)} placeholder="Code from the page" size="sm" spellCheck={false} value={code} />
                <Button disabled={!code.trim() || busy === "code"} size="sm" type="submit">
                  {busy === "code" ? "Logging in…" : "Log in"}
                </Button>
                <Button disabled={busy === "code"} onClick={() => void cancel()} size="sm" type="button" variant="ghost">
                  Cancel
                </Button>
              </form>
            </li>
          </ol>
          <span className="text-muted-foreground text-xs">The link works for 15 minutes and each code works once.</span>
        </div>
      )}

      <div className="flex flex-col gap-3">
        {list.error && <LoadError message={list.error} onRetry={list.reload} title="Claude accounts unavailable" />}
        {list.loading && <Skeleton className="h-24" />}
        {list.data?.accounts.length === 0 && <EmptyState description="Claude Code is not set up on this server yet." title="No accounts" />}
        <ul className="flex flex-col divide-y rounded-xl border bg-card">
          {list.data?.accounts.map((a) => (
            <li className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3" key={a.name}>
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="flex flex-wrap items-center gap-2 font-medium text-sm">
                  {a.name}
                  {a.active && <StatusBadge label="Active" size="sm" tone="info" />}
                  <StatusBadge label={a.logged_in ? "Logged in" : "Not logged in"} size="sm" tone={a.logged_in ? "success" : "neutral"} />
                  {a.limited_until && <StatusBadge hint={a.limit} label={`Limited until ${when(a.limited_until)}`} size="sm" tone="warning" />}
                  {a.login_pending && !pending && <StatusBadge label="Login waiting for its code" size="sm" tone="neutral" />}
                </span>
                <span className="truncate text-muted-foreground text-xs">
                  {[a.email, a.plan && `plan ${a.plan}`, a.expires_at && `login until ${when(a.expires_at)}`, a.error].filter(Boolean).join(" · ") || (a.name === "default" ? "Claude Code’s own login on this server" : "")}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {!a.active && (
                  <Button disabled={busy !== null} onClick={() => void use(a)} size="sm" variant="outline">
                    Use
                  </Button>
                )}
                <Button disabled={busy !== null} onClick={() => void startLogin(a.name)} size="sm" variant={a.logged_in ? "ghost" : "outline"}>
                  {busy === `login:${a.name}` ? "Starting…" : a.logged_in ? "Log in again" : "Log in"}
                </Button>
                {a.logged_in && (
                  <Button disabled={busy !== null} onClick={() => void logout(a)} size="sm" variant="ghost">
                    Log out
                  </Button>
                )}
                {a.name !== "default" && !a.active && (
                  <Button disabled={busy !== null} onClick={() => setRemoving(a)} size="sm" variant="ghost">
                    Remove
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>

        <form
          className="flex max-w-xl flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (newName.trim()) void startLogin(newName.trim(), email.trim());
          }}
        >
          <Input aria-label="New account name" className="w-40" onChange={(e) => setNewName(e.target.value.toLowerCase())} placeholder="Name: work, personal…" size="sm" value={newName} />
          <Input aria-label="Email (optional)" className="w-56" onChange={(e) => setEmail(e.target.value)} placeholder="Email (optional)" size="sm" type="email" value={email} />
          <Button disabled={!newName.trim() || busy !== null} size="sm" type="submit">
            <PlusIcon /> Add account
          </Button>
        </form>
      </div>

      <ConfirmDialog
        confirmLabel="Remove account"
        description="Logs it out on this server and deletes its folder, including its Claude sessions. The claude.ai account itself is untouched."
        destructive
        facts={removing ? [{ label: "Account", value: `${removing.name}${removing.email ? ` (${removing.email})` : ""}` }] : undefined}
        onConfirm={async () => {
          if (!removing) return;
          await api(`/claude/accounts/${encodeURIComponent(removing.name)}`, { method: "DELETE" });
          notify(`${removing.name} removed`);
          list.reload();
        }}
        onOpenChange={(open) => !open && setRemoving(null)}
        open={removing !== null}
        title="Remove Claude account"
      />
    </section>
  );
}
