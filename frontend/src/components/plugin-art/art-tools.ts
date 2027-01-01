// "Tools", part one: what the agent reaches out and works with.

import type { Drawing, P2, P3 } from "./ink";
import { chrome, head3, panel } from "./parts";

export const TOOLS: Record<string, Drawing> = {
  // Agent browser: its own browser, a page put under the light.
  "tools.browser": (k) => {
    k.floor();
    const face = panel(k, -4, 0, 0.3, 6.6, 3.9);
    k.on(face, () => {
      chrome(k, 6.6, 3.9);
      k.faint(() => k.rrect(1.2, 3.47, 4.4, 0.26, 0.13), 0.7);
      k.rect(0.35, 1.85, 2.8, 1.3);
      k.faint(() => k.text(3.5, 2.8, [1.4, 0.9]), 0.8);
      k.faint(() => k.text(3.5, 2.35, [2.2]), 0.8);
      for (let i = 0; i < 3; i++) {
        const lit = i === 1;
        const card = () => {
          k.rect(0.35 + i * 2.05, 0.3, 1.85, 1.25);
          k.line([0.6 + i * 2.05, 0.6], [1.2 + i * 2.05, 0.6]);
        };
        if (lit) k.accent(card);
        else card();
      }
    });
    // The lamp, hanging above and to the front, its cone landing on the middle card.
    const apex: P3 = [0.4, 2.6, 5.0];
    k.cyl(apex[0], apex[1], apex[2], 0.35, 0.45);
    k.line3([apex[0], apex[1], apex[2] + 0.45], [apex[0], apex[1], 6.6]);
    k.accent(() => {
      for (const [x, z] of [
        [-1.6, 0.6],
        [0.3, 0.6],
        [-1.6, 1.85],
        [0.3, 1.85],
      ] as [number, number][])
        k.faint(() => k.line3(apex, [x, 0, z]), 0.55);
    });
  },

  // Agent modes: a selector dial with notches, EDITH's own position locked.
  "tools.modes": (k) => {
    k.floor();
    k.box(-3, -2.4, 0, 6, 4.4, 0.6);
    k.cyl(0, -0.2, 0.6, 1.6, 1.0);
    k.faint(() => k.ring(0, -0.2, 1.6, 1.15), 0.6);
    for (let i = 0; i < 6; i++) {
      const a = ((200 + i * 32) * Math.PI) / 180;
      const seg = () => k.weight(1, () => k.line3([Math.cos(a) * 1.9, -0.2 + Math.sin(a) * 1.9, 0.6], [Math.cos(a) * 2.45, -0.2 + Math.sin(a) * 2.45, 0.6]));
      if (i === 3) k.accent(seg);
      else seg();
    }
    k.accent(() => {
      const a = ((200 + 3 * 32) * Math.PI) / 180;
      k.weight(1.3, () => k.line3([0, -0.2, 1.6], [Math.cos(a) * 1.4, -0.2 + Math.sin(a) * 1.4, 1.6]));
    });
    k.on(k.L(1.9, 2.0, 0.08), () => {
      k.rrect(0, 0, 0.7, 0.45, 0.08);
      k.circle(0.35, 0.45, 0.22, 0, 180);
    });
  },

  // Android: a phone lying on the bench, cabled to the machine that drives it.
  "tools.adb": (k) => {
    k.floor();
    k.box(-4.2, -0.4, 0, 4.4, 2.1, 0.25);
    k.on(k.T(-4.2, 1.7, 0.25), () => {
      k.rrect(0.25, 0.2, 3.9, 1.7, 0.25);
      k.faint(() => {
        k.rect(0.6, 0.45, 1.3, 1.2);
        k.text(2.2, 1.4, [1.4]);
        k.text(2.2, 1.0, [1.0]);
      }, 0.8);
      k.accent(() => k.circle(2.9, 0.65, 0.22));
    });
    k.box(2.4, -1.4, 0, 2.2, 1.8, 1.4);
    k.on(k.L(2.4, 0.4, 0), () => {
      k.rect(0.3, 0.5, 0.5, 0.25);
      k.faint(() => k.text(1.1, 0.95, [0.6]), 0.7);
    });
    k.accent(() => k.curve3([0.2, 0.6, 0.12], [1.4, 1.6, 0], [2.95, 0.4, 0.62]));
  },

  // Asking you: a question, waiting.
  "tools.core": (k) => {
    k.floor();
    const bubble = (y: number) => () =>
      k.on(k.L(-2.4, y, 1.4), () => {
        k.rrect(0, 0, 4.8, 3, 0.6);
        k.poly([
          [0.9, 0],
          [0.6, -0.9],
          [1.7, 0],
        ]);
      });
    k.faint(bubble(-0.4), 0.35);
    bubble(0)();
    k.on(k.L(0, 0, 2.9), () =>
      k.accent(() =>
        k.weight(1.2, () => {
          k.circle(0, 0.55, 0.55, 165, -50);
          k.curve([0.35, 0.13], [0, -0.05], [0, -0.45], 8);
          k.circle(0, -0.85, 0.06);
        }),
      ),
    );
  },

  // Capability packs: crates stacked, the top one open and lit.
  packs: (k) => {
    k.floor();
    k.box(-3.6, -1, 0, 2.6, 2, 1.8);
    k.box(-0.8, -1, 0, 2.6, 2, 1.8);
    for (const x of [-3.6, -0.8])
      k.on(k.L(x, 1, 0), () => k.faint(() => [0.6, 1.2].forEach((v) => k.line([0, v], [2.6, v])), 0.6));
    k.accent(() => {
      k.box(-2.2, -0.9, 1.8, 2.6, 1.8, 1.5);
      k.poly3([
        [-2.2, -0.9, 3.3],
        [-2.2, -1.6, 4.5],
        [0.4, -1.6, 4.5],
        [0.4, -0.9, 3.3],
      ]);
    });
    k.faint(() => {
      for (const x of [-1.6, -0.9, -0.2]) k.dashed3([x, 0, 3.6], [x, 0, 4.6], 0.15);
    }, 0.6);
  },

  // Claude: EDITH hands a task to a terminal and gets the answer back.
  "tools.claude": (k) => {
    k.floor();
    k.sphere([-3, 0.3, 2.3], 1.2, 2);
    k.cyl(-3, 0.3, 0, 0.5, 0.9);
    const face = panel(k, 0.9, 0.2, 0.3, 3.6, 2.8);
    k.on(face, () => {
      chrome(k, 3.6, 2.8);
      k.accent(() => {
        k.poly([
          [0.4, 1.5],
          [0.75, 1.2],
          [0.4, 0.9],
        ]);
        k.line([0.95, 0.9], [1.6, 0.9]);
      });
    });
    k.accent(() => {
      k.curve3([-1.8, 0.3, 2.7], [-0.5, 0.2, 4.6], [1.2, 0.2, 3.2]);
      head3(k, [0.9, 0.2, 3.6], [1.2, 0.2, 3.2]);
    });
    k.faint(() => k.curve3([1.2, 0.2, 1.0], [-0.4, 0.4, 0.4], [-1.8, 0.3, 1.8]), 0.5);
  },

  // Code: an editor, and the brackets lifted out in front of it.
  "tools.code": (k) => {
    k.floor();
    const face = panel(k, -4, 0, 0.3, 6, 4);
    k.on(face, () => {
      chrome(k, 6, 4);
      k.faint(() => k.line([0.7, 0], [0.7, 3.45]), 0.5);
      const rows: [number, number[]][] = [
        [0, [0.8, 1.2]],
        [0.4, [1.0, 0.6, 0.9]],
        [0.8, [1.4]],
        [0.8, [0.7, 1.1]],
        [0.4, [0.5]],
        [0, [0.3]],
      ];
      rows.forEach(([ind, ws], i) => k.faint(() => k.text(1.0 + ind, 3.0 - i * 0.48, ws, 0.18), 0.85));
    });
    k.on(k.L(1.4, 1.4, 1.3), () =>
      k.accent(() =>
        k.weight(1.2, () => {
          k.poly([
            [0.7, 1.6],
            [0, 0.9],
            [0.7, 0.2],
          ]);
          k.line([1.6, 1.8], [1.1, 0]);
          k.poly([
            [2.0, 1.6],
            [2.7, 0.9],
            [2.0, 0.2],
          ]);
        }),
      ),
    );
  },

  // Crew: a hub handing threads of work to specialists around it.
  "tools.delegate": (k) => {
    k.floor();
    k.faint(() => k.ring(0, 0, 0, 3.4), 0.6);
    const hub: P3 = [0, 0, 2.6];
    k.sphere(hub, 0.8, 2);
    k.line3([0, 0, 0], [0, 0, 1.8]);
    [200, 260, 330, 30, 120].forEach((deg, i) => {
      const a = (deg * Math.PI) / 180;
      const p: P3 = [Math.cos(a) * 3.4, Math.sin(a) * 3.4 * 0.8, 0];
      const lit = i === 3;
      const node = () => {
        k.cyl(p[0], p[1], 0, 0.45, 0.5);
        k.sphere([p[0], p[1], 1.0], 0.38);
        k.curve3([hub[0], hub[1], hub[2] - 0.4], [p[0] * 0.6, p[1] * 0.6, 3.2], [p[0], p[1], 1.4]);
      };
      if (lit) k.accent(node);
      else node();
    });
  },

  // Design: references pinned on an easel, a pen nib drawing the plan.
  "tools.design": (k) => {
    k.floor();
    k.line3([-2.2, 0.5, 0], [-1.4, 0, 4.9]);
    k.line3([1.8, 0.5, 0], [1.0, 0, 4.9]);
    k.line3([-0.2, -1.8, 0], [-0.2, -0.1, 4.6]);
    k.box(-2.4, 0.15, 1.0, 4.6, 0.3, 0.2);
    const face = panel(k, -2.2, 0.15, 1.2, 4.2, 3.0, 0.12);
    k.on(face, () => {
      k.poly([
        [0.3, 0.3],
        [1.5, 1.9],
        [2.2, 1.1],
        [2.9, 1.9],
        [3.9, 0.3],
      ]);
      k.accent(() => k.circle(3.2, 2.4, 0.3));
    });
    k.on(k.L(3.0, 1.2, 1.2), () =>
      k.accent(() => {
        k.poly(
          [
            [0, 0],
            [0.5, 0.75],
            [0.38, 1.9],
            [-0.38, 1.9],
            [-0.5, 0.75],
          ],
          true,
        );
        k.line([0, 0], [0, 0.85]);
        k.circle(0, 0.95, 0.12);
      }),
    );
  },

  // Images, video and voice: a frame and a waveform.
  "tools.media": (k) => {
    k.floor();
    const face = panel(k, -4.2, -0.2, 0.3, 3.8, 3.0);
    k.on(face, () => {
      k.rect(0.25, 0.25, 3.3, 2.5);
      k.poly([
        [0.25, 0.25],
        [1.4, 1.6],
        [2.0, 1.0],
        [2.7, 1.8],
        [3.55, 0.9],
      ]);
      k.accent(() => k.circle(2.7, 2.25, 0.25));
      k.faint(() => {
        for (let i = 0; i < 6; i++) k.rect(0.35 + i * 0.55, 2.82, 0.3, 0.1);
      }, 0.6);
    });
    for (let i = 0; i < 15; i++) {
      const x = 0.4 + i * 0.28;
      const h = 0.25 + 2.2 * (1 - Math.abs(i - 7) / 8) * (0.45 + 0.55 * Math.abs(Math.sin(i * 1.7)));
      const bar = () => k.line3([x, 0.8, 1.6 - h / 2], [x, 0.8, 1.6 + h / 2]);
      if (i >= 5 && i <= 9) k.accent(bar);
      else bar();
    }
  },



  // Orchestra: a crane lowering the next piece onto the build.
  "tools.orchestra": (k) => {
    k.floor();
    k.box(-0.8, -1.2, 0, 4.2, 2.2, 1.0);
    k.box(-0.2, -1.0, 1.0, 1.6, 1.6, 0.9);
    k.faint(() => k.box(1.4, -1.0, 1.0, 1.6, 1.6, 0.9), 0.5);
    // Mast: a lattice tower.
    k.box(-3.6, -0.3, 0, 0.6, 0.6, 4.0);
    k.on(k.L(-3.6, 0.3, 0), () => {
      const pts: P2[] = [];
      for (let i = 0; i <= 8; i++) pts.push([i % 2 ? 0.6 : 0, i * 0.5]);
      k.faint(() => k.poly(pts), 0.7);
    });
    // Jib and counter-jib.
    k.line3([-5, 0, 4.0], [3.4, 0, 4.0]);
    k.line3([-3.3, 0, 4.7], [3.4, 0, 4.0]);
    k.line3([-3.3, 0, 4.7], [-5, 0, 4.0]);
    k.line3([-3.3, 0, 4.0], [-3.3, 0, 4.7]);
    k.box(-5, -0.3, 3.4, 0.8, 0.6, 0.6);
    k.faint(() => {
      for (let x = -2.6; x < 3.2; x += 0.6) k.line3([x, 0, 4.0], [x + 0.3, 0, 4.0 - (x + 0.3 + 3.3) * 0.0 + 0.7 * (1 - (x + 3.3) / 6.7)]);
    }, 0.6);
    k.accent(() => {
      k.line3([2.2, 0, 4.0], [2.2, 0, 2.9]);
      k.box(1.4, -0.8, 2.1, 1.6, 1.6, 0.8);
    });
  },
};
