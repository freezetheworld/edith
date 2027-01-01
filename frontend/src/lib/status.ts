export type Tone = "success" | "warning" | "danger" | "info" | "neutral";

export type StatusMeta = { label: string; tone: Tone; hint?: string };

export const TONE_BADGE = {
  success: "success",
  warning: "warning",
  danger: "error",
  info: "info",
  neutral: "secondary",
} as const satisfies Record<Tone, "success" | "warning" | "error" | "info" | "secondary">;

export const TONE_DOT: Record<Tone, string> = {
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-destructive",
  info: "bg-info",
  neutral: "bg-muted-foreground/50",
};

export const TONE_TEXT: Record<Tone, string> = {
  success: "text-success-foreground",
  warning: "text-warning-foreground",
  danger: "text-destructive-foreground",
  info: "text-info-foreground",
  neutral: "text-muted-foreground",
};

const VARIANT_TONE: Record<string, Tone> = {
  success: "success",
  warning: "warning",
  error: "danger",
  destructive: "danger",
  info: "info",
  default: "info",
  secondary: "neutral",
  outline: "neutral",
};

export function toneOf(variant: string | null | undefined): Tone {
  return (variant && VARIANT_TONE[variant]) || "neutral";
}
