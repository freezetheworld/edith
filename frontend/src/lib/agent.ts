import type { StatusMeta } from "@/lib/status";

export type SessionStatus = "idle" | "running" | "waiting" | "error";
export type Autonomy = "read_only" | "ask" | "yolo";
/** How much the model should think before answering, when the provider lets us choose. "" = the model's default. */
export type Reasoning = "" | "on" | "off" | "low" | "medium" | "high";
/** How many specialist agents one request may start at once (the chat's crew size). */
export type CrewSize = 2 | 4 | 6 | 8;

/** A mode as the chat carries it: the summary, not the full editable config. */
export type ModeSummary = { id: number; slug: string; name: string; emoji: string; autonomy_ceiling: Autonomy; crew_max: CrewSize; is_builtin: boolean };

/** A full agent mode, as the modes API returns it. */
export type AgentMode = {
  id: number;
  slug: string;
  name: string;
  emoji: string;
  description: string;
  instructions: string;
  profile_id: string;
  packs_start: string[];
  packs_allowed: string[];
  core_tools: string[];
  disabled_tools: string[];
  tier: "paid" | "free" | "any";
  autonomy_default: Autonomy;
  autonomy_ceiling: Autonomy;
  reasoning_default: Reasoning;
  provider_id: number | null;
  model: string;
  crew_default: CrewSize;
  crew_max: CrewSize;
  max_steps: number;
  temperature: number | null;
  is_builtin: boolean;
  is_default: boolean;
  version: number;
  tools_count: number;
  created_at: string;
  updated_at: string;
};

export type AgentSession = {
  id: number;
  title: string;
  profile: string;
  mode_id: number | null;
  /** Let a new task switch this chat to a matching custom mode (rules only, no model call). */
  auto_mode: boolean;
  mode: ModeSummary | null;
  provider_id: number | null;
  model: string;
  autonomy: Autonomy;
  crew_size: CrewSize;
  reasoning: Reasoning;
  status: SessionStatus;
  goal: string;
  goal_state: "" | "active" | "paused" | "blocked" | "done";
  goal_cycles: number;
  goal_max_cycles: number;
  plan: { text: string; done: boolean }[];
  pinned: boolean;
  /** Reached its billable token ceiling: readable, with a handoff, but no new messages. */
  sealed: boolean;
  project_id: number | null;
  /** The chat that delegated this one: set for a specialist agent's chat. */
  parent_id: number | null;
  /** The scheduled job that started this chat: a run, kept out of the chat list and shown in the navbar calendar (docs/41). */
  job_id: number | null;
  title_set: boolean;
  /** The steps one turn of this chat may take: what the runner enforces, cheap-mode halving included. */
  max_steps?: number;
  /** Tool calls that cost no step in the backend either (bookkeeping rounds); the step meter skips them. */
  bookkeeping?: string[];
  created_at: string;
  updated_at: string;
};

/** One specialist agent a chat started with delegate (its crew), as the crew card shows it. */
export type CrewMember = {
  id: number;
  agent: string;
  emoji: string;
  label: string;
  role: string;
  task: string;
  status: SessionStatus;
  autonomy: Autonomy;
  steps: number;
  last_action: string;
  recent: string[];
  max_steps: number;
  max_seconds: number;
  answer: string;
  providers: string[];
  model_calls: number;
  needs_you: boolean;
  started: string;
  updated: string;
};

/** One agent on the roster (built in or the owner's), as the Agents panel's empty state lists it. */
export type RosterAgent = { name: string; emoji: string; label: string; role: string; voice: string; tier: "paid" | "free" | "any"; autonomy: Autonomy; tools: number; max_steps: number; max_seconds: number; source: string };

export type Project = { id: number; name: string; instructions: string; created_at: string };

