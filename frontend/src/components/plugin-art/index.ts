// Every plugin's illustration, keyed by plugin name. A plugin with no drawing gets the engine mark.

import type { Drawing } from "./ink";
import { ENGINE, MACHINES } from "./art-machines";
import { CONVERSATION, MEMORY } from "./art-memory";
import { SAFETY } from "./art-safety";
import { TOOLS } from "./art-tools";

export const ART: Record<string, Drawing> = { ...SAFETY, ...MEMORY, ...CONVERSATION, ...TOOLS, ...MACHINES, engine: ENGINE };

export const artFor = (name: string): Drawing => ART[name] ?? ENGINE;
