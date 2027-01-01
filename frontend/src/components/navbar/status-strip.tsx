"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ZapIcon } from "lucide-react";
import { ProviderLogo } from "@/components/provider-logo";
import { StatusDot } from "@/components/kit";
import { Tooltip, TooltipPopup, TooltipTrigger } from "@/components/ui/tooltip";
import { useActiveChatId, useLiveUpdates, useRoute, useSessions } from "@/components/agent-events";
import { useApi } from "@/hooks/use-api";
import { useProviders } from "@/hooks/use-providers";
import type { SpeedData } from "@/lib/providers";

function Chip({ href, tip, children }: { href: string; tip: string; children: React.ReactNode }) {
  return (
    <Tooltip>
      <TooltipTrigger render={<Link className="flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-muted-foreground text-xs outline-none motion-control hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring" href={href} />}>{children}</TooltipTrigger>
      <TooltipPopup>{tip}</TooltipPopup>
    </Tooltip>
  );
}

/** What is running right now: the backend, the agent, and the model this screen would use.
 *
 * One rule, everywhere: a chat with `provider_id` set is pinned to that provider/model; without it the chat is on Auto,
 * and the next message goes to the first provider in `/providers/speed` (the same plan a model call uses). The global
 * default provider is only the fallback for a new chat, so it is labelled Default and never passed off as the answer.
 */
export function StatusStrip() {
  const health = useApi<{ status: string }>("/health", { pollMs: 30_000, poll: () => true });
  const sessions = useSessions();
  const activeChatId = useActiveChatId();
  const { revision } = useLiveUpdates();
  const providers = useProviders();
  const pathname = usePathname();
  const [hash, setHash] = useState("");

  useEffect(() => {
    const read = () => setHash(window.location.hash);
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);

  const hashId = Number(/^#chat-(\d+)/.exec(hash)?.[1] ?? 0) || null;
  const chatId = pathname.startsWith("/agent") ? activeChatId ?? hashId : null;
  const chat = chatId ? sessions.find((s) => s.id === chatId) : undefined;
  // The routing plan changes when calls finish: reload on the live revision, with a slow poll as the safety net.
  const speed = useApi<SpeedData>(`/providers/speed${chatId ? `?session_id=${chatId}` : ""}`, { pollMs: 60_000, live: revision });
  const fallback = providers.data?.find((p) => p.is_default) ?? providers.data?.[0];
  const pinned = chat?.provider_id ? providers.data?.find((p) => p.id === chat.provider_id) : undefined;
  const firstId = speed.data?.order?.[0];
  const next = firstId != null ? providers.data?.find((p) => p.id === firstId) : fallback;
  const live = useRoute(chatId);
  const answering = chat?.status === "running" && live?.provider ? live.provider : "";

  const up = health.data?.status === "ok";
  const label = pinned ? pinned.name : chat ? `Auto · ${answering || next?.name || "routing"}` : fallback ? `Default · ${fallback.name}` : "";
  const tip = pinned
    ? `This chat is pinned to ${pinned.name}${chat?.model || pinned.default_model ? ` · ${chat?.model || pinned.default_model}` : ""}`
    : chat
      ? answering
        ? `Answering now on ${answering}${live?.model ? ` · ${live.model}` : ""}. Auto moves to another provider if this one fails.`
        : next
          ? `Auto: the next message goes to ${next.name}${next.default_model ? ` · ${next.default_model}` : ""}. Choose a model in the composer to pin this chat.`
          : "Auto: no provider is ready right now."
      : fallback
        ? `New chats start on ${fallback.name}; Auto may send a message to a faster provider.`
        : "No provider is set up yet.";

  return (
    <div className="hidden items-center gap-2 lg:flex">
      <Chip href="/" tip={up ? "Backend is running" : health.error ? "Backend is not reachable. Run make dev." : "Checking the backend"}>
        <StatusDot tone={up ? "success" : health.error ? "danger" : "neutral"} />
        {up ? "Backend" : health.error ? "Offline" : "…"}
      </Chip>
      {label && (
        <Chip href="/settings/ai-providers" tip={tip}>
          {pinned ? <ProviderLogo baseUrl={pinned.base_url} className="size-3.5 shrink-0" /> : chat ? <ZapIcon className="size-3.5 shrink-0 text-brand" /> : fallback ? <ProviderLogo baseUrl={fallback.base_url} className="size-3.5 shrink-0" /> : null}
          <span className="max-w-44 truncate">{label}</span>
        </Chip>
      )}
    </div>
  );
}
