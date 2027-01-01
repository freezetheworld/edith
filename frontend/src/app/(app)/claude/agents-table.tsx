"use client";

// The Agents view: one sortable row per crew member, for scanning many at once (§15.4 last bullet).

import { ArrowDownIcon, ArrowUpIcon, ChevronsUpDownIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { StatusDot } from "@/components/kit";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatCompact, formatUsd } from "@/lib/monitor";
import type { AgentDto } from "@/lib/orchestra";
import { cn } from "@/lib/utils";
import { Orb } from "@/components/orb";

type SortKey = "agent" | "role" | "model" | "running" | "tickets" | "tools" | "tokens" | "cost" | "success";

const HEADERS: { key: SortKey; label: string; align?: "end" }[] = [
  { key: "agent", label: "Agent" },
  { key: "role", label: "Role" },
  { key: "model", label: "Model" },
  { key: "running", label: "Running" },
  { key: "tickets", label: "Tickets" },
  { key: "tools", label: "Tool calls", align: "end" },
  { key: "tokens", label: "Tokens", align: "end" },
  { key: "cost", label: "Cost", align: "end" },
  { key: "success", label: "Success", align: "end" },
];

const tools = (agent: AgentDto) => Object.values(agent.tool_calls ?? {}).reduce((sum, count) => sum + count, 0);
const tokens = (agent: AgentDto) => (agent.tokens?.prompt ?? 0) + (agent.tokens?.completion ?? 0);
const success = (agent: AgentDto) => agent.success_rate ?? -1;
const cost = (agent: AgentDto) => agent.cost_usd ?? -1;

function value(agent: AgentDto, key: SortKey): number | string {
  if (key === "agent") return agent.label;
  if (key === "role") return agent.role;
  if (key === "model") return agent.models.join(", ");
  if (key === "running") return agent.running.length;
  if (key === "tickets") return agent.tickets.done;
  if (key === "tools") return tools(agent);
  if (key === "tokens") return tokens(agent);
  if (key === "cost") return cost(agent);
  return success(agent);
}

export function AgentsTable({ agents, selected, onSelect, loading }: { agents: AgentDto[]; selected: string | null; onSelect: (agent: string) => void; loading?: boolean }) {
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "agent", dir: 1 });
  const sorted = useMemo(() => {
    return [...agents].sort((a, b) => {
      const av = value(a, sort.key);
      const bv = value(b, sort.key);
      const order = typeof av === "string" || typeof bv === "string" ? String(av).localeCompare(String(bv)) : av - bv;
      return order * sort.dir;
    });
  }, [agents, sort]);
  const flip = (key: SortKey) => setSort((current) => (current.key === key ? { key, dir: current.dir === 1 ? -1 : 1 } : { key, dir: 1 }));

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <Table className="min-w-[52rem]" variant="card">
        <TableHeader>
          <TableRow>
            {HEADERS.map((header) => {
              const active = sort.key === header.key;
              const Icon = !active ? ChevronsUpDownIcon : sort.dir === 1 ? ArrowUpIcon : ArrowDownIcon;
              return (
                <TableHead aria-sort={active ? (sort.dir === 1 ? "ascending" : "descending") : "none"} className={cn(header.align === "end" && "text-end")} key={header.key}>
                  <button
                    className={cn(
                      "inline-flex items-center gap-1 rounded-sm outline-none motion-control hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring",
                      header.align === "end" && "flex-row-reverse",
                    )}
                    onClick={() => flip(header.key)}
                    type="button"
                  >
                    {header.label}
                    <Icon className={cn("size-3", active ? "text-foreground" : "text-muted-foreground/60")} />
                  </button>
                </TableHead>
              );
            })}
          </TableRow>
        </TableHeader>
        <TableBody>
          {sorted.map((agent) => (
            <TableRow
              className={cn("cursor-pointer", selected === agent.agent && "bg-accent/60")}
              key={agent.agent}
              onClick={() => onSelect(agent.agent)}
            >
              <TableCell>
                <span className="flex items-center gap-2">
                  <Orb id={agent.agent} size={18} still />
                  <span className="font-medium">{agent.agent}</span>
                </span>
              </TableCell>
              <TableCell className="max-w-64 truncate text-muted-foreground" title={agent.role}>{agent.role}</TableCell>
              <TableCell className="max-w-48 truncate" title={agent.models.join(", ")}>
                {agent.models.length ? <code className="font-mono text-[0.7rem]">{agent.models.map((model) => model.split(" · ")[0]).join(", ")}</code> : <span className="text-muted-foreground">–</span>}
              </TableCell>
              <TableCell>
                {agent.running.length > 0 ? (
                  <span className="inline-flex items-center gap-1.5 text-xs"><StatusDot live tone="info" />{agent.running.length} running</span>
                ) : (
                  <span className="text-muted-foreground">idle</span>
                )}
              </TableCell>
              <TableCell className="whitespace-nowrap text-xs tabular-nums">
                <span className="text-success-foreground">✓{agent.tickets.done}</span>{" "}
                <span className="text-info-foreground">⟳{agent.tickets.active}</span>{" "}
                <span className={cn(agent.tickets.failed > 0 && "text-destructive-foreground")}>✗{agent.tickets.failed}</span>
              </TableCell>
              <TableCell className="text-end tabular-nums">{formatCompact(tools(agent))}</TableCell>
              <TableCell className="text-end tabular-nums">{formatCompact(tokens(agent))}</TableCell>
              <TableCell className="text-end tabular-nums">{agent.cost_usd === null ? "no price" : formatUsd(agent.cost_usd)}</TableCell>
              <TableCell className="text-end tabular-nums">{agent.success_rate === null || agent.success_rate === undefined ? "–" : `${Math.round(agent.success_rate * 100)}%`}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {sorted.length === 0 && <p className="px-3 py-6 text-center text-muted-foreground text-xs">{loading ? "Loading agents…" : "No agents have worked in this mission yet."}</p>}
    </div>
  );
}
