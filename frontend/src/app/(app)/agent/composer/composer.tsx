"use client";

// The message box. One rounded surface: the text grows as you type, and everything you might change sits inside it as small
// chips (model, how much the agent may do), with attach and send at the edge. A soft blue lift on focus, and a light that
// circles the edge while the agent works (styles/composer.css; the moving parts follow the Motion setting).

import { ArrowUpIcon, CommandIcon, EyeIcon, PaperclipIcon, ShieldCheckIcon, SquareIcon, ZapIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Menu, MenuPopup, MenuRadioGroup, MenuRadioItem, MenuTrigger } from "@/components/ui/menu";
import type { ProviderChoice } from "@/components/provider-select";
import { filterCommands } from "@/lib/commands";
import { CrewPicker } from "./crew-picker";
import { ContextMeter } from "./context-meter";
import { ModelPicker } from "./model-picker";
import { ReasoningPicker } from "./reasoning-picker";
import { AUTONOMY, type Autonomy, type ChatContext, type CrewSize, type Lane, type Reasoning, type SlashCommand } from "@/lib/agent";
import type { ModelInfo } from "@/lib/providers";
import { cn } from "@/lib/utils";

const AUTONOMY_ICON = { read_only: EyeIcon, ask: ShieldCheckIcon, yolo: ZapIcon } as const;

type Props = {
  value: string;
  onChange: (value: string) => void;
  onSend: (lane?: Lane) => void;
  onStop: () => void;
  onAttach: (files: File[]) => void;
  running: boolean;
  sending: boolean;
  placeholder: string;
  commands: SlashCommand[];
  crew?: { name: string; emoji: string; role: string }[]; // agents working right now, addressable with @name
  provider: ProviderChoice;
  answering?: { provider: string; model: string; running: boolean; trains?: boolean };
  onProvider: (next: ProviderChoice) => void;
  autonomy: Autonomy;
  onAutonomy: (next: Autonomy) => void;
  crewSize: CrewSize;
  onCrewSize: (next: CrewSize) => void;
  reasoning: Reasoning;
  onReasoning: (next: Reasoning) => void;
  modelInfo: ModelInfo | null;
  context: ChatContext | null | undefined;
  sessionId?: number;
  modelPickerOpen: boolean;
  onModelPickerOpenChange: (open: boolean) => void;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
};

