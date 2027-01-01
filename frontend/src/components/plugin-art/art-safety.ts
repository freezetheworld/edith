// Core and "Safety and limits": the rules and checks that keep the agent in bounds.

import type { Drawing } from "./ink";
import { head, head3, lens, page, panel, tick } from "./parts";

export const SAFETY: Record<string, Drawing> = {
  // Permissions: a gate with its barrier down and a padlock hung on it.
  policy: (k) => {
    k.floor();
    k.box(-3, -1.2, 0, 6, 2.4, 0.5);
    for (const x of [-2.2, 2.2]) k.cyl(x, 0, 0.5, 0.28, 3.3);
    k.box(-1.92, -0.1, 2.6, 3.84, 0.2, 0.32);
    k.on(k.L(-1.92, 0.1, 2.6), () => {
      for (let u = 0.3; u < 3.8; u += 0.55) k.line([u, 0], [u + 0.3, 0.32]);
    });
    k.on(k.L(-0.55, 0.45, 1.25), () => {
      k.rrect(0, 0, 1.1, 0.85, 0.12);
      k.accent(() => {
        k.weight(1, () => k.circle(0.55, 0.85, 0.36, 0, 180));
        k.circle(0.55, 0.5, 0.11);
        k.line([0.55, 0.39], [0.55, 0.2]);
      });
    });
  },


  // Check before finishing: a checklist, the last box ticked in amber.
  verify: (k) => {
    k.floor();
    const face = panel(k, -2.4, 0.2, 0.3, 4.8, 4.4);
    k.on(face, () => {
      k.rrect(1.8, 4.15, 1.2, 0.45, 0.15);
      for (let i = 0; i < 3; i++) {
        const v = 3.0 - i * 1.15;
        k.rect(0.5, v, 0.7, 0.7);
        k.faint(() => k.text(1.6, v + 0.35, i === 1 ? [1.2, 0.9] : [0.8, 1.6]), 0.8);
        if (i < 2) tick(k, 0.5, v, 0.7);
        else k.accent(() => k.weight(1.1, () => tick(k, 0.5, v, 0.7)));
      }
    });
  },

  // Claims check: a written file looked at closely; the line the claim is about lights up.
  claims: (k) => {
    k.floor();
    const face = panel(k, -3.4, 0, 0.3, 3.6, 4.2, 0.15);
    k.on(face, () => {
      page(k, 0.25, 0.25, 3.1, 3.7, 0.65);
      for (let i = 0; i < 5; i++) {
        const v = 3.1 - i * 0.6;
        if (i === 3) k.accent(() => k.line([0.6, v], [2.6, v]));
        else k.faint(() => k.line([0.6, v], [i % 2 ? 2.2 : 2.7, v]), 0.8);
      }
    });
    k.on(k.L(0.9, 1.6, 1.4), () => k.accent(() => lens(k, 0, 1.2, 1.05)));
  },

  // No repeat lookups: the same search twice; the second is a ghost sent back to the first.
  dedupe: (k) => {
    k.floor();
    const card = (x: number) => (kk: typeof k) => {
      kk.circle(0.7, 2.75, 0.38);
      kk.faint(() => kk.line([0.32, 2.75], [1.08, 2.75]), 0.7);
      kk.text(1.35, 2.75, [0.9]);
      for (let i = 0; i < 3; i++) kk.faint(() => kk.text(0.35, 1.9 - i * 0.55, [0.7 + ((i + x) % 2) * 0.6, 0.8]), 0.8);
    };
    const a = panel(k, -4, 0, 0.3, 2.9, 3.4, 0.15);
    k.on(a, () => card(0)(k));
    k.on(k.L(0.6, 0.4, 0.3), () => {
      k.faint(() => {
        k.dashed([0, 0], [2.9, 0]);
        k.dashed([2.9, 0], [2.9, 3.4]);
        k.dashed([2.9, 3.4], [0, 3.4]);
        k.dashed([0, 3.4], [0, 0]);
        card(1)(k);
      }, 0.5);
    });
    k.on(k.L(0, 0.2, 0), () =>
      k.accent(() => {
        k.curve([2.0, 3.9], [0.6, 5.7], [-2.3, 3.9]);
        head(k, [-1.9, 4.5], [-2.3, 3.9]);
      }),
    );
  },

  // Re-read cap: a loop around the same file, cut by a stop bar.
  rereads: (k) => {
    k.floor();
    const face = panel(k, -1.3, 0.1, 0.3, 2.6, 3.6, 0.15);
    k.on(face, () => {
      page(k, 0.2, 0.2, 2.2, 3.2, 0.5);
      for (let i = 0; i < 4; i++) k.faint(() => k.line([0.5, 2.6 - i * 0.55], [i % 2 ? 1.6 : 2.0, 2.6 - i * 0.55]), 0.8);
    });
    // Loop around the page (it runs clockwise on screen), ending in an arrow that meets a stop bar.
    const at = (deg: number, z = 1.9): [number, number, number] => [Math.cos((deg * Math.PI) / 180) * 2.8, Math.sin((deg * Math.PI) / 180) * 2.8, z];
    k.ring(0, 0, 1.9, 2.8, 10, 280);
    k.accent(() => {
      head3(k, at(272), at(280), 0.45);
      k.weight(1.4, () => k.line3(at(312, 1.1), at(312, 2.7)));
    });
  },

  // Second look: an eye over the finished answer.
  critic: (k) => {
    k.floor();
    k.on(k.T(-2.4, 1.8, 0.02), () => {
      k.rect(0, 0, 4.8, 3.2);
      for (let i = 0; i < 4; i++) k.faint(() => k.text(0.4, 2.6 - i * 0.6, [1.2, i === 2 ? 2.4 : 1.6]), 0.8);
    });
    for (const [x, y] of [
      [-2.4, 1.8],
      [2.4, 1.8],
    ])
      k.faint(() => k.dashed3([x * 0.35, 0.2, 2.9], [x, y, 0.02]), 0.6);
    k.on(k.L(0, 0.2, 3.7), () => {
      k.curve([-2.4, 0], [0, 1.9], [2.4, 0]);
      k.curve([-2.4, 0], [0, -1.9], [2.4, 0]);
      k.accent(() => {
        k.circle(0, 0, 0.8);
        k.circle(0, 0, 0.3);
      });
    });
  },

  // Step budget: a staircase to a flag, where the agent hands off.
  budget: (k) => {
    k.floor();
    for (let i = 0; i < 5; i++) k.box(-4.3 + i * 1.5, -1, 0, 1.5, 2, 0.6 * (i + 1));
    k.line3([3, 0, 3], [3, 0, 4.9]);
    k.accent(() => {
      k.poly3(
        [
          [3, 0, 4.9],
          [4.4, 0, 4.5],
          [3, 0, 4.1],
        ],
        true,
      );
      k.ring(3, 0, 3, 0.25);
    });
  },

  // Token ceilings: a 70-tick gauge, the needle past the 80% mark.
  guardrails: (k) => {
    k.floor();
    k.box(-3.4, -0.9, 0, 6.8, 1.4, 0.6);
    k.on(k.L(0, 0.5, 0.9), () => {
      k.circle(0, 0, 3.2, 0, 180);
      k.line([-3.2, 0], [3.2, 0]);
      k.faint(() => k.circle(0, 0, 1.8, 0, 180), 0.6);
      for (let i = 0; i <= 70; i++) {
        const a = Math.PI - (i * Math.PI) / 70;
        const long = i % 10 === 0;
        const r0 = 2.9;
        const r1 = long ? 2.4 : 2.65;
        const seg = () => k.line([Math.cos(a) * r0, Math.sin(a) * r0], [Math.cos(a) * r1, Math.sin(a) * r1]);
        if (i >= 56) k.accent(seg);
        else k.faint(seg, long ? 1 : 0.6);
      }
      k.accent(() => {
        const a = Math.PI - (59 * Math.PI) / 70;
        k.weight(1.1, () => k.line([0, 0], [Math.cos(a) * 2.3, Math.sin(a) * 2.3]));
        k.circle(0, 0, 0.18);
      });
    });
  },
};