/** One web page or search result EDITH used, numbered per chat: the [n] it cites. */
export type Source = {
  n: number;
  url: string;
  title: string;
  domain: string;
  snippet?: string;
  kind: "result" | "page";
  status: "found" | "reading" | "read" | "failed";
  via?: string; // how a page was read: direct | render | archive | reader
  engines?: string[]; // which search engines returned it
  chars?: number;
  date?: string;
  byline?: string;
  site?: string;
  error?: string;
};
/** What the agent is doing on the web right now, and every source it has found this turn. */
export type WebActivity = { label: string; active: boolean; sources: Record<number, Source> };

/** Which provider and model really produced a reply (and which ones were tried and skipped first). */
export type Via = { provider_id: number; provider: string; model: string; trains?: boolean; trains_note?: string; fell_back?: { provider: string; kind: string }[]; /** set on messages that came from a channel, not the composer: {"channel": "whatsapp", "from": label} */ channel?: string; from?: string };
/** What the router is doing right now for a running chat. */
export type LiveRoute = { phase: "start" | "fallback"; provider_id?: number; provider: string; model: string; trains?: boolean; trains_note?: string; fell_back: { provider: string; kind: string }[]; failed?: { provider: string; kind: string } };

/** When a message sent mid-turn reaches the agent: at its next step, right now (cutting the step), or after it finishes. */
export type Lane = "steer" | "redirect" | "queue";

export type AgentMessage = {
  id: number;
  kind: "user" | "assistant" | "tool" | "approval" | "notice" | "error";
  content: string;
  data: { tab?: string; display?: string; auto?: boolean; streaming?: boolean; args?: Record<string, unknown>; preview?: string; ms?: number; name?: string; status?: "ok" | "denied" | "error"; ok?: boolean; state?: "pending" | "approved" | "declined" | "delivered" | "withdrawn" | "routed"; lane?: Lane; frame?: Lane | null; waited?: number; during?: string; to?: string; to_chats?: number[]; asks?: boolean; tool_calls?: unknown[]; handoff?: boolean; via?: Via; sources?: Source[]; diff?: string; injection?: { rule: string; severity: string; excerpt: string }[]; source?: string; quick?: boolean; path?: string };
  created_at: string;
};

/** A group of tools with its usage notes, shown to the model as one line until it unlocks it. */
export type AgentPack = { name: string; summary: string; source: "builtin" | "vault" | "skill" | "mcp"; tools: string[]; scripts: string[]; available: boolean; open_in: string[]; profiles: string[] };

/** One model call a chat made: which provider and model answered, how many tokens, how long it took. */
export type AgentCall = { id: number; session_id?: number; at: string; provider: string; model: string; prompt_tokens: number; cached_prompt_tokens: number; completion_tokens: number; latency_ms: number; estimated: boolean; /** priced by the backend at the time of the call (peak or off-peak); null = not priced */ cost_usd?: number | null };
/** One model that answered in this chat, measured against its own window (newest first). */
export type ContextModel = {
  provider_id: number;
  provider: string;
  model: string;
  context_window: number;
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  peak_prompt_tokens: number;
  last_prompt_tokens: number;
  last_cached_prompt_tokens: number;
  last_at: string;
};
/** The chat's real auto-summary point (smallest usable window for Auto, capped by the context setting) and its models. */
export type ChatContext = { summary_at: number; models: ContextModel[] };
export type AgentActivity = { calls: AgentCall[]; context?: ChatContext; totals: { calls: number; prompt_tokens: number; completion_tokens: number; latency_ms: number } };

export type AgentSessionDetail = AgentSession & { messages: AgentMessage[]; has_more: boolean };

export const SESSION_STATUS: Record<SessionStatus, StatusMeta> = {
  idle: { label: "Idle", tone: "neutral" },
  running: { label: "Working", tone: "info" },
  waiting: { label: "Waiting for you", tone: "warning", hint: "The agent needs an answer or an approval from you." },
  error: { label: "Error", tone: "danger" },
};

