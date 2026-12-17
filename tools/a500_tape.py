#!/usr/bin/env python3
"""A reference tape on the A500 setup: its input through FS-UAE's harness, its states by the
translated program's labels and the guest memory (make test-input, docs/runtime.md "Input").

usage: a500_tape.py TAPE STOPS OUT [--run N] [--without CONTROL] [--limit STATE+N]
                   [--present NAME:DIR]

Run by amiga/diag_run.sh as its DRIVER, which gives DEBUG_PORT, ALLEYCAT_RUN, ALLEYCAT_ELF and
GDB. TAPE is an input script of reference/input/ (docs/reference-loop.md), STOPS the states of
reference/states.txt to reach, comma-separated. Writes OUT, one line per record:

  reached NAME vblank=V          a state reached, at the V-th vertical blank of the program
  missed NAME                    a state not reached (the run ended first)
  report LINE                    the program's report (out.txt), after the quit
  ALLEYCAT_PRESENT NAME ...      the frame dumped (--present), amiga/boot.gdb's record
  present-missed NAME            no VBI fit the dump (--present)
  stopped kind=K vblank=V NAME   a runtime stop (rt_stop), then no quit
  hung vblank=V ...              no stop came within WAIT seconds of a continue, then no quit
  end vblank=V rc=RC             the run's end and the program's return code

- **Time** is the program's vertical blanks (g_vbiCount). An event at STATE+N applies N vertical
  blanks after the one at which STATE was reached: a reference frame is one Amiga VBI, so the
  OS VBI's counts (ATRACT, the keyboard's delays) keep their relation to the script, and the
  game's passes, an NTSC frame's each vertical blank (O6), keep theirs.
- **Input**: `start`, `select` and `option` are F1, F2 and F3; `key` an Atari key code (atari800's
  AKEY_ codes are KBCODE's), by its Amiga key (src/platform/amiga/Input.cpp's map); `shift` and
  `control` the left SHIFT and CTRL; `joy0` the directions of the joystick in port 1 and
  `trig0` its fire button (JOY2_ events). Each goes to the emulated hardware (`monitor key`,
  `monitor input`), never into guest memory: the stub drops writes, and the input must cross
  the Amiga's CIA and JOY1DAT as a user's does.
- **States**: `pc` by a breakpoint at the translated label `g_XXXX` (the game image; `b_XXXX`
  for the boot image's), armed once its prerequisite is reached, with a count by `ignore`;
  `ram` by reading the guest memory at the VBI, every 8 VBIs while one is armed. `frame` and
  `write` states are refused: they are the reference's frame count and chip writes.
- The run advances by `continue` only, to the next breakpoint: the armed states' labels and
  `rt_vbi_service` when the next event or poll is due (a condition on g_vbiCount); `monitor
  fields` would run through the breakpoints.
- After the stops and the events, --run N more VBIs; then the left mouse button (the program's
  quit), and the report from out.txt. --limit STATE+N: the last stop must come within N VBIs of
  STATE, else it is missed. --without CONTROL drops the script's events of that control (the
  controls of make test-input).
- --present NAME:DIR, after the run and before the quit: amiga/boot.gdb's dump of the title for
  another screen (tools/amiga_alley.sh). At each VBI the guest memory goes to
  DIR/present-NAME-ram.bin; at the first VBI, from the second on and within 120, whose presenter
  converted nothing and was not late, with the list on show requesting n > 0 DLIs, n delivered
  in each of the last two frames (by copper interrupt or evaluated, T17), n latched in the
  input it was built from, and a read-set byte kept in the frame shown, the copper list on
  show, its planes, sprite blocks and DLI lines go to DIR/present-NAME-*.bin: every slot on show then comes from the memory dumped at that VBI's
  start; the keeps' read-set bytes kept and put back for a DLI in the frame shown (the one
  that ran before that VBI's predecessor) go to the record as ALLEYCAT_KEEPS NAME kept=K
  back=B. Then the real video: at the next vertical sync (`monitor fields 1`, a parked stop),
  where the hardware takes COP1LC for the field that starts, the list on show goes to
  DIR/present-NAME-video-*.bin, and that field's FS-UAE profile to present-NAME-field.bin (its
  screenshot). DIR is relative to amiga/ (gdb's directory) and has no space in it.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, os.environ.get("AMIGA_PYLIB", os.path.expanduser("~/.local/share/amiga/pylib")))
from amigaxdev.gdbserve import _Reader, require_harness  # noqa: E402

SENTINEL = "@@ALLEYCAT-TAPE@@"
POLL = 8
SPAN = 256      # the most VBIs one continue runs, so that WAIT bounds a lost stop
WAIT = 120      # seconds a continue waits for its stop (256 VBIs take under 20 in warp)
CONSOLE = {"start": 0x50, "select": 0x51, "option": 0x52, "shift": 0x60, "control": 0x63}
# Atari KBCODE (atari800's AKEY_) -> Amiga raw key: Input.cpp's kAtariKeys, inverted
ATARI_KEYS = {0x3F: 0x20, 0x15: 0x35, 0x12: 0x33, 0x3A: 0x22, 0x2A: 0x12, 0x38: 0x23, 0x3D: 0x24,
              0x39: 0x25, 0x0D: 0x17, 0x01: 0x26, 0x05: 0x27, 0x00: 0x28, 0x25: 0x37, 0x23: 0x36,
              0x08: 0x18, 0x0A: 0x19, 0x2F: 0x10, 0x28: 0x13, 0x3E: 0x21, 0x2D: 0x14, 0x0B: 0x16,
              0x10: 0x34, 0x2E: 0x11, 0x16: 0x32, 0x2B: 0x15, 0x17: 0x31, 0x32: 0x0A, 0x1F: 0x01,
              0x1E: 0x02, 0x1A: 0x03, 0x18: 0x04, 0x1D: 0x05, 0x1B: 0x06, 0x33: 0x07, 0x35: 0x08,
              0x30: 0x09, 0x0C: 0x44, 0x34: 0x41, 0x21: 0x40, 0x1C: 0x45, 0x2C: 0x42, 0x0E: 0x0B,
              0x0F: 0x0C, 0x20: 0x38, 0x22: 0x39, 0x26: 0x3A, 0x02: 0x29}
DIRS = {"centre": (), "up": ("UP",), "down": ("DOWN",), "left": ("LEFT",), "right": ("RIGHT",),
        "upleft": ("UP", "LEFT"), "upright": ("UP", "RIGHT"), "downleft": ("DOWN", "LEFT"),
        "downright": ("DOWN", "RIGHT")}


class Gdb(_Reader):
    """gdb on the ELF before `target remote`, so that the stub's section offsets relocate the
    symbols (amigaxdev's Gdb connects first, and a later `file` is not relocated)."""

    def __init__(self, port: int, run: str, elf: str, gdb: str):
        home = os.path.join(run, "gdbhome")
        os.makedirs(home, exist_ok=True)
        env = dict(os.environ, HOME=home, XDG_CACHE_HOME=home)
        self.sent = SENTINEL
        self.p = subprocess.Popen([gdb, "-q", "-nx", elf], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                  bufsize=0)
        self.buf = b""
        for c in ("set pagination off", "set confirm off", "set height 0", "set width 0",
                  "set remotetimeout 120"):
            self.cmd(c)
        out = self.cmd(f"target remote 127.0.0.1:{port}", timeout=90)
        if "Remote debugging" not in out:
            raise SystemExit(f"a500_tape: gdb did not connect: {out}")

    def cmd(self, text: str, timeout: float = 60) -> str:
        self.p.stdin.write((text + f"\necho {self.sent}\\n\n").encode())
        return self.read_until(self.sent, timeout).replace("(gdb) ", "").strip()

    def value(self, expr: str) -> int:
        out = self.cmd(f"print/d {expr}")
        m = re.search(r"= (-?\d+)", out)
        if not m:
            raise SystemExit(f"a500_tape: gdb cannot read {expr}: {out}")
        return int(m.group(1))

    def pc(self) -> int:
        return self.value("$pc") & 0xFFFFFFFF


def states() -> dict:
    out = {}
    for ln in (REPO / "reference/states.txt").read_text().splitlines():
        ln = ln.split("#", 1)[0].split()
        if not ln:
            continue
        after = None
        if ln[-1].startswith("after="):
            after = ln.pop()[6:]
        out[ln[0]] = {"kind": ln[1], "args": ln[2:], "after": after}
    return out


def script(path: Path, without: set) -> list:
    events = []
    for ln in path.read_text().splitlines():
        ln = ln.split("#", 1)[0].split()
        if not ln:
            continue
        when, control, value = ln
        if "+" not in when:
            raise SystemExit(f"a500_tape: {path.name}: {when}: only STATE+N events run on the A500")
        st, n = when.split("+")
        if control not in without:
            events.append({"state": st, "n": int(n), "control": control, "value": value})
    return events


def number(s: str) -> int:
    return int(s[1:], 16) if s.startswith("$") else int(s)


class Tape:
    def __init__(self, g: Gdb, st: dict, events: list, stops: list, out):
        self.g, self.st, self.events, self.out = g, st, events, out
        self.stops = stops
        need = set(stops) | {e["state"] for e in events}
        todo = list(need)
        while todo:
            n = todo.pop()
            if n not in st:
                raise SystemExit(f"a500_tape: no state {n} in reference/states.txt")
            if st[n]["kind"] not in ("pc", "ram"):
                raise SystemExit(f"a500_tape: {n} is a {st[n]['kind']} state, which the A500 "
                                 "cannot reach")
            a = st[n]["after"]
            if a and a not in need:
                need.add(a)
                todo.append(a)
        self.need = need
        self.reached: dict[str, int] = {}
        self.armed: dict[str, int] = {}          # pc state -> its breakpoint's number
        self.held: list[tuple[str, str]] = []
        self.vbi_bp = None

    def log(self, line: str) -> None:
        print(line, flush=True)
        self.out.write(line + "\n")
        self.out.flush()

    def ready(self, n: str) -> bool:
        a = self.st[n]["after"]
        return n not in self.reached and (a is None or a in self.reached)

    def arm(self) -> None:
        for n in sorted(self.need):
            s = self.st[n]
            if s["kind"] != "pc" or n in self.armed or not self.ready(n):
                continue
            addr = number(s["args"][0])
            label = f"b_{addr:04X}" if n in ("boot-loader",) else f"g_{addr:04X}"
            out = self.g.cmd(f"break *{label}")
            m = re.search(r"Breakpoint (\d+)", out)
            if not m:
                raise SystemExit(f"a500_tape: no label {label} for {n}: {out}")
            self.armed[n] = int(m.group(1))
            count = int(s["args"][1]) if len(s["args"]) > 1 else 1
            if count > 1:
                self.g.cmd(f"ignore {self.armed[n]} {count - 1}")

    def reach(self, n: str, v: int) -> None:
        self.reached[n] = v
        self.log(f"reached {n} vblank={v}")
        if n in self.armed:
            self.g.cmd(f"delete {self.armed.pop(n)}")

    def ram_ok(self, n: str) -> bool:
        addr, op, val = self.st[n]["args"]
        v = self.g.value(f"*(unsigned char *)(rt_guest + {number(addr)})")
        val = number(val)
        return v == val if op == "=" else v != val if op == "!=" else bool(v & val)

    def due(self) -> list:
        return [e for e in self.events if not e.get("done") and e["state"] in self.reached]

    def send(self, kind: str, name: str, pressed: bool) -> None:
        out = self.g.cmd(f"monitor {kind} {name} {int(pressed)}")
        if "rror" in out:
            raise SystemExit(f"a500_tape: monitor {kind} {name}: {out}")
        h = (kind, name)
        if pressed and h not in self.held:
            self.held.append(h)
        if not pressed and h in self.held:
            self.held.remove(h)

    def apply(self, e: dict) -> None:
        c, v = e["control"], e["value"]
        if c in CONSOLE:
            self.send("key", f"{CONSOLE[c]:02x}", v == "down")
        elif c == "trig0":
            self.send("input", "JOY2_FIRE_BUTTON", v == "down")
        elif c == "joy0":
            want = {f"JOY2_{d}" for d in DIRS[v]}
            for d in ("UP", "DOWN", "LEFT", "RIGHT"):
                name = f"JOY2_{d}"
                if (("input", name) in self.held) != (name in want):
                    self.send("input", name, name in want)
        elif c == "key":
            for h in [h for h in self.held if h[0] == "key" and h[1] not in
                      {f"{x:02x}" for x in CONSOLE.values()}]:
                self.send(*h, False)
            if v != "none":
                code = number(v)
                if code not in ATARI_KEYS:
                    raise SystemExit(f"a500_tape: key {v}: not in the Amiga keyboard map")
                self.send("key", f"{ATARI_KEYS[code]:02x}", True)
        else:
            raise SystemExit(f"a500_tape: control {c}: not an A500 input")
        e["done"] = True

    def run(self, extra: int, limit: tuple | None, max_vbi: int) -> int:
        g = self.g
        stop_exit = g.value("(long)&stop_exit") & 0xFFFFFFFF
        vbi_addr = g.value("(long)&rt_vbi_service") & 0xFFFFFFFF
        end_at = None
        while True:
            self.arm()
            v = g.value("g_vbiCount")
            pending = [n for n in self.stops if n not in self.reached]
            todo = [e for e in self.events if not e.get("done")]
            if not pending and not todo:
                if end_at is None:
                    end_at = v + extra
                if v >= end_at:
                    return v
            if limit and limit[0] in self.reached and v > self.reached[limit[0]] + limit[1]:
                return v
            if v > max_vbi:
                return v
            # the next due time: an event, a poll of an armed ram state, the run's end
            times = [self.reached[e["state"]] + e["n"] for e in self.due()]
            if any(self.st[n]["kind"] == "ram" and self.ready(n) for n in self.need):
                times.append(v + POLL)
            if end_at is not None:
                times.append(end_at)
            if limit and limit[0] in self.reached:
                times.append(self.reached[limit[0]] + limit[1] + 1)
            times.append(max_vbi + 1)
            due = max(min(times + [v + SPAN]), v + 1)
            if self.vbi_bp is None:
                out = g.cmd("break rt_vbi_service")
                self.vbi_bp = int(re.search(r"Breakpoint (\d+)", out).group(1))
                # a runtime stop: the game waits there for the quit, which never comes
                g.cmd("break *stop_exit")
            g.cmd(f"condition {self.vbi_bp} g_vbiCount >= {due}")
            try:
                out = g.cmd("continue", timeout=WAIT)
            except TimeoutError:
                # the stub sent no stop: the harness lost it, or the guest stopped taking VBIs
                self.log(f"hung vblank={v} no stop within {WAIT}s of continuing to {due}")
                return -1
            pc = g.pc()
            v = g.value("g_vbiCount")
            if pc == stop_exit:
                kind = g.value("*(unsigned short *)&rt_stop")
                name = g.cmd("print *(char **)((char *)&rt_stop + 8)")
                self.log(f"stopped kind={kind} vblank={v} {name}")
                return -1
            hit = [n for n, b in self.armed.items() if f"Breakpoint {b}," in out]
            for n in hit:
                self.reach(n, v)
            if pc == vbi_addr:
                for n in sorted(self.need):
                    if self.st[n]["kind"] == "ram" and self.ready(n) and self.ram_ok(n):
                        self.reach(n, v)
                for e in self.due():
                    if self.reached[e["state"]] + e["n"] <= v:
                        self.apply(e)
            elif not hit:
                raise SystemExit(f"a500_tape: stopped at {pc:#x} for no armed reason: {out}")

    def present(self, name: str, d: str) -> bool:
        g = self.g
        stop_exit = g.value("(long)&stop_exit") & 0xFFFFFFFF
        g.cmd("delete")
        g.cmd("break rt_vbi_service")
        g.cmd("break *stop_exit")
        stats = "((char *)&g_presentStats)"
        prev = None
        keeps = []      # the keeps' (kept, back) at each VBI: the frame shown ran between the last two
        for k in range(120):
            keeps.append((g.value("g_keepStats.kept"), g.value("g_keepStats.back")))
            gm = g.value("*(unsigned int *)&rt_guest") & 0xFFFFFFFF
            g.cmd(f"dump binary memory {d}/present-{name}-ram.bin {gm} {gm + 0x10000}")
            c0 = g.value(f"*(unsigned int *)({stats} + 4)")
            l0 = g.value("g_vbiLate")
            g.cmd("continue", timeout=600)
            if g.pc() == stop_exit:
                v = g.value("g_vbiCount")
                kind = g.value("*(unsigned short *)&rt_stop")
                why = g.cmd("print *(char **)((char *)&rt_stop + 8)")
                self.log(f"stopped kind={kind} vblank={v} {why}")
                return False
            n = g.value(f"*(unsigned short *)({stats} + 10)")
            # Service finishes the previous frame's DLIs after this breakpoint. The
            # frozen input counts one frame, even when evaluations straddle the stop.
            latched = g.value("(rt_present_cur == &g_presentIn[0] ? g_presentIn[1] : "
                              "g_presentIn[0]).dlis")
            if (k >= 1 and n > 0 and g.value(f"*(unsigned int *)({stats} + 4)") == c0 and
                    g.value("g_vbiLate") == l0 and prev == n and latched == n and
                    keeps[-1][0] > keeps[-2][0]):
                break
            prev = latched
        else:
            self.log(f"present-missed {name}")
            return False
        shown = self.dump_list(name, d)
        if len(keeps) >= 2:
            self.log(f"ALLEYCAT_KEEPS {name} kept={keeps[-1][0] - keeps[-2][0]} "
                     f"back={keeps[-1][1] - keeps[-2][1]}")
        dl = g.value(f"(long)((char *)&'(anonymous namespace)::s_listDli' + 32 * {shown})")
        dn = g.value(f"(long)((char *)&'(anonymous namespace)::s_listDlis' + {shown})")
        g.cmd(f"dump binary memory {d}/present-{name}-dlicount.bin {dn} {dn + 1}")
        g.cmd(f"dump binary memory {d}/present-{name}-dlilines.bin {dl} {dl + 32}")
        # the real video: parked at the next vertical sync (`monitor fields 1`), where the
        # hardware takes COP1LC, which displayShow alone writes, for the field that starts, the
        # list on show is that field's; a profile from the parked stop traces exactly that field
        g.cmd("delete")
        g.cmd("monitor fields 1", timeout=600)
        self.dump_list(f"{name}-video", d)
        g.cmd(f'monitor profile 1 "" "{d}/present-{name}-field.bin"', timeout=600)
        return True

    def dump_list(self, name: str, d: str) -> int:
        """The copper list on show, the converted planes, its own planes and its sprite blocks
        to DIR/present-NAME-*.bin, and
        the record; returns the list's index."""
        g = self.g
        stats = "((char *)&g_presentStats)"
        shown = g.value(f"*(unsigned short *)({stats} + 18)")
        cop = g.value(f"*(unsigned int *)((char *)&g_present + 40 + 4 * {shown})") & 0xFFFFFFFF
        planes = g.value("*(unsigned int *)((char *)&g_present + 76)") & 0xFFFFFFFF
        own = g.value(f"*(unsigned int *)((char *)&g_present + 16 + 4 * {shown})") & 0xFFFFFFFF
        spr = g.value(f"*(unsigned int *)((char *)&g_present + 64 + 4 * {shown})") & 0xFFFFFFFF
        own_size = 3 * 42 * (g.value("*(unsigned short *)((char *)&g_present + 80)") & 0xFFFF)
        rec = {k: g.value(e) & 0xFFFFFFFF for k, e in (
            ("frames", f"*(unsigned int *){stats}"), ("converted", f"*(unsigned int *)({stats} + 4)"),
            ("requests", f"*(unsigned short *)({stats} + 10)"),
            ("dlis", "(g_dliCount + g_dliEvaluated)"), ("vblanks", "g_vbiCount"))}
        self.log(f"ALLEYCAT_PRESENT {name} copper={cop} planes={planes} own={own} sprites={spr} "
                 + " ".join(f"{k}={v}" for k, v in rec.items()))
        for part, a, n in (("copper", cop, 8192), ("planes", planes, 30240), ("own", own, own_size),
                           ("sprites", spr, 7744)):
            g.cmd(f"dump binary memory {d}/present-{name}-{part}.bin {a} {a + n}")
        return shown

    def quit(self, run: Path) -> None:
        g = self.g
        for h in list(reversed(self.held)):
            self.send(*h, False)
        g.cmd("delete")
        g.cmd("break *stop_exit")
        self.send("input", "JOY1_FIRE_BUTTON", True)
        g.cmd("continue", timeout=600)
        self.send("input", "JOY1_FIRE_BUTTON", False)
        g.cmd("delete")
        quit_txt, out_txt = run / "dh1/quit.txt", run / "dh1/out.txt"
        for _ in range(60):
            if quit_txt.exists() and quit_txt.read_text().strip():
                break
            g.cmd("monitor fields 50", timeout=600)
        if out_txt.exists():
            for ln in out_txt.read_text().splitlines():
                self.log(f"report {ln}")
        rc = quit_txt.read_text().split()[-1] if quit_txt.exists() else "none"
        self.log(f"end rc={rc}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tape")
    ap.add_argument("stops")
    ap.add_argument("out", type=Path)
    ap.add_argument("--run", type=int, default=0)
    ap.add_argument("--limit")
    ap.add_argument("--without", action="append", default=[])
    ap.add_argument("--max-vbi", type=int, default=12000)
    ap.add_argument("--present")
    a = ap.parse_args(argv)
    st = states()
    events = [] if a.tape == "-" else script(REPO / "reference/input" / a.tape, set(a.without))
    stops = a.stops.split(",")
    limit = None
    if a.limit:
        s, n = a.limit.split("+")
        limit = (s, int(n))
    run = Path(os.environ["ALLEYCAT_RUN"])
    if not run.is_absolute():
        run = REPO / "amiga" / run
    g = Gdb(int(os.environ["DEBUG_PORT"]), str(run), os.environ["ALLEYCAT_ELF"],
            os.environ.get("GDB", "m68k-amiga-elf-gdb"))
    require_harness(g, "key", "input", "fields")
    with open(a.out, "w") as out:
        t = Tape(g, st, events, stops, out)
        t0 = time.time()
        v = t.run(a.run, limit, a.max_vbi)
        for n in stops:
            if n not in t.reached:
                t.log(f"missed {n}")
        t.log(f"ran vblank={v} seconds={time.time() - t0:.0f}")
        if v >= 0 and a.present:
            name, d = a.present.split(":", 1)
            if not t.present(name, d):
                v = -1
        if v >= 0:
            t.quit(run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
