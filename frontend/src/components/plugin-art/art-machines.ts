// "Tools", part two: machines, files and the outside world. Also the engine mark for anything without a drawing,
// and one drawing per kind of added pack.

import type { Drawing, P2, P3 } from "./ink";
import { chrome, head, lens, page, panel, units } from "./parts";

export const MACHINES: Record<string, Drawing> = {
  // Past chats: earlier conversations stacked back in time, one found.
  "tools.recall": (k) => {
    k.floor();
    for (let i = 4; i >= 0; i--) {
      const draw = () => {
        const face = panel(k, -3.6 + i * 0.7, 0.4 - i * 0.8, 0.3 + i * 0.25, 4, 2.6, 0.1);
        k.on(face, () => {
          k.rrect(0.3, 1.5, 2.2, 0.6, 0.2);
          k.rrect(1.4, 0.5, 2.3, 0.6, 0.2);
        });
      };
      if (i === 0) draw();
      else k.faint(draw, 1 - i * 0.18);
    }
    k.on(k.L(1.4, 1.2, 1.6), () => k.accent(() => lens(k, 0, 0.6, 0.85)));
  },

  // Python and background processes: jobs running on, one still going.
  "tools.execute": (k) => {
    k.floor();
    const face = panel(k, -4, 0, 0.3, 7, 3.7);
    k.on(face, () => {
      chrome(k, 7, 3.7);
      [1, 1, 0.45].forEach((done, i) => {
        const v = 2.4 - i * 0.85;
        k.rrect(0.5, v, 5.2, 0.42, 0.21);
        const fill = () => {
          for (let u = 0.75; u < 0.5 + 5.2 * done - 0.15; u += 0.22) k.line([u, v + 0.08], [u + 0.18, v + 0.34]);
        };
        if (done < 1) {
          k.accent(fill);
          k.accent(() => k.circle(6.3, v + 0.21, 0.28, 90, 360));
        } else {
          k.faint(fill, 0.6);
          k.faint(() => k.circle(6.3, v + 0.21, 0.28), 0.6);
        }
      });
    });
  },

  // Remembering: stacked discs of facts, a new one dropping in.
  "tools.memory": (k) => {
    k.floor();
    for (const z of [0, 1.0, 2.0]) k.cyl(-0.6, 0, z, 1.9, 0.75);
    k.accent(() => {
      k.ring(-0.6, 0, 2.75, 1.25);
      k.on(k.L(2.4, 0.4, 3.3), () => {
        k.rrect(0, 0, 1.6, 1.0, 0.12);
        k.line([0.3, 0.5], [1.2, 0.5]);
      });
    });
    k.faint(() => k.curve3([2.6, 0.4, 3.3], [1.4, 0.2, 3.8], [0.2, 0, 3.0]), 0.6);
  },

  // Schedules: a calendar with one day marked, and the clock that runs it.
  "tools.schedule": (k) => {
    k.floor();
    const face = panel(k, -4.4, 0, 0.3, 4.4, 3.9);
    k.on(face, () => {
      k.line([0, 3.0], [4.4, 3.0]);
      for (const u of [1.1, 3.3]) k.rrect(u - 0.1, 3.6, 0.2, 0.55, 0.1);
      for (let r = 0; r < 3; r++)
        for (let c = 0; c < 5; c++) {
          const cell = () => k.rect(0.3 + c * 0.78, 2.1 - r * 0.85, 0.6, 0.6);
          if (r === 1 && c === 3) k.accent(cell);
          else k.faint(cell, 0.7);
        }
    });
    k.on(k.L(2.5, 0.8, 2.1), () => {
      k.circle(0, 0, 1.45);
      for (let i = 0; i < 12; i++) {
        const a = (i / 12) * Math.PI * 2;
        k.line([Math.cos(a) * 1.2, Math.sin(a) * 1.2], [Math.cos(a) * (i % 3 ? 1.32 : 1.05), Math.sin(a) * (i % 3 ? 1.32 : 1.05)]);
      }
      k.accent(() => {
        k.line([0, 0], [0.7, 0.45]);
        k.line([0, 0], [0, 1.0]);
      });
    });
    k.line3([2.5, 0.8, 0], [2.5, 0.8, 0.65]);
    k.ring(2.5, 0.8, 0, 0.6);
  },

  // Self-edit: a diff on her own code, the added lines lit, reversible.
  "tools.selfedit": (k) => {
    k.floor();
    const face = panel(k, -4, 0, 0.3, 6.8, 4);
    k.on(face, () => {
      chrome(k, 6.8, 4);
      const kinds = ["", "", "-", "-", "+", "+", ""];
      kinds.forEach((kind, i) => {
        const v = 3.0 - i * 0.43;
        const row = () => {
          if (kind === "-") k.line([0.3, v], [0.55, v]);
          if (kind === "+") {
            k.line([0.3, v], [0.56, v]);
            k.line([0.43, v - 0.13], [0.43, v + 0.13]);
          }
          k.text(0.9, v, i % 2 ? [1.0, 1.8] : [1.6, 0.8, 1.0]);
        };
        if (kind === "+") k.accent(row);
        else if (kind === "-") k.faint(row, 0.9);
        else k.faint(row, 0.45);
      });
    });
    k.on(k.L(0, 0.4, 0), () =>
      k.faint(() => {
        k.curve([3.5, 4.4], [4.6, 5.3], [5.3, 4.0]);
        head(k, [5.2, 4.5], [5.3, 4.0], 0.3);
      }, 0.8),
    );
  },

  // Shell: a monitor on the desk, the prompt waiting.
  "tools.system": (k) => {
    k.floor();
    k.box(-3.8, -1.6, 0, 7.4, 2.8, 0.35);
    k.on(k.T(-1.6, 0.9, 0.35), () => {
      k.rrect(0, 0, 3.4, 0.7, 0.1);
      k.faint(() => {
        for (let i = 0; i < 2; i++) k.line([0.25, 0.25 + i * 0.22], [3.15, 0.25 + i * 0.22]);
      }, 0.6);
    });
    k.box(-0.25, -0.8, 0.35, 0.5, 0.25, 1.0);
    k.ring(0, -0.65, 0.35, 0.7);
    const face = panel(k, -2.6, -0.3, 1.35, 5.2, 3.2);
    k.on(face, () => {
      k.rrect(0.2, 0.2, 4.8, 2.8, 0.15);
      k.accent(() => {
        k.poly([
          [0.6, 2.3],
          [0.95, 2.0],
          [0.6, 1.7],
        ]);
        k.rect(1.2, 1.7, 0.3, 0.4);
      });
    });
  },

  // SSH: two machines, a key between them.
  "tools.ssh": (k) => {
    k.floor();
    for (const x of [-4.6, 3]) {
      k.box(x, -0.6, 0, 1.6, 1.2, 2.8);
      k.on(k.L(x, 0.6, 0), () => {
        for (let i = 0; i < 3; i++) k.line([0.25, 1.7 + i * 0.3], [1.35, 1.7 + i * 0.3]);
        k.circle(0.8, 0.6, 0.15);
      });
    }
    k.curve3([-3, 0, 2.0], [0, 0.6, 4.6], [3, 0, 2.0]);
    k.on(k.L(-0.9, 0.5, 3.1), () =>
      k.accent(() =>
        k.weight(1.1, () => {
          k.circle(0, 0, 0.45);
          k.circle(0, 0, 0.15);
          k.line([0.45, 0], [2.0, 0]);
          k.line([1.6, 0], [1.6, -0.35]);
          k.line([1.85, 0], [1.85, -0.25]);
        }),
      ),
    );
  },


  // Vault notes: a safe with a note slipping out.
  "tools.notes": (k) => {
    k.floor();
    k.box(-3, -1.2, 0, 3.8, 2.4, 3.6);
    k.on(k.L(-3, 1.2, 0), () => {
      k.rrect(0.3, 0.3, 3.2, 3.0, 0.15);
      k.accent(() => {
        k.circle(1.9, 1.8, 0.7);
        for (let i = 0; i < 12; i++) {
          const a = (i / 12) * Math.PI * 2;
          k.line([1.9 + Math.cos(a) * 0.5, 1.8 + Math.sin(a) * 0.5], [1.9 + Math.cos(a) * 0.62, 1.8 + Math.sin(a) * 0.62]);
        }
      });
      k.line([2.9, 1.3], [2.9, 2.3]);
    });
    const face = panel(k, 1.4, 1.5, 0.15, 2.4, 3.0, 0.08);
    k.on(face, () => {
      page(k, 0, 0, 2.4, 3.0, 0.55);
      for (let i = 0; i < 4; i++) k.faint(() => k.line([0.35, 2.2 - i * 0.5], [i % 2 ? 1.5 : 1.9, 2.2 - i * 0.5]), 0.8);
    });
  },

  // Web: the globe, a page in orbit around it.
  "tools.web": (k) => {
    k.floor();
    const c: P3 = [0, 0, 2.5];
    k.sphere(c, 2.2, 3);
    k.faint(() => {
      k.ring(0, 0, 3.6, 1.55);
      k.ring(0, 0, 1.4, 1.55);
    }, 0.7);
    k.cyl(0, 0, 0, 0.7, 0.3);
    k.accent(() => {
      k.ring(0, 0, 2.5, 3.3, 200, 350);
      const a = (350 * Math.PI) / 180;
      k.on(k.L(Math.cos(a) * 3.3, Math.sin(a) * 3.3, 2.5), () => {
        k.rect(0, 0, 0.9, 1.1);
        k.line([0.15, 0.75], [0.7, 0.75]);
        k.line([0.15, 0.45], [0.55, 0.45]);
      });
    });
  },


  // Writing packs: the agent writing a new pack for itself.
  "tools.author": (k) => {
    k.floor();
    k.box(-3.6, -1, 0, 4, 2, 2.4);
    k.on(k.L(-3.6, 1, 0), () => {
      k.faint(() => k.text(0.4, 1.8, [1.0, 1.4]), 0.7);
      k.accent(() => {
        const pts: P2[] = [];
        for (let i = 0; i <= 24; i++) pts.push([0.4 + i * 0.1, 1.1 + Math.sin(i * 0.9) * 0.15 * (1 - i / 30)]);
        k.poly(pts);
      });
    });
    // The pen, leaning in from the right; nib at the end of the line it wrote.
    const tip: P3 = [-0.95, 1, 1.15];
    const top: P3 = [2.4, 1.4, 4.6];
    const off: P3 = [0.18, 0, -0.1];
    k.line3([tip[0] + 0.5, tip[1] + 0.05, tip[2] + 0.6], top);
    k.line3([tip[0] + 0.5 + off[0], tip[1] + 0.05, tip[2] + 0.6 + off[2]], [top[0] + off[0], top[1], top[2] + off[2]]);
    k.line3(top, [top[0] + off[0], top[1], top[2] + off[2]]);
    k.accent(() =>
      k.poly3(
        [
          [tip[0] + 0.5, tip[1] + 0.05, tip[2] + 0.6],
          tip,
          [tip[0] + 0.5 + off[0], tip[1] + 0.05, tip[2] + 0.6 + off[2]],
        ],
        true,
      ),
    );
  },

  // YouTube player: a screen, play, the scrubber part way along.
  "tools.youtube": (k) => {
    k.floor();
    k.box(-0.5, -0.6, 0, 1, 0.8, 0.35);
    const face = panel(k, -3.8, -0.1, 0.35, 7, 4);
    k.on(face, () => {
      k.rrect(0.2, 0.2, 6.6, 3.6, 0.2);
      k.accent(() => {
        k.weight(1.1, () =>
          k.poly(
            [
              [3.1, 2.7],
              [4.0, 2.15],
              [3.1, 1.6],
            ],
            true,
          ),
        );
        k.line([0.6, 0.65], [2.9, 0.65]);
        k.circle(2.9, 0.65, 0.13);
      });
      k.faint(() => k.line([3.03, 0.65], [6.4, 0.65]), 0.6);
    });
  },

  /* ------------------------- added packs, by source ------------------------ */

  // Vault pack: a page kept in the vault.
  "pack:vault": (k) => MACHINES["tools.notes"](k),
  // Playbook: a scroll of steps.
  "pack:skill": (k) => {
    k.floor();
    const face = panel(k, -2.2, 0, 0.3, 4.4, 3.8, 0.12);
    k.on(face, () => {
      for (let i = 0; i < 4; i++) {
        const v = 3.0 - i * 0.8;
        const n = () => k.circle(0.5, v, 0.16);
        if (i === 3) k.accent(n);
        else n();
        k.faint(() => k.text(0.95, v, [1.4, 0.9 + (i % 2) * 0.6]), 0.8);
      }
    });
    for (const z of [0.3, 4.1]) k.cyl(-2.4, 0, z - 0.15, 0.25, 0.3);
  },
  // MCP: a plug about to meet its socket.
  "pack:mcp": (k) => {
    k.floor();
    k.box(1.0, -1, 0.3, 2.2, 2, 2.6);
    k.on(k.L(1.0, 1, 0.3), () => {
      k.rrect(0.4, 0.6, 1.4, 1.4, 0.2);
      for (const v of [1.05, 1.55]) k.rect(0.95, v - 0.08, 0.3, 0.16);
    });
    k.box(-2.8, -0.6, 0.9, 1.8, 1.2, 1.4);
    k.accent(() => {
      for (const z of [1.37, 1.87]) k.line3([-1.0, 0.6, z], [-0.1, 0.6, z]);
    });
    k.curve3([-2.8, 0, 1.6], [-4.6, 0.4, 1.4], [-4.6, 1.6, 0]);
  },
};

/** The engine mark: a ring of 70 ticks, every tenth long and lit, around a spark. Used for anything undrawn. */
export const ENGINE: Drawing = (k) => {
  k.floor();
  for (let i = 0; i < 70; i++) {
    const a = (i / 70) * Math.PI * 2;
    const long = i % 10 === 0;
    const seg = () => k.line3([Math.cos(a) * 3, Math.sin(a) * 3, 0], [Math.cos(a) * (long ? 3.6 : 3.3), Math.sin(a) * (long ? 3.6 : 3.3), 0]);
    if (long) k.accent(seg);
    else k.faint(seg, 0.7);
  }
  k.sphere([0, 0, 2.2], 1.3, 2);
  k.faint(() => k.line3([0, 0, 0], [0, 0, 0.9]), 0.6);
  k.accent(() => {
    const s = 0.4;
    k.line3([0, 0, 2.2 - s], [0, 0, 2.2 + s]);
    k.line3([-s, 0, 2.2], [s, 0, 2.2]);
    k.line3([0, -s, 2.2], [0, s, 2.2]);
  });
};