export const AUTONOMY: { value: Autonomy; label: string; hint: string }[] = [
  { value: "read_only", label: "Read only", hint: "Reads and navigates. Never sends, connects, posts or applies." },
  { value: "ask", label: "Ask first", hint: "Asks you before anything that affects other people." },
  { value: "yolo", label: "YOLO", hint: "No approvals at all: it just does it, shell included." },
];

/** The crew sizes the composer offers, each named so the trade is obvious at a glance. */
export const CREW_MODES: { value: CrewSize; name: string; hint: string }[] = [
  { value: 2, name: "Pair", hint: "Two agents: the quickest, cheapest way to split a job." },
  { value: 4, name: "Squad", hint: "Four agents: the default, enough for most work." },
  { value: 6, name: "Crew", hint: "Six agents: bigger jobs that split into many parts." },
  { value: 8, name: "Swarm", hint: "Eight agents: the whole bench, hardest on tokens and providers." },
];

export const crewMode = (size: number) => CREW_MODES.find((m) => m.value === size) ?? CREW_MODES[1]!;

/** The thinking controls offered by models that only switch reasoning on or off (Z.ai's GLM 5.x, for example). */
export const REASONING_TOGGLE: { value: Reasoning; label: string; hint: string }[] = [
  { value: "", label: "Auto", hint: "Leave it to the model (GLM thinks by default)." },
  { value: "on", label: "On", hint: "Think before answering: slower, deeper." },
  { value: "off", label: "Off", hint: "Answer immediately: fastest, least deep." },
];

/** The thinking levels offered by models that take an effort (OpenAI-style reasoning_effort). */
export const REASONING_EFFORT: { value: Reasoning; label: string; hint: string }[] = [
  { value: "", label: "Auto", hint: "Use the provider's own default effort." },
  { value: "low", label: "Low", hint: "A little thinking: quick answers." },
  { value: "medium", label: "Medium", hint: "A balanced amount of thinking." },
  { value: "high", label: "High", hint: "Deep thinking for hard tasks." },
];

export const reasoningLabel = (value: string) => (value ? value[0]!.toUpperCase() + value.slice(1) : "Auto");

export type SlashCommand = {
  name: string;
  usage: string;
  description: string;
  group?: string;
  /** May run while the agent is working: read-only views and side notes. */
  running?: boolean;
  /** Other names that resolve to this command, e.g. steer for btw. */
  aliases?: string[];
  /** A client-side action, e.g. model_picker: open the existing provider/model popup instead of sending. */
  action?: string;
};

export const GOAL_STATE: Record<string, StatusMeta> = {
  active: { label: "Goal active", tone: "info" },
  paused: { label: "Goal paused", tone: "neutral" },
  blocked: { label: "Goal blocked", tone: "warning" },
  done: { label: "Goal done", tone: "success" },
};

/** One tap-to-fill example: an emoji, a short line shown on the pill, and the full prompt that fills the composer. */
export type Starter = { emoji: string; label: string; prompt: string };
/** A row of starters on one theme of a life. The empty chat shows them as strips of pills. */
export type StarterRow = { id: string; emoji: string; label: string; hint: string; pills: Starter[] };

