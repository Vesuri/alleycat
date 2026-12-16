#!/usr/bin/env python3
"""Steer the cat to a route of goals on an FS-UAE setup, closed loop (docs/runtime.md, "Route").

    a500_steer.py ROUTE OUT [--max-vbi N]      (a DRIVER of amiga/diag_run.sh)

ROUTE is goals in order, from: room (any room state, reference/states.txt's room-0 to room-6 and
love-screen), and any state of reference/states.txt (oops, life-lost, game-over, title-again).
START is held on the title as the scripted tapes do; then at every VBI the driver reads the
cat and the alley from guest memory (gdb reads only: the stub cannot write) and sets the stick
through the emulated hardware, as tools/a500_tape.py's events do. Unlike a recorded tape it reacts
to what the game does, so a runtime change, which moves RANDOM and with it the windows and the
thrown objects, does not change where it gets.

- **What it reads** (MEASURED on the a1200-030 setup against the screen): the cat's X ($9987,
  HPOSP0's source), Y ($9996: $D4 on the ground, $AC on the short bin, $A4 on the tall one, $7C
  on the fence), its vertical motion ($9995: 0 standing, $FF rising, 1 falling) and mode ($998F:
  6 standing); the windows from the alley's screen at $B800 (mode 4, lines of 40 bytes, or 48
  where HSCROL scrolls the clotheslines): a window's frame starts at byte 3, 13, 23 or 33 of mode
  lines 3, 7 and 11, its pane textured inverse characters while shut and plain $40 while open.
- **To a room:** wait for the cat to stand after its walk-in (mode 6, or still for 20 VBIs); to
  x 66-67 and still, up-left onto the short bin, up-right onto the tall one, up onto the fence
  (owner, 2026-12-14: the only way up from the ground). On the fence, wait under the left inner
  column while the windows are shut. Approach the nearest open window in the bottom row or,
  when that row is shut, in the middle row. Hold up through the washing on the first clothesline
  until the cat is in. After 300 VBIs without entering, or back on the fence, look again. A landing
  lower than wanted, or the cat back on the ground (a thrown object, another cat), starts the
  climb again.
- **To life-lost and game-over:** the cat walks the ground. While the dog's position (`$9A2B`)
  is on screen, the cat approaches it. Otherwise it turns at either end of the alley or when
  its position stops changing on the ground.
- **To anything else:** the stick centred: in a room the cat waits until the room ends (Oops!),
  and after game over the title comes back.

OUT gets a line per state reached ("reached NAME vblank=N"), "missed NAME" for each goal not
reached by --max-vbi, and every decision (the phase, the stick, X, Y, the lives and the alley's
dropped cycles, O10). A runtime stop is reported
as tools/a500_tape.py reports it.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import a500_tape as A  # noqa: E402

ROOMS = ("room-0", "room-1", "room-3", "room-4", "room-5", "room-6", "love-screen")
X, MODE, MOTION, Y = 0x9987, 0x998F, 0x9995, 0x9996
SCREEN = 0xB800
WIDTHS = [40, 48, 48, 40, 40, 48, 48, 40, 40, 48, 48] + [40] * 12
STARTS = [sum(WIDTHS[:k]) for k in range(len(WIDTHS))]
WINDOW_LINES = (3, 7, 11)               # the window rows' first mode lines, top to bottom
WINDOW_BYTES = (3, 13, 23, 33)          # their frames' first byte, left to right
WINDOW_X = (66, 107, 148, 189)           # position below each column
LIVES, WALK_LEFT, WALK_RIGHT = 0x02A5, 48, 194
DOG_X, SCREEN_LEFT, SCREEN_RIGHT = 0x9A2B, 0x22, 0xDE
GROUND, SHORT_BIN, TALL_BIN, FENCE = 0xD0, 0xC0, 0xAA, 0x80


class Steer:
    def __init__(self, t: A.Tape, gm: int, out):
        self.t, self.g, self.gm, self.out = t, t.g, gm, out
        self.stick = "centre"
        self.phase, self.wait, self.still, self.lastx = "intro", 0, 0, 0
        self.target = None
        self.jump_at, self.jump_dir = 0, "centre"
        self.grounded, self.row = 0, None

    def read(self, a: int, n: int = 1) -> list[int]:
        r = self.g.cmd(f"x/{n}xb {self.gm + a}")
        return [int(x, 16) for x in re.findall(r"0x([0-9a-f]{2})\b",
                " ".join(ln.split(":", 1)[1] for ln in r.splitlines() if ":" in ln))]

    def set(self, d: str) -> None:
        if d != self.stick:
            self.t.apply({"control": "joy0", "value": d})
            self.stick = d

    def open_windows(self, row: int) -> list[int]:
        line = self.read(SCREEN + STARTS[WINDOW_LINES[row]], 40)
        return [c for c, b in enumerate(WINDOW_BYTES) if line[b + 2] == 0x40]

    def to_room(self, n: int, x: int, y: int, mot: int, mode: int) -> str:
        p, note = self.phase, ""
        settled = p in ("onfence", "climb") or (
            p in ("short", "tall", "fence") and n > self.wait + 4)
        self.grounded = self.grounded + 1 if settled and y >= GROUND and mot == 0 else 0
        if self.grounded >= 10:             # knocked down: wait to stand, then climb again
            self.phase, self.still, self.target, self.grounded = "intro", 0, None, 0
            return "on the ground: climb again"
        if p == "intro":
            # the walk-in ends standing (mode 6) at the start, but after a lost life the cat
            # stops in its walking modes: still on the ground for 20 VBIs is enough
            self.set("centre")
            self.still = self.still + 1 if x == self.lastx and mot == 0 and y >= GROUND else 0
            self.lastx = x
            if (mode == 6 and mot == 0) or self.still >= 20:
                self.phase, self.still, self.lastx = "goto", 0, x
        elif p == "goto":
            self.set("right" if x < 66 else "left" if x > 67 else "centre")
            self.still = self.still + 1 if x == self.lastx and 66 <= x <= 67 else 0
            self.lastx = x
            if self.still >= 4:
                self.jump(n, "upleft", "short")
        elif p in ("short", "tall", "fence"):
            self.press(n)
            if n > self.wait + 4 and mot == 0:
                want = {"short": SHORT_BIN, "tall": TALL_BIN, "fence": FENCE}[p]
                note = f"landed y=${y:02X}"
                if y >= want:
                    self.phase, self.still = "goto", 0
                elif p == "short":
                    self.jump(n + 10, "upright", "tall")
                elif p == "tall":
                    self.jump(n + 10, "up", "fence")
                else:
                    self.phase, self.wait, self.target = "onfence", n + 10, None
        elif p == "onfence":
            if n % 10 == 0 or self.target is None:
                # the bottom row, just above the fence, first; else the middle row, from the
                # washing on the first line
                low, mid = self.open_windows(2), self.open_windows(1)
                self.row = 2 if low else 1 if mid else None
                ow = low or mid
                self.target = min((WINDOW_X[c] for c in ow), key=lambda col: abs(x - col),
                                  default=None)
                if ow:
                    note = f"open windows of row {self.row} {ow}: x {self.target}"
            target = WINDOW_X[1] if self.target is None else self.target
            if n < self.wait:
                self.set("centre")
            elif x < target - 2:
                self.set("right")
            elif x > target + 2:
                self.set("left")
            elif self.target is None:
                self.set("centre")
            else:
                self.set("up")
                self.phase, self.wait = "climb", n + 300
        elif p == "climb":                  # up held through the washing, in on the way down
            if n >= self.wait or (n > self.wait - 290 and mot == 0 and y >= FENCE):
                self.set("centre")
                note = f"no window by y=${y:02X}"
                self.phase, self.wait, self.target = "onfence", n + 10, None
        return note

    def press(self, n: int) -> None:
        if self.jump_at <= n < self.wait:
            self.set(self.jump_dir)
        elif n >= self.wait:
            self.set("centre")

    def walk_ground(self, x: int, y: int, mot: int) -> None:
        dog, = self.read(DOG_X)
        if SCREEN_LEFT <= dog < SCREEN_RIGHT and y >= GROUND and mot == 0:
            self.set("right" if x < dog else "left" if x > dog else "centre")
            return
        self.still = self.still + 1 if x == self.lastx and y >= GROUND and mot == 0 else 0
        self.lastx = x
        if x <= WALK_LEFT:
            self.set("right")
        elif x >= WALK_RIGHT or self.stick not in ("left", "right"):
            self.set("left")
        elif self.still >= 12:
            self.set("left" if self.stick == "right" else "right")
            self.still = 0

    def jump(self, start: int, d: str, phase: str) -> None:
        """A jump: the stick to `d` at VBI `start` for 3 VBIs, then centred (`phase` waits for
        the landing)."""
        self.phase, self.jump_at, self.jump_dir, self.wait = phase, start, d, start + 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("route")
    ap.add_argument("out", type=Path)
    ap.add_argument("--max-vbi", type=int, default=12000)
    a = ap.parse_args(argv)
    goals = a.route.split(",")
    for x in goals:
        if x != "room" and x not in A.states():
            raise SystemExit(f"a500_steer: no goal {x}")
    stops = ["game-entry", "title", "play"] + sorted(
        {s for x in goals for s in (ROOMS if x == "room" else (x,))})
    run = Path(os.environ["ALLEYCAT_RUN"])
    if not run.is_absolute():
        run = REPO / "amiga" / run
    g = A.Gdb(int(os.environ["DEBUG_PORT"]), str(run), os.environ["ALLEYCAT_ELF"],
              os.environ.get("GDB", "m68k-amiga-elf-gdb"))
    A.require_harness(g, "key", "input", "fields")
    events = [{"state": "title", "n": 90, "control": "start", "value": "down"},
              {"state": "title", "n": 160, "control": "start", "value": "up"}]
    with open(a.out, "w") as out:
        t = A.Tape(g, A.states(), events, stops, out)
        t0 = time.time()
        v = t.run(0, ("play", 0), a.max_vbi)
        ok = v >= 0 and "play" in t.reached
        if ok:
            ok = steer(t, g, goals, a.max_vbi, out)
        for x in goals:
            if not reached(t, x):
                t.log(f"missed {x}")
        t.log(f"ran vblank={g.value('g_vbiCount')} seconds={time.time() - t0:.0f}")
        if ok:
            t.quit(run)
    return 0


def reached(t: A.Tape, goal: str) -> bool:
    return any(s in t.reached for s in ROOMS) if goal == "room" else goal in t.reached


def steer(t: A.Tape, g: A.Gdb, goals: list, max_vbi: int, out, until_approach=False) -> bool:
    stop_exit = g.value("(long)&stop_exit") & 0xFFFFFFFF
    vbi_addr = g.value("(long)&rt_vbi_service") & 0xFFFFFFFF
    gm = g.value("*(unsigned int *)&rt_guest") & 0xFFFFFFFF
    s = Steer(t, gm, out)
    p0 = t.reached["play"]
    g.cmd("delete")
    t.armed.clear()
    bp = int(re.search(r"Breakpoint (\d+)", g.cmd("break rt_vbi_service")).group(1))
    g.cmd("break *stop_exit")
    k = 0                                   # the next goal
    while True:
        t.arm()
        v = g.value("g_vbiCount")
        for n in sorted(t.need):
            if t.st[n]["kind"] == "ram" and t.ready(n) and t.ram_ok(n):
                t.reach(n, v)
        while k < len(goals) and reached(t, goals[k]):
            k += 1
            s.phase, s.target, s.still = "intro", None, 0
        if k == len(goals) or v > max_vbi:
            if until_approach:
                t.log(f"missed fence-approach vblank={v}")
            return not until_approach
        n = v - p0
        pose = s.read(X, Y - X + 1)
        x, mode, mot, y = pose[0], pose[MODE - X], pose[MOTION - X], pose[Y - X]
        lives, = s.read(LIVES)
        dropped = g.value("g_pace.dropped[0]")
        if goals[k] == "room":
            note = s.to_room(n, x, y, mot, mode)
            # Anchor the profile during the approach to the first bin, before
            # the driver's timed jump. The stick is already held right.
            if until_approach and s.phase == "goto" and x >= 48 and s.stick == "right":
                t.log(f"reached fence-approach vblank={v} x={x} y=${y:02X}")
                return True
        elif goals[k] in ("life-lost", "game-over"):
            s.walk_ground(x, y, mot)
            note = ""
        else:
            s.set("centre")
            note = ""
        print(f"n={n} goal={goals[k]} {s.phase} stick={s.stick} x={x} y=${y:02X} "
              f"motion=${mot:02X} mode=${mode:02X} lives={lives} dropped={dropped} {note}".rstrip(),
              file=out, flush=True)
        g.cmd(f"condition {bp} g_vbiCount >= {v + 1}")
        try:
            got = g.cmd("continue", timeout=A.WAIT)
        except TimeoutError:
            t.log(f"hung vblank={v}")
            return False
        pc = g.pc()
        if pc == stop_exit:
            kind = g.value("*(unsigned short *)&rt_stop")
            why = g.cmd("print *(char **)((char *)&rt_stop + 8)")
            t.log(f"stopped kind={kind} vblank={g.value('g_vbiCount')} {why}")
            return False
        for name, b in list(t.armed.items()):
            if f"Breakpoint {b}," in got:
                t.reach(name, g.value("g_vbiCount"))
        if pc != vbi_addr and not any(f"Breakpoint {b}," in got for b in t.armed.values()):
            # a state's breakpoint (reached and deleted above): run on to the next VBI
            continue


if __name__ == "__main__":
    sys.exit(main())
