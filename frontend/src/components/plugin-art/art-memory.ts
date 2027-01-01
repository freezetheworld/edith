// "Memory and tokens" and "Conversation": what EDITH keeps, what she lets go, and how she talks with you.

import type { Drawing, P2 } from "./ink";
import { chrome, head, head3, panel } from "./parts";

export const MEMORY: Record<string, Drawing> = {
  // Activity: a timeline of things she did alone, the last one undone.
  activity: (k) => {
    k.floor();
    k.line3([-4.6, 0.6, 0], [4.6, 0.6, 0]);
    const xs = [-3.6, -1.8, 0, 1.8, 3.6];
    xs.forEach((x, i) => {
      const h = i % 2 ? 2.6 : 1.3;
      const lit = i === 4;
      k.ring(x, 0.6, 0, 0.15);
      k.faint(() => k.line3([x, 0.6, 0], [x, 0.6, h]), 0.7);
      k.on(k.L(x - 0.8, 0.6, h), () => {
        const card = () => {
          k.rrect(0, 0, 1.6, 0.95, 0.14);
          k.line([0.25, 0.5], [1.2, 0.5]);
        };
        if (lit) k.accent(card);
        else card();
      });
    });
    k.on(k.L(0, 0.6, 0), () =>
      k.accent(() => {
        k.curve([3.6, 2.5], [2.9, 4.1], [2.1, 3.85]);
        head(k, [2.5, 4.05], [2.0, 3.8], 0.3);
      }),
    );
  },

  // Growth drafts: a lesson seen three times sprouts out of a pack.
  grown: (k) => {
    k.floor();
    k.box(-1.6, -1, 0, 3.2, 2, 1.6);
    k.on(k.L(-1.6, 1, 0), () => {
      k.faint(() => {
        for (const v of [0.53, 1.07]) k.line([0, v], [3.2, v]);
      }, 0.6);
      k.accent(() => {
        for (let i = 0; i < 3; i++) k.line([0.4 + i * 0.25, 0.2], [0.4 + i * 0.25, 0.42]);
      });
    });
    k.on(k.L(0, 0, 1.6), () => {
      k.curve([0, 0], [0.4, 1.6], [-0.1, 3.4]);
      const leaf = (a: P2, b: P2, bend: number) => {
        const m: P2 = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
        const n: P2 = [-(b[1] - a[1]) * bend, (b[0] - a[0]) * bend];
        k.curve(a, [m[0] + n[0], m[1] + n[1]], b, 12);
        k.curve(a, [m[0] - n[0], m[1] - n[1]], b, 12);
      };
      leaf([0.18, 1.0], [1.4, 1.6], 0.35);
      leaf([0.15, 1.9], [-1.1, 2.4], 0.35);
      k.accent(() => leaf([-0.1, 3.4], [0.5, 4.2], 0.45));
    });
  },

  // History summaries: a tall stack of turns pressed into one slab.
  compress: (k) => {
    k.floor();
    k.box(-4.4, -1, 0, 2.6, 2, 3.2);
    k.on(k.L(-4.4, 1, 0), () => k.faint(() => {
      for (let v = 0.3; v < 3.2; v += 0.3) k.line([0.15, v], [2.45, v]);
    }, 0.55));
    k.accent(() => {
      k.line3([-1.2, 0, 1.4], [0.8, 0, 1.4]);
      head3(k, [-1.2, 0, 1.4], [0.8, 0, 1.4]);
    });
    k.box(1.4, -1, 0, 2.6, 2, 0.45);
    k.on(k.T(1.4, 1, 0.45), () => {
      k.faint(() => k.line([0.3, 1.3], [1.8, 1.3]), 0.7);
      k.accent(() => k.line([0.3, 0.75], [2.2, 0.75]));
    });
  },

  // Lessons: a bulb on a plinth, filament lit.
  learning: (k) => {
    k.floor();
    k.cyl(0, 0, 0, 1.3, 0.5);
    k.on(k.L(0, 0, 0.5), () => {
      for (let i = 0; i < 4; i++) k.line([-0.55, 0.15 + i * 0.22], [0.55, 0.25 + i * 0.22]);
      k.line([-0.55, 0], [-0.55, 0.95]);
      k.line([0.55, 0], [0.55, 0.95]);
      k.poly([
        [-0.55, 0.95],
        [-0.6, 1.45],
        [-1.05, 2.1],
      ]);
      k.poly([
        [0.55, 0.95],
        [0.6, 1.45],
        [1.05, 2.1],
      ]);
      k.circle(0, 2.85, 1.3, -35, 215);
      k.accent(() => {
        k.poly([
          [-0.35, 1.45],
          [-0.35, 2.5],
          [-0.18, 2.85],
          [0, 2.5],
          [0.18, 2.85],
          [0.35, 2.5],
          [0.35, 1.45],
        ]);
        for (const a of [20, 55, 90, 125, 160]) {
          const t = (a * Math.PI) / 180;
          k.line([Math.cos(t) * 1.75, 2.85 + Math.sin(t) * 1.75], [Math.cos(t) * 2.15, 2.85 + Math.sin(t) * 2.15]);
        }
      });
    });
  },

  // Result receipts: a long result printed, kept as one bright line.
  receipts: (k) => {
    k.floor();
    k.box(-2, -1, 0, 4, 2, 1.3);
    k.on(k.T(-2, 1, 1.3), () => k.rect(0.6, 0.85, 2.8, 0.3));
    k.on(k.L(-1.2, 0, 1.3), () => {
      const zig: P2[] = [];
      for (let i = 0; i <= 8; i++) zig.push([2.4 - i * 0.3, 3.3 + (i % 2 ? 0.18 : 0)]);
      k.poly([[0, 0], [2.4, 0], ...zig, [0, 3.3]], true);
      k.faint(() => {
        for (let i = 0; i < 4; i++) k.text(0.3, 2.8 - i * 0.4, [0.6, i % 2 ? 0.9 : 1.2]);
      }, 0.6);
      k.accent(() => k.weight(1.1, () => k.line([0.3, 0.75], [2.1, 0.75])));
    });
  },

  // Self-growing skills: the steps of a browser task, kept as a playbook card.
  skills: (k) => {
    k.floor();
    const face = panel(k, -4.4, 0, 0.3, 5, 3.8);
    k.on(face, () => {
      chrome(k, 5, 3.8);
      const steps: P2[] = [
        [0.6, 0.6],
        [1.5, 1.6],
        [2.5, 1.0],
        [3.4, 2.4],
        [4.3, 2.0],
      ];
      steps.forEach(([u, v], i) => (i === 4 ? k.accent(() => k.circle(u, v, 0.2)) : k.circle(u, v, 0.15)));
      for (let i = 0; i < 4; i++) k.faint(() => k.dashed(steps[i], steps[i + 1], 0.12), 0.8);
    });
    k.accent(() => k.curve3([0.4, 0, 2.6], [1.4, 0.4, 3.6], [2.0, 0.9, 3.1]));
    k.box(1.8, 0.75, 0.3, 2.2, 0.15, 2.8);
    k.on(k.L(1.8, 0.9, 0.3), () =>
      k.accent(() => {
        k.line([0.3, 2.3], [1.6, 2.3]);
        for (let i = 0; i < 3; i++) k.text(0.3, 1.7 - i * 0.45, [0.25, 1.1 - (i % 2) * 0.3]);
      }),
    );
  },
};