export function Composer({ value, onChange, onSend, onStop, onAttach, running, sending, placeholder, commands, crew = [], provider, answering, onProvider, autonomy, onAutonomy, crewSize, onCrewSize, reasoning, onReasoning, modelInfo, context, sessionId, modelPickerOpen, onModelPickerOpenChange, inputRef }: Props) {
  const [menuIndex, setMenuIndex] = useState(0);
  const [menuHidden, setMenuHidden] = useState(false);
  const [sent, setSent] = useState(0); // bumps on every send: replays the arrow's fly-off
  const ready = Boolean(value.trim()) && !sending;
  const send = (lane?: Lane) => {
    if (ready) setSent((n) => n + 1);
    onSend(lane);
  };
  const file = useRef<HTMLInputElement>(null);

  // The box grows with what you write, up to about eight lines, then scrolls.
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 208)}px`;
  }, [value, inputRef]);

  const typed = /^\/([a-z-]*)$/.exec(value);
  const mention = running ? /^@([\w-]*)$/.exec(value) : null;
  const suggestions: { name: string; usage: string; description: string; group?: string; action?: string; prefix: string }[] = typed
    ? filterCommands(commands, typed[1] ?? "").map((c) => ({ ...c, prefix: "/" }))
    : mention
      ? [...crew.map((m) => ({ name: m.name, usage: `@${m.name}`, description: `Tell ${m.name} directly: ${m.role}`, prefix: "@" })), ...(crew.length > 1 ? [{ name: "crew", usage: "👥 @crew", description: "Tell everyone working right now", prefix: "@" }] : [])].filter((s) => s.name.toLowerCase().startsWith(mention[1]!.toLowerCase()))
      : [];
  const menuOpen = suggestions.length > 0 && !menuHidden;
  const noMatches = Boolean(typed) && suggestions.length === 0 && !menuHidden;
  const pick = suggestions[Math.min(menuIndex, suggestions.length - 1)];
  const complete = (name: string, prefix = "/") => {
    onChange(`${prefix}${name} `);
    setMenuIndex(0);
    setMenuHidden(false);
    inputRef.current?.focus();
  };
  /** A command that opens an existing popup (the provider/model picker) rather than sending text. */
  const select = (command: { name: string; prefix: string; action?: string }) => {
    if (command.action === "model_picker") {
      onChange("");
      setMenuIndex(0);
      setMenuHidden(false);
      onModelPickerOpenChange(true);
      return;
    }
    complete(command.name, command.prefix);
  };

  return (
    <div className="@container relative min-w-0">
      {menuOpen && (
        <div className="composer-menu absolute inset-x-3 bottom-full z-30 mb-2 overflow-hidden rounded-xl bg-popover text-sm shadow-lg ring-1 ring-border">
          <ul aria-label="Commands" className="flex max-h-64 flex-col overflow-y-auto p-1" role="listbox">
            {suggestions.map((command, i) => (
              <li key={`${command.prefix}${command.name}`} role="presentation">
                {command.group && (i === 0 || suggestions[i - 1]!.group !== command.group) && (
                  <span className="block px-3 pt-2 pb-1 font-medium text-muted-foreground text-xs">{command.group}</span>
                )}
                <button className="composer-menu-item flex w-full flex-col rounded-lg px-3 py-1.5 text-start outline-none" onClick={() => select(command)} onMouseMove={() => setMenuIndex(i)} role="option" aria-selected={i === menuIndex} type="button">
                  <span className="font-medium">{command.usage}</span>
                  <span className="text-muted-foreground text-xs">{command.description}</span>
                </button>
              </li>
            ))}
          </ul>
          <div className="border-t px-3 py-1.5 text-muted-foreground text-xs">↑↓ choose · Tab completes · Esc closes</div>
        </div>
      )}
      {noMatches && (
        <div className="composer-menu absolute inset-x-3 bottom-full z-30 mb-2 rounded-xl bg-popover px-3 py-2 text-muted-foreground text-xs shadow-lg ring-1 ring-border">
          No command matches “/{typed?.[1] ?? ""}”. Type /help to see them all.
        </div>
      )}

      <form
        className="composer-shell flex flex-col gap-2 rounded-[1.25rem] px-3.5 pt-3.5 pb-2.5"
        data-running={running || undefined}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          const files = [...e.dataTransfer.files];
          if (files.length) {
            e.preventDefault();
            onAttach(files);
          }
        }}
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
      >
        <textarea
          aria-label="Message the agent"
          className="composer-input max-h-64 min-h-16 w-full resize-none bg-transparent px-1 text-base leading-relaxed outline-none placeholder:text-muted-foreground/70 sm:text-sm"
          onChange={(e) => {
            onChange(e.target.value);
            setMenuIndex(0);
            setMenuHidden(false);
          }}
          onKeyDown={(event) => {
            if (event.key === "Escape" && (menuOpen || noMatches)) {
              event.preventDefault();
              setMenuHidden(true);
              return;
            }
            if (menuOpen && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
              event.preventDefault();
              setMenuIndex((i) => (event.key === "ArrowDown" ? Math.min(i + 1, suggestions.length - 1) : Math.max(i - 1, 0)));
              return;
            }
            if (menuOpen && pick && (event.key === "Tab" || (event.key === "Enter" && value !== `${pick.prefix}${pick.name}`))) {
              event.preventDefault();
              select(pick);
              return;
            }
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              // While she works: Enter adds it at her next step, Alt+Enter after she finishes, Ctrl/Cmd+Enter cuts in right now.
              send(event.altKey ? "queue" : event.ctrlKey || event.metaKey ? "redirect" : undefined);
            }
          }}
          placeholder={placeholder}
          ref={inputRef}
          rows={1}
          value={value}
        />

        <div className="flex min-w-0 flex-wrap items-center gap-x-1 gap-y-1">
          <input accept=".md,.txt,.csv,.json,.log,text/*" className="hidden" multiple onChange={(e) => { onAttach([...(e.target.files ?? [])]); e.target.value = ""; }} ref={file} type="file" />
          <Button aria-label="Attach text files" onClick={() => file.current?.click()} size="icon-sm" type="button" variant="ghost" className="composer-tool rounded-full text-muted-foreground hover:text-foreground">
            <PaperclipIcon />
          </Button>
          <Button aria-label="Commands" onClick={() => { if (!value.trim()) onChange("/"); inputRef.current?.focus(); }} size="icon-sm" title="Commands (/)" type="button" variant="ghost" className="composer-tool rounded-full text-muted-foreground hover:text-foreground">
            <CommandIcon />
          </Button>
          <span aria-hidden="true" className="mx-1 h-4 w-px bg-border" />
          <ModelPicker answering={answering} chip={chip} onChange={onProvider} onOpenChange={onModelPickerOpenChange} open={modelPickerOpen} sessionId={sessionId} value={provider} />
          <ReasoningPicker chip={chip} info={modelInfo} onChange={onReasoning} value={reasoning} />
          <AutonomyChip onChange={onAutonomy} value={autonomy} />
          <CrewPicker chip={chip} onChange={onCrewSize} value={crewSize} />
          <ContextMeter chip={chip} context={context} info={modelInfo} />
          {running && (
            <Button aria-label="Stop" className={cn("composer-tool shrink-0 rounded-full", !value.trim() && "ms-auto")} onClick={onStop} size="icon" type="button" variant="outline">
              <SquareIcon className="fill-current" />
            </Button>
          )}
          {running && !value.trim() ? null : (
            <Button aria-label="Send" className="composer-send hover-nudge ms-auto shrink-0 rounded-full disabled:opacity-100" data-ready={ready} data-sent={sent > 0 || undefined} disabled={!ready} key={sent} size="icon" type="submit">
              <ArrowUpIcon className="nudge" />
            </Button>
          )}
        </div>
      </form>
    </div>
  );
}

const chip = "composer-tool flex h-7 min-w-0 max-w-[11rem] items-center gap-1.5 rounded-full px-2.5 text-muted-foreground text-xs outline-none hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring data-popup-open:bg-accent data-popup-open:text-foreground";

/** How much the agent may do on its own, as a chip with the choice explained in the menu. */
function AutonomyChip({ value, onChange }: { value: Autonomy; onChange: (next: Autonomy) => void }) {
  const current = AUTONOMY.find((a) => a.value === value)!;
  const Icon = AUTONOMY_ICON[value];
  return (
    <Menu>
      <MenuTrigger aria-label={`Autonomy: ${current.label}`} className={cn(chip, "shrink-0")} title={`Autonomy: ${current.label}`}>
        <Icon className="size-3.5" />
        <span className="hidden truncate @lg:inline">{current.label}</span>
      </MenuTrigger>
      <MenuPopup align="start" className="w-72" side="top">
        <MenuRadioGroup onValueChange={(v) => onChange(v as Autonomy)} value={value}>
          {AUTONOMY.map((a) => {
            const ItemIcon = AUTONOMY_ICON[a.value];
            return (
              <MenuRadioItem closeOnClick key={a.value} value={a.value}>
                <span className="flex flex-col">
                  <span className="flex items-center gap-1.5 font-medium"><ItemIcon className="size-3.5" /> {a.label}</span>
                  <span className="text-muted-foreground text-xs">{a.hint}</span>
                </span>
              </MenuRadioItem>
            );
          })}
        </MenuRadioGroup>
      </MenuPopup>
    </Menu>
  );
}