export const STARTER_ROWS: StarterRow[] = [
  {
    id: "wealth",
    emoji: "💰",
    label: "Get rich",
    hint: "real wealth, not fantasy",
    pills: [
      { emoji: "🏦", label: "Plan my path to financial freedom", prompt: "/goal Design my path to financial freedom. Interview me with 10 sharp questions about my income, skills, fears and risk appetite, then write a 5-year plan with yearly milestones to notes/wealth-plan.md." },
      { emoji: "🔍", label: "25 businesses I could start in an hour a day", prompt: "Find 25 business ideas that fit my skills and one hour a day, rank them by speed to the first $1,000, and draft a 7-day launch plan for the winner." },
      { emoji: "🕳️", label: "Find the 5 leaks draining my money", prompt: "Audit my money like a forensic accountant: ask what comes in and goes out, hunt the 5 biggest leaks, and set a weekly Sunday review so it never drifts again." },
      { emoji: "📚", label: "Turn the wisdom of the richest into 10 rules", prompt: "Read the best ideas on building wealth from the greatest investors and founders, then turn them into 10 rules I can test on my own money this month." },
    ],
  },
  {
    id: "success",
    emoji: "🚀",
    label: "Become unstoppable",
    hint: "career, craft, momentum",
    pills: [
      { emoji: "🎯", label: "Make me undeniable in my field", prompt: "/goal Make me undeniable in my field. Find out what the top 1% do differently, compare it with my daily habits, and build a 90-day plan to close the gap." },
      { emoji: "🤝", label: "The 50 people who would change my career", prompt: "Research the 50 people I should know to change my career, find how to reach each one, and write the first message for the top 10." },
      { emoji: "⏳", label: "Build my perfect deep-work day", prompt: "Design my ideal deep-work day, then schedule it: protect 4 hours, kill what steals them, and ask me every evening how it went." },
      { emoji: "🏆", label: "Define success for me, not for society", prompt: "Interview me about what success actually means to me, not to society, and write it down as a one-page definition I can't hide from." },
    ],
  },
  {
    id: "body",
    emoji: "💪",
    label: "Forge the body",
    hint: "strong, lean, rested",
    pills: [
      { emoji: "🔥", label: "Build a body I'm proud of in 12 weeks", prompt: "/goal Build me a body I'm proud of in 12 weeks. Ask about my gym, schedule, injuries and food, then write the full training and meal plan and check in with me every morning." },
      { emoji: "😴", label: "Fix my sleep in 14 days", prompt: "Fix my sleep first: ask about my nights, find what's wrecking them, and build a wind-down routine for the next 14 days." },
      { emoji: "🥩", label: "Lose fat, keep every ounce of muscle", prompt: "Give me the cheat sheet to lose fat without losing muscle: calories, protein, lifting, steps. Evidence only, one page." },
      { emoji: "🧊", label: "A 20-minute ritual of cold, sun and breath", prompt: "Design a daily 20-minute routine of cold, sun, mobility and breath that I will actually keep doing, and remind me at 7am." },
    ],
  },
  {
    id: "free",
    emoji: "🚭",
    label: "Break free",
    hint: "smoking and every other chain",
    pills: [
      { emoji: "⛓️", label: "Quit smoking for good in 30 days", prompt: "/goal Help me quit smoking for good. Map my triggers, build a 30-day plan, and check in on my cravings every day until I stop thinking about it." },
      { emoji: "🆘", label: "I want a cigarette right now. Help.", prompt: "I want a cigarette right now. Talk me through the next 10 minutes, one minute at a time." },
      { emoji: "🧮", label: "What smoking cost me, what quitting gives back", prompt: "Calculate what smoking has cost me in money, years and breath, and what quitting gives back. Save it in memory as my reason." },
      { emoji: "🔬", label: "What science says really works to quit", prompt: "Find what the science really says works for quitting (nicotine replacement, cytisine, CBT) and build my protocol, with what to ask my doctor." },
    ],
  },
  {
    id: "mind",
    emoji: "🧠",
    label: "Get smarter",
    hint: "learn anything, think clearly",
    pills: [
      { emoji: "🧬", label: "Make me measurably smarter in 90 days", prompt: "/goal Make me measurably smarter in 90 days. Build a reading, thinking and writing routine, teach me the best mental models, and test me every week." },
      { emoji: "📖", label: "Teach me any skill in 30 days", prompt: "Teach me any skill in 30 days. I name it; you build the syllabus, give me 45 minutes of lessons a day, and quiz me each morning." },
      { emoji: "🏛️", label: "Be my Socratic tutor, don't go easy", prompt: "Be my Socratic tutor: pick the hardest idea in a field I care about and refuse to explain it until I've tried to reason it out." },
      { emoji: "⚔️", label: "Argue against my strongest belief", prompt: "Argue against my strongest belief as well as its smartest critic would, then help me update it honestly." },
    ],
  },
  {
    id: "love",
    emoji: "❤️",
    label: "Love",
    hint: "be loved, be loving",
    pills: [
      { emoji: "💞", label: "Help me become someone I'd fall in love with", prompt: "Help me become someone I would fall in love with. Ask me honest questions about my habits, fears and values, then build a plan for who I want to be." },
      { emoji: "🕊️", label: "What couples happy for 40 years really do", prompt: "Research what couples who stay happy for 40 years actually do, and turn it into 10 habits I can start this week." },
      { emoji: "✉️", label: "Write the letter I never managed to say", prompt: "Interview me, then write the letter to someone I love that I have never managed to say out loud." },
      { emoji: "🌹", label: "An unforgettable surprise for my partner", prompt: "Plan an unforgettable surprise for my partner. Ask me about them first, then handle the details." },
    ],
  },
  {
    id: "live",
    emoji: "🌅",
    label: "Live fully",
    hint: "meaning, direction, now",
    pills: [
      { emoji: "⚰️", label: "Write my eulogy, then help me live it", prompt: "Write my eulogy the way I want it told, then work backwards into the life I need to live and the first three moves this week." },
      { emoji: "🌄", label: "Describe my perfect Tuesday in five years", prompt: "Describe my perfect Tuesday five years from now in painful detail, then tell me what to change by this Friday to start becoming that person." },
      { emoji: "📊", label: "Audit my life: 10 areas, one lever", prompt: "Run a life audit: have me rate 10 areas from 1 to 10, find the one lever that lifts the rest, and build a 90-day plan around it." },
      { emoji: "🧱", label: "Ask the 7 questions I'm avoiding", prompt: "I'm stuck. Ask me the 7 questions that will make me stop avoiding the thing I'm avoiding." },
    ],
  },
  {
    id: "auto",
    emoji: "⚡",
    label: "Make it automatic",
    hint: "the agent works while you live",
    pills: [
      { emoji: "☀️", label: "Brief me every morning at 7", prompt: "Every morning at 7, brief me: my one priority, one habit to keep, one thing to learn, one thing to be grateful for. Schedule it." },
      { emoji: "🗝️", label: "Remember who I'm becoming, hold me to it", prompt: "Remember who I'm becoming: save my 10-year vision in memory, and hold me to it whenever I drift." },
      { emoji: "📅", label: "Judge my week honestly every Sunday", prompt: "Every Sunday evening, review my week against my goals, tell me the truth about it, and set next week's three targets." },
      { emoji: "🔭", label: "One 12-month roadmap for everything I want", prompt: "/plan Turn everything I want (rich, strong, free of cigarettes, smarter, loved) into one 12-month roadmap with a daily checklist." },
    ],
  },
];