export const CONVERSATION: Record<string, Drawing> = {
  // Chat titles: a chat window, its title being written.
  title: (k) => {
    k.floor();
    const face = panel(k, -3.6, 0.2, 0.3, 7, 4.3);
    k.on(face, () => {
      k.line([0, 3.4], [7, 3.4]);
      k.accent(() => {
        k.text(0.4, 3.85, [1.1, 0.7, 1.4], 0.22);
        k.line([4.05, 3.6], [4.05, 4.1]);
      });
      k.rrect(0.4, 2.15, 3.2, 0.75, 0.25);
      k.rrect(3.3, 1.1, 3.3, 0.75, 0.25);
      k.rrect(0.4, 0.3, 2.4, 0.6, 0.22);
    });
  },

  // Goals and plans: a dotted plan across the floor to a flag in a target.
  goal: (k) => {
    k.floor();
    for (const r of [0.8, 1.6]) k.ring(2, 0, 0, r);
    k.faint(() => k.ring(2, 0, 0, 2.4), 0.6);
    const path: [number, number][] = [
      [-4.6, 2.2],
      [-3.2, 0.4],
      [-1.4, 1.6],
      [0.4, 0.3],
    ];
    path.forEach(([x, y], i) => {
      k.ring(x, y, 0, 0.18);
      const next = path[i + 1] ?? [2, 0];
      k.faint(() => k.dashed3([x, y, 0], [next[0], next[1], 0], 0.2), 0.8);
    });
    k.line3([2, 0, 0], [2, 0, 4.4]);
    k.accent(() => {
      k.poly3(
        [
          [2, 0, 4.4],
          [3.7, 0, 3.95],
          [2, 0, 3.5],
        ],
        true,
      );
      k.ring(2, 0, 0, 0.25);
    });
  },

  // Messages while working: a note dropping into the tray while the gear turns.
  inbox: (k) => {
    k.floor();
    k.box(-3.4, -1, 0, 3.8, 2, 0.8);
    k.on(k.T(-3.4, 1, 0.8), () => k.faint(() => k.rect(0.3, 0.3, 3.2, 1.4), 0.7));
    k.faint(() => k.dashed3([-1.5, 0, 5.3], [-1.5, 0, 3.4], 0.2), 0.7);
    k.on(k.L(-2.4, 0, 2.1), () =>
      k.accent(() => {
        k.rrect(0, 0, 1.8, 1.15, 0.1);
        k.poly([
          [0, 1.15],
          [0.9, 0.5],
          [1.8, 1.15],
        ]);
      }),
    );
    k.on(k.L(2.8, 0.4, 1.8), () => {
      const pts: P2[] = [];
      for (let i = 0; i < 40; i++) {
        const a = (i / 40) * Math.PI * 2;
        const r = i % 5 < 2 ? 1.3 : 1.0;
        pts.push([Math.cos(a) * r, Math.sin(a) * r]);
      }
      k.poly(pts, true);
      k.circle(0, 0, 0.4);
    });
    k.faint(() => k.line3([2.8, 0.4, 0], [2.8, 0.4, 0.8]), 0.6);
  },

  // Shared panels: a wall of panels; one pulled forward, its slot left dashed.
  panels: (k) => {
    k.floor();
    k.on(k.L(-4.2, 0, 0.3), () => {
      k.rect(0, 0, 3, 2);
      k.rect(3.2, 0, 3.6, 2);
      k.rect(0, 2.2, 2.2, 1.9);
      k.faint(() => {
        k.dashed([2.4, 2.2], [6.8, 2.2], 0.15);
        k.dashed([6.8, 2.2], [6.8, 4.1], 0.15);
        k.dashed([6.8, 4.1], [2.4, 4.1], 0.15);
        k.dashed([2.4, 4.1], [2.4, 2.2], 0.15);
      }, 0.7);
    });
    const fx = -1.4;
    k.box(fx, 1.1, 2.5, 4.4, 0.15, 1.9);
    k.on(k.L(fx, 1.25, 2.5), () =>
      k.accent(() => {
        k.line([0, 1.45], [4.4, 1.45]);
        k.text(0.3, 0.9, [1.2, 1.8]);
        k.text(0.3, 0.45, [2.2]);
      }),
    );
    k.faint(() => {
      k.dashed3([-1.8, 0, 4.4], [fx, 1.1, 4.4], 0.15);
      k.dashed3([2.6, 0, 2.5], [fx + 4.4, 1.1, 2.5], 0.15);
    }, 0.6);
  },

  // Terminals: commands running live, one behind the other.
  terminals: (k) => {
    k.floor();
    k.faint(() => {
      const back = panel(k, -1.2, -1.3, 1.4, 5.4, 3.4);
      k.on(back, () => {
        chrome(k, 5.4, 3.4);
        for (let i = 0; i < 4; i++) k.text(0.4, 2.4 - i * 0.5, [0.25, 1.5 + (i % 2)]);
      });
    }, 0.45);
    const front = panel(k, -3.8, 0.8, 0.3, 5.6, 3.5);
    k.on(front, () => {
      chrome(k, 5.6, 3.5);
      for (let i = 0; i < 3; i++) {
        const v = 2.45 - i * 0.6;
        k.poly([
          [0.4, v + 0.15],
          [0.6, v],
          [0.4, v - 0.15],
        ]);
        k.faint(() => k.text(0.85, v, [0.8, 1.4 - i * 0.3]), 0.8);
      }
      k.accent(() => {
        k.poly([
          [0.4, 0.8],
          [0.6, 0.65],
          [0.4, 0.5],
        ]);
        k.rect(0.85, 0.5, 0.3, 0.32);
      });
    });
  },
};