/** The composer types these out one after another while a new chat is empty. */
export const PLACEHOLDERS = [
  "Build me a body I'm proud of in 12 weeks…",
  "/goal help me quit smoking for good",
  "Design my path to financial freedom…",
  "Teach me any skill in 30 days…",
  "Write my eulogy, then help me live the life it describes…",
  "Every morning at 7, brief me on what matters today…",
];

/** A command the agent ran, for the Terminals panel. */
export type TerminalRun = {
  id: string;
  session_id: number;
  shell: string;
  command: string;
  /** The real OS user, remote SSH user, or Android shell user for this command. */
  user: string;
  /** The real machine hostname, SSH host, or Android serial. */
  host: string;
  /** The working directory the command ran in, with this machine's home shortened to ~. */
  cwd: string;
  at: number;
  output: string;
  running: boolean;
  exit: number | null;
  note: string;
  ms: number | null;
  skipped: boolean;
};

/** One plugin of the agent, as the Plugins page shows it. */
export type PluginRow = {
  name: string;
  title: string;
  summary: string;
  group: string;
  caution: string;
  state: "pending" | "active" | "failed" | "disposed";
  error: string;
  waiting_for: string[];
  required: boolean;
  owns: { tools?: string[]; panels?: string[]; commands?: string[]; sections?: string[] };
};
