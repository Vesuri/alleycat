#!/usr/bin/env python3
"""The pacing rows and the guest clock's services (`make test-pace`, docs/translator-design.md
T15, T16; docs/runtime.md "Pacing").

usage: pace_diff.py CAPDIR LIB RAM [--cases N] [--plant NAME] [--expect-fail] [--tmp DIR]

CAPDIR is the map's image captures, LIB src/runtime/clock.cpp built for the host with
tests/pace_shim.cpp, RAM a guest RAM dump in the alley (the boot tape's `play` state).

- **The rows against the code they replace**, on the host 68000 core: the program with its HLE
  rows and without them (translator/hle.py), assembled with the runtime's own pacing and wait
  entries cut from src/runtime/entries.s, and the clock's C functions (LIB) behind the clock
  entries' stubs on both sides. From the same state:
  - `pace_alley` from `$55FB` to `$560F`: X of 0 to 255 (0 for 256 turns), the clock and K at
    random, RAM from RAM with `$66BA`'s state bytes at random. The calls of `$66BA` (X and a5
    at each), A, X, a5, S and the 64 KB of memory must be equal, and some cases must call it;
    the row counts one pass (rt_passes).
  - `pace_room` from `$1E40` to `$1E44`: every A, with C at random: X, A, a5 and C; the row
    counts one pass.
  - `pace_fishbowl` from `$868D` to `$8690`: every X (0 for 256 turns), with C at random: X, A,
    a5 and C; the row counts one pass.
  - The hooks (`$5726`, and the alley's, rooms' and fishbowl's exits): from the hook's
    instruction to the next leader, with a3 above a5 the same registers and memory as without
    the row, and no wait called; with a3 at or below a5, the wait called once. At `$5726` the
    title's attract counter is 0 there, so that the skip runs no pass.
  - `pace_title`'s skip (`rt_hle_skip_title`): the counter, the trigger, the last trigger, the
    stick and the console keys at random around their idle values (every eighth case a trigger
    edge, the rest idle), and a3 - a5 at random. The
    row's program from `$5726` to its pass's call of `$5777` against k + 1 such calls of the
    program without it, k the passes the skip should run (at most the counter, at most a3 - a5
    over a pass's counted cycles, 0 unless the pass is idle): A, X, Y, S, a5 (a wait's fold
    added back) and the 64 KB of memory, INTENA $C000 after; some cases must skip, some by
    each bound. CONSOL's input is a byte of its own here (the inline model has it on its latch).
  - The wait entries themselves: d0, d1, d2-d4 and C kept, a5 0 after, a3 the limit
    rt_clock_wait returns, which got a5 and the row's number.
- **The clock's C functions** against their definitions (LIB): `timeScale` exact against
  Python's integers; VCOUNT; RANDOM against the 17-bit polynomial as a bit recurrence
  (s[n+17] = s[n] ^ s[n+5] from all ones, atari800's sequence) and $FF with SKCTL's low bits
  clear; WSYNC to the next line's start; the wait's policy: guest time ahead spins to it,
  behind past one NTSC frame drops the rest, a fold with the row's K, a limit that never lets
  guest time pass real time unchecked, guest time set to real time entering a paced screen and
  after 4 VBIs without a wait; VCOUNT in the deferred VBI and in a DLI is a loud stop, WSYNC in a
  DLI too, and WSYNC in the deferred VBI moves nothing;
  RANDOM there is the delivery's guest time plus the real time since; an HPOS or SIZE write in
  main code goes to its line, the deferred VBI's to the frame's top, a DLI's to neither; the
  rates' sums (T16 point 7) over consecutive waits of the alley's row: the real time, the guest
  time the code ran and the passes, with stretches broken by a room's wait or the unpaced rule.

--plant NAME runs with one deliberate error in the cut runtime text or the translator: each must
fail (tools/pace_check.sh, which also plants clock.cpp). --expect-fail inverts the exit.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import random
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
import m68k_blocks as B  # noqa: E402
import m68k_core as M  # noqa: E402
import m68k_diff as D  # noqa: E402
from translator import chips, hle as H  # noqa: E402

ENTRIES = REPO / "src/runtime/entries.s"
CLOCK = REPO / "src/runtime/clock.cpp"
DEFINED = ("rt_hle_pace_alley", "rt_hle_pace_room", "rt_hle_pace_fishbowl", "rt_hle_wait_alley",
           "rt_hle_wait_room", "rt_hle_wait_title", "rt_hle_wait_fishbowl", "rt_hle_skip_title")
CALLS = ("rt_clock_alley", "rt_clock_wait", "rt_clock_spin")
FRAME, LINE, POLY = 29868, 114, 131071
PASSES = D.STATE + 0xC0
ALLEY_FRAME = D.STATE + 0xA4    # rt_alley_frame's 20 bytes
PACE = D.STATE + 0x50           # g_pace, whose calls66ba (+64) only the turns without C count
CONSOL_IN = D.STATE + 0xE0      # rt_in_consol, apart from CONSOL's latch (the guest's $D01F)
STATE_66BA = (0x9997, 0x9998, 0x9999, 0x999A, 0x9801)
# clock.cpp's PaceStats (runtime.h), as pace_stats copies it: its per-row arrays kPaceRows long
ROWS = len(H.WAIT_ROW)
ST_SPINS, ST_DROPPED = ROWS, 2 * ROWS
ST_66BA = 4 * ROWS
ST_RATE_REAL = 4 * ROWS + 6
ST_RATE_GUEST, ST_RATE_PASSES = ST_RATE_REAL + ROWS, ST_RATE_REAL + 2 * ROWS
ST_WORDS = ST_RATE_REAL + 3 * ROWS + 1
S = 0xF0
# pace_title's idle pass (translator/hle.py TITLE_IDLE): the attract counter, the trigger
# (STRIG0), the last trigger, the stick (STICK0)
COUNTER, TRIG, LAST, STICK = 0x9913, 0x0284, 0x9917, 0x0278

# --plant NAME: (where, old, new)
PLANTS = {
    "room-bound": ("asm", "\tcmpi.b\t#$80,d1\n", "\tcmpi.b\t#$7f,d1\n"),
    "alley-x": ("asm", "\tsub.b\td6,d1\n\trts\n", "\tsub.b\td7,d1\n\trts\n"),
    "wait-carry": ("asm", "\tlsr.b\t#1,d6\t\t\t; X back\n", "\tlsr.b\t#2,d6\t\t\t; X back\n"),
    "spin-window": ("asm", "\tmovem.l\t(a7),d0-d1\t\t; A and X\n", "\tmoveq\t#0,d0\n"),
    "room-pass": ("asm", "rt_passes+4,a0\t\t; a room's pass (T16 point 7)\n\taddq.l\t#1,a0\n",
                  "rt_passes+4,a0\t\t; a room's pass (T16 point 7)\n\taddq.l\t#2,a0\n"),
    "fishbowl-256": ("asm", "\tmove.w\t#256,d6\n", "\tmove.w\t#255,d6\n"),
    "fishbowl-pass": ("asm",
                      "rt_passes+12,a0\t\t; a fishbowl pass (T16 point 7)\n\taddq.l\t#1,a0\n",
                      "rt_passes+12,a0\t\t; a fishbowl pass (T16 point 7)\n\taddq.l\t#2,a0\n"),
    "alley-turn": ("hle", None, None),
    "skip-counter": ("asm", "\tcmp.w\td0,d7\n\tbls.s\t.m\n", "\tcmp.w\td0,d7\n\tbra.s\t.m\n"),
    "skip-real": ("asm", "\tdivu.w\td2,d7\t\t\t; the passes real time has reached\n",
                  "\tlsr.l\t#4,d7\n"),
    "skip-x": ("asm", "\tcmpi.w\t#1,d7\n\tbeq.s\t.x\n", "\tcmpi.w\t#1,d7\n"),
    "skip-edge": ("asm", "\tbne.w\t.out\t\t\t; pressed now, up before: an edge\n", ""),
    "skip-cycles": ("hle", None, None),
}


@contextlib.contextmanager
def patched(d: dict, key, value):
    old = d[key]
    d[key] = value
    try:
        yield
    finally:
        d[key] = old


class Lib:
    def __init__(self, path: Path):
        self.l = ctypes.CDLL(str(path))
        self.l.pace_call.restype = ctypes.c_char_p
        self.l.pace_call.argtypes = [ctypes.c_int] + [ctypes.c_uint32] * 4 + [
            ctypes.POINTER(ctypes.c_uint32)]
        self.l.pace_set.argtypes = [ctypes.c_uint32, ctypes.c_uint16, ctypes.c_uint32,
                                    ctypes.c_uint32, ctypes.c_uint16, ctypes.c_uint8,
                                    ctypes.c_uint8]
        self.l.pace_scale.argtypes = [ctypes.c_int32, ctypes.c_uint32,
                                      ctypes.POINTER(ctypes.c_uint32)]
        self.l.pace_random_at.restype = ctypes.c_uint8
        self.l.pace_vcount_at.restype = ctypes.c_uint8
        self.l.pace_delivery.argtypes = [ctypes.c_uint32, ctypes.c_uint16]
        self.l.pace_pm.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint8,
                                   ctypes.c_uint8, ctypes.POINTER(ctypes.c_int)]
        self.l.pace_col.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_int)]
        self.l.pace_sound.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint8,
                                      ctypes.c_uint8, ctypes.POINTER(ctypes.c_uint32)]
        self.l.pace_coll.restype = ctypes.c_char_p
        self.l.pace_coll.argtypes = [ctypes.c_int, ctypes.c_uint32, ctypes.c_uint32,
                                     ctypes.c_uint32, ctypes.c_uint8, ctypes.c_uint8,
                                     ctypes.POINTER(ctypes.c_int)]
        self.l.pace_coll_next.restype = ctypes.c_uint32
        self.l.pace_access_lines.argtypes = [ctypes.POINTER(ctypes.c_uint32), ctypes.c_int, ctypes.POINTER(ctypes.c_uint8)]
        self.l.pace_coll_set_next.argtypes = [ctypes.c_uint32]

    def coll(self, which: int, a5: int, b: int = 0, c: int = 0, vbi: int = 0, dli: int = 0):
        out = (ctypes.c_int * 6)()
        stop = self.l.pace_coll(which, a5 & 0xFFFFFFFF, b, c, vbi, dli, out)
        return [v & 0xFFFFFFFF if k == 4 else v for k, v in enumerate(out)], \
            stop.decode() if stop else None

    def set(self, g=(0, 0), k16=0x10000, real=(0, 0), skctl=3, in_vbi=0):
        self.l.pace_set(g[0] & 0xFFFFFFFF, g[1], k16, real[0] & 0xFFFFFFFF, real[1], skctl,
                        in_vbi)

    def get(self) -> list[int]:
        out = (ctypes.c_uint32 * 8)()
        self.l.pace_get(out)
        return list(out)

    def passes(self) -> list[int]:
        out = (ctypes.c_uint32 * ROWS)()
        self.l.pace_passes(out)
        return list(out)

    def stats(self) -> list[int]:
        out = (ctypes.c_uint32 * ST_WORDS)()
        if self.l.pace_stats_size() != 4 * ST_WORDS:
            raise SystemExit(f"pace: PaceStats is {self.l.pace_stats_size()} bytes, the test "
                             f"reads {4 * ST_WORDS}")
        self.l.pace_stats(out)
        return list(out)

    def call(self, which: int, a=0, b=0, c=0, d=0) -> tuple[int, str | None]:
        v = ctypes.c_uint32(0)
        stop = self.l.pace_call(which, a & 0xFFFFFFFF, b & 0xFFFFFFFF, c, d, ctypes.byref(v))
        return v.value, stop.decode() if stop else None

    def scale(self, c: int, k16: int) -> tuple[int, int]:
        out = (ctypes.c_uint32 * 2)()
        self.l.pace_scale(c, k16, out)
        return out[0], out[1]


def runtime_text(plant: str | None) -> str:
    src = ENTRIES.read_text()
    a = src.index("; pace_alley (translator/hle.py)")
    end = "\tWAIT\trt_hle_wait_fishbowl,3\n"
    # rt_hle_pace_room and rt_hle_pace_fishbowl count their passes in rt_passes + 4 and + 12
    # (clock.cpp's): here free longs of the core's state page. rt_alley_frame stays zero there,
    # no frame, so that every pace_alley read goes to rt_clock_alley (LIB); the turns without C
    # are tests/clock_fast_diff.py's.
    text = (f"rt_passes\tequ\t${PASSES:x}\nrt_alley_frame\tequ\t${ALLEY_FRAME:x}\n"
            f"g_pace\tequ\t${PACE:x}\n" + src[a:src.index(end) + len(end)])
    p = PLANTS.get(plant or "")
    if p and p[0] == "asm":
        if text.count(p[1]) != 1:
            raise SystemExit(f"pace: the plant's text occurs {text.count(p[1])} times")
        text = text.replace(p[1], p[2])
    return text


def k_of(name: str) -> int:
    return int(re.search(rf"\b{name} = (\d+)", CLOCK.read_text()).group(1))


class Side:
    """One program on the host 68000 core, the clock entries behind LIB."""

    def __init__(self, pg: B.Program, lib: Lib):
        self.pg, self.lib = pg, lib
        c = self.c = M.Core()
        c.map(0, 0x100000)
        c.map(D.GUEST, 0x10000)
        c.map(D.CODE, 0x400000)
        c.write(D.CODE, pg.code)
        self.calls: list[tuple] = []
        self.waits: list[tuple] = []
        self.keeps: list[int] = []          # the guest addresses rt_keep was called with
        self.stop: str | None = None
        self.limit = 0
        self.spin = 0           # the calls of rt_clock_spin that answer "not yet"
        self.spins: list[dict] = []
        for n, a in pg.stub_at.items():
            c.write(a, b"\x4e\x75\x4e\x71")
            c.stubs[a] = self.stub(n)
        self.base_stubs = dict(c.stubs)

    def stub(self, name: str):
        lib, pg = self.lib, self.pg

        def gread(core, a):
            return core.read(D.GUEST + (a & 0xFFFF), 1)[0]

        def setb(core, reg, v):
            core.w(reg, (core.r(reg) & ~0xFF) | (v & 0xFF))

        def arg(core, k):
            return int.from_bytes(core.read(core.r("a7") + 4 + 4 * k, 4), "big")

        def timed(which):
            def fn(core):
                v, stop = lib.call(which, core.r("a5"), core.r("d6") & 0xFFFF)
                if stop:
                    self.stop = stop
                    return True
                if which != 2:
                    setb(core, "d7", v)
                return False
            return fn

        if name == "antic_r_vcount":
            return timed(0)
        if name == "pokey_r_random":
            return timed(1)
        if name == "antic_w_wsync":
            return timed(2)
        if name == "rt_clock_alley":
            def alley(core):
                v, _ = lib.call(4, arg(core, 0), arg(core, 1), arg(core, 2), arg(core, 3))
                core.w("d0", v)
                return False
            return alley
        if name == "rt_clock_wait":
            def wait(core):
                self.waits.append((arg(core, 0), arg(core, 1)))
                core.w("d0", self.limit)
                return False
            return wait
        if name == "rt_clock_spin":
            def spin(core):
                self.spins.append({r: core.r(r) for r in ("d0", "d1", "a3", "a5", "sr")})
                core.w("d0", 1 if len(self.spins) <= self.spin else 0)
                return False
            return spin
        if name == "rt_keep":           # the keeps (T17 point 4): no guest effect; recorded
            def keep(core):
                self.keeps.append((core.r("a1") - D.GUEST) & 0xFFFFFFFF)
                return False
            return keep
        if name.startswith("rt_hle_wait_"):
            def hook(core):
                self.waits.append((name, core.r("a5")))
                return False
            return hook
        if name in chips.all_entries():
            rw = name.split("_", 2)[1]

            def access(core):
                ret = int.from_bytes(core.read(core.r("a7"), 4), "big")
                n, a = pg.owner(ret)
                i = pg.prog.cfgs[n].insns[a]
                if rw == "r":
                    setb(core, "d7", gread(core, i.operand))
                else:
                    core.e.write(D.GUEST + i.operand, bytes([core.r("d7") & 0xFF]))
                return False
            return access

        def other(core):
            self.stop = f"reached {name}"
            return True
        return other

    def run(self, entry: int, stops: set[int], regs: dict, mem: bytes, sr: int,
            count: int = 200000, hits: dict | None = None, consol: int = 7) -> str | None:
        """hits: host addresses to stop at on their n-th arrival instead of their first."""
        c = self.c
        c.stubs = dict(self.base_stubs)
        for h in stops:
            c.stubs[h] = lambda core: True
        for h, n in (hits or {}).items():
            left = [n]

            def arrive(core, left=left):
                left[0] -= 1
                return left[0] == 0
            c.stubs[h] = arrive
        c.e.write(CONSOL_IN, bytes([consol]))
        h66 = self.pg.host.get(("game", 0x66BA))
        if h66 is not None and h66 not in stops:
            c.stubs[h66] = lambda core: (self.calls.append(
                (core.r("d1") & 0xFFFF, core.r("a5"))), False)[1]
        self.calls, self.waits, self.keeps, self.stop = [], [], [], None
        c.e.write(D.GUEST, bytes(mem))
        c.e.write(D.STATE, bytes(3))
        c.e.write(D.INTENA, b"\xc0\x00")
        for k, v in regs.items():
            c.w(k, v)
        sent = self.pg.stub_at["T_NRET"].to_bytes(4, "big")
        c.e.write(D.NATIVE - 4, sent)
        fault = c.run(entry, 0xFFFFF0, sr=sr, sp=D.NATIVE - 4, count=count)
        return self.stop or fault

    def state(self) -> dict:
        c = self.c
        return {"A": c.r("d0") & 0xFF, "X": c.r("d1") & 0xFFFF, "Y": c.r("d2") & 0xFFFF,
                "a5": c.r("a5"), "S": c.r("a4") - (D.GUEST + 0x101), "C": c.r("sr") >> 4 & 1,
                "N": c.r("d3") >> 7 & 1, "Z": int(c.r("d4") & 0xFF == 0),
                "mem": c.read(D.GUEST, 0x10000)}


class Check:
    def __init__(self):
        self.bad: list[str] = []
        self.n: dict[str, int] = {}

    def count(self, k: str, v: int = 1) -> None:
        self.n[k] = self.n.get(k, 0) + v

    def fail(self, text: str) -> None:
        self.count("bad")
        if len(self.bad) < 20:
            self.bad.append(text)


def regs(rng, x: int, a5: int, a3: int = 0xFFFFFFFF) -> dict:
    return {"d0": rng.getrandbits(24) << 8 | rng.getrandbits(8), "d1": x, "d2": rng.getrandbits(8),
            "d3": rng.getrandbits(8), "d4": rng.getrandbits(8), "d5": rng.getrandbits(32),
            "d6": rng.getrandbits(32), "d7": rng.getrandbits(32), "a3": a3, "a5": a5,
            "a4": D.GUEST + 0x101 + S, "a6": D.A6}


def live(pg, a: int) -> tuple:
    """The 6502 flags live at a row's exit, which the row must leave as the loop does (the
    rows' guard, translator/hle.py, refuses a replaced range with any live)."""
    return tuple(f for f in ("N", "Z", "C") if f in pg.prog.live["game"].live_in.get(a, ()))


def diff(a: dict, b: dict, keys) -> list[str]:
    out = []
    for k in keys:
        if a[k] != b[k]:
            if k == "mem":
                bad = [j for j in range(0x10000) if a[k][j] != b[k][j]]
                out.append("memory " + ", ".join(f"${j:04X} {a[k][j]:02X}/{b[k][j]:02X}"
                                                 for j in bad[:4]))
            else:
                out.append(f"{k} {a[k]:#x}/{b[k]:#x}")
    return out


def rows(hle_pg, plain_pg, lib: Lib, ram: bytes, cases: int, rng, ck: Check) -> None:
    hs, ps = Side(hle_pg, lib), Side(plain_pg, lib)
    kal, kro = k_of("kKAlley"), k_of("kKRoom")
    g = ("game",)
    # pace_alley
    for k in range(cases):
        x = rng.choice([0, 1, 2, 20, 20, 21, rng.randrange(256), rng.randrange(256)])
        a5 = rng.randrange(0, 60000)
        gt = (rng.getrandbits(32), rng.getrandbits(16))
        if k % 2:       # the read shortly before VCOUNT $41 (line 130), so turns reach it
            span = (x or 256) * 12 * kal >> 16
            t = rng.randrange(1 << 16) * FRAME + 130 * LINE - rng.randrange(0, span)
            gt = ((t - ((a5 - 4) * kal >> 16)) & 0xFFFFFFFF, gt[1])
        mem = bytearray(ram)
        for a in STATE_66BA:
            if rng.random() < 0.5:
                mem[a] = rng.getrandbits(8)
        rg = regs(rng, x, a5)
        out = []
        p0 = lib.passes()[0]
        for side in (hs, ps):
            lib.set(gt, kal)
            stop = side.run(side.pg.host[g + (0x55FB,)], {side.pg.host[g + (0x560F,)]}, rg, mem,
                            0x2700 | rng.getrandbits(1) << 4)
            out.append((stop, side.calls, side.state(), side.keeps))
            if side is hs:
                passes = lib.passes()[0] - p0
        (s1, c1, st1, k1), (s2, c2, st2, k2) = out
        name = f"pace_alley X={x} a5={a5} guest=${gt[0]:08X}.{gt[1]:04X}"
        if s1 or s2:
            ck.fail(f"{name}: stopped: row {s1}, loop {s2}")
            continue
        d = diff(st1, st2, ("A", "X", "a5", "S", "mem") + live(hle_pg, 0x560F))
        if c1 != c2:
            d.append(f"$66BA calls {c1[:3]} / {c2[:3]}")
        if k1 != k2:
            d.append(f"the keeps {k1[:4]} / {k2[:4]}")
        if passes != 1:
            d.append(f"the row counts {passes} passes, not 1")
        if d:
            ck.fail(f"{name}: " + "; ".join(d))
        ck.count("alley cases")
        ck.count("alley $66BA calls", len(c1))
        ck.count("alley cases calling $66BA", bool(c1))
        ck.count("alley keeps", len(k1))
    # pace_room: every A
    for a in range(256):
        a5 = rng.randrange(0, 60000)
        rg = regs(rng, rng.getrandbits(8), a5)
        rg["d0"] = rng.getrandbits(24) << 8 | a
        sr = 0x2700 | rng.getrandbits(1) << 4
        out = []
        p0 = int.from_bytes(hs.c.read(PASSES + 4, 4), "big")
        for side in (hs, ps):
            lib.set((0, 0), kro)
            stop = side.run(side.pg.host[g + (0x1E40,)], {side.pg.host[g + (0x1E44,)]}, rg,
                            ram, sr)
            out.append((stop, side.state()))
        passes = (int.from_bytes(hs.c.read(PASSES + 4, 4), "big") - p0) & 0xFFFFFFFF
        (s1, st1), (s2, st2) = out
        if s1 or s2:
            ck.fail(f"pace_room A=${a:02X}: stopped: row {s1}, loop {s2}")
            continue
        d = diff(st1, st2, ("A", "X", "a5") + live(hle_pg, 0x1E44))
        if passes != 1:
            d.append(f"the row counts {passes} passes, not 1")
        if d:
            ck.fail(f"pace_room A=${a:02X}: " + "; ".join(d))
        ck.count("room cases")
    # pace_fishbowl: every X
    kfi = k_of("kKFishbowl")
    for x in range(256):
        a5 = rng.randrange(0, 60000)
        rg = regs(rng, x, a5)
        sr = 0x2700 | rng.getrandbits(1) << 4
        out = []
        p0 = int.from_bytes(hs.c.read(PASSES + 12, 4), "big")
        for side in (hs, ps):
            lib.set((0, 0), kfi)
            stop = side.run(side.pg.host[g + (0x868D,)], {side.pg.host[g + (0x8690,)]}, rg,
                            ram, sr)
            out.append((stop, side.state()))
        passes = (int.from_bytes(hs.c.read(PASSES + 12, 4), "big") - p0) & 0xFFFFFFFF
        (s1, st1), (s2, st2) = out
        if s1 or s2:
            ck.fail(f"pace_fishbowl X=${x:02X}: stopped: row {s1}, loop {s2}")
            continue
        d = diff(st1, st2, ("A", "X", "a5") + live(hle_pg, 0x8690))
        if passes != 1:
            d.append(f"the row counts {passes} passes, not 1")
        if d:
            ck.fail(f"pace_fishbowl X=${x:02X}: " + "; ".join(d))
        ck.count("fishbowl cases")
    # the hooks: to the next leader
    for at in sorted(hle_pg.prog.hle["game"].hooks):
        leaders = hle_pg.leaders["game"]
        for due in (False, True):
            for _ in range(8):
                a5 = rng.randrange(1, 60000)
                a3 = a5 - rng.randrange(0, a5) if due else a5 + 1 + rng.randrange(60000)
                rg = regs(rng, rng.getrandbits(8), a5, a3)
                sr = 0x2700 | rng.getrandbits(1) << 4
                mem = bytearray(ram)
                mem[COUNTER] = 0        # the title's skip runs no pass (its own cases, below)
                out = []
                for side in (hs, ps):
                    lib.set((0, 0), kal)
                    stops = {side.pg.host[g + (b,)] for b in leaders
                             if b != at and (g + (b,)) in side.pg.host}
                    stop = side.run(side.pg.host[g + (at,)], stops, rg, mem, sr)
                    out.append((stop, side.state(), list(side.waits)))
                (s1, st1, w1), (s2, st2, w2) = out
                name = f"hook ${at:04X} ({'due' if due else 'not due'})"
                if s1 or s2:
                    ck.fail(f"{name}: stopped: row {s1}, loop {s2}")
                    continue
                # a wait folds a5 into guest time: the row's a5 counts from 0 after it
                if due:
                    st1["a5"] = (st1["a5"] + a5) & 0xFFFFFFFF
                d = diff(st1, st2, ("A", "X", "Y", "a5", "S", "mem") + live(hle_pg, at))
                want = [(a5, H.WAIT_ROW[hle_pg.prog.hle["game"].hooks[at]])] if due else []
                if w1 != want or w2:
                    d.append(f"waits {w1} / {w2}")
                if d:
                    ck.fail(f"{name}: " + "; ".join(d))
                ck.count("hook cases")
    title_skip(hs, ps, lib, ram, cases, rng, ck)
    # the wait entries
    for name in ("rt_hle_wait_alley", "rt_hle_wait_room", "rt_hle_wait_title",
                 "rt_hle_wait_fishbowl"):
        row = H.WAIT_ROW[name]
        for _ in range(16):
            a5 = rng.getrandbits(20)
            hs.limit = rng.getrandbits(16)
            hs.spin = rng.choice((0, 0, 1, 3))
            hs.spins = []
            rg = regs(rng, rng.getrandbits(8), a5)
            sr = 0x2700 | rng.getrandbits(1) << 4
            stop = hs.run(hle_pg.defined_at[name], {hle_pg.stub_at["T_NRET"]}, rg, ram, sr)
            c = hs.c
            d = []
            if stop:
                d.append(f"stopped: {stop}")
            for r in ("d0", "d1", "d2", "d3", "d4", "d5"):
                if c.r(r) != rg[r]:
                    d.append(f"{r} {rg[r]:#x} -> {c.r(r):#x}")
            if (c.r("sr") >> 4 & 1) != (sr >> 4 & 1):
                d.append("C not kept")
            if c.r("a5") != 0 or c.r("a3") != hs.limit:
                d.append(f"a5 {c.r('a5'):#x} a3 {c.r('a3'):#x} (limit {hs.limit:#x})")
            if hs.waits != [(a5, row)]:
                d.append(f"rt_clock_wait got {hs.waits}, want {[(a5, row)]}")
            if len(hs.spins) != hs.spin + 1:
                d.append(f"rt_clock_spin called {len(hs.spins)} times, want {hs.spin + 1}")
            # each call after the first follows a window with the VBI enabled: the guest's A, X,
            # a3, a5 and C there
            for k, w in enumerate(hs.spins[1:]):
                bad = [r for r in ("d0", "d1") if w[r] != rg[r]]
                if w["a5"] != 0 or w["a3"] != hs.limit:
                    bad.append("a3/a5")
                if (w["sr"] >> 4 & 1) != (sr >> 4 & 1):
                    bad.append("C")
                if bad:
                    d.append(f"spin window {k}: {', '.join(bad)} not the guest's")
            if d:
                ck.fail(f"{name}: " + "; ".join(d))
            ck.count("wait entry cases")


def title_skip(hs, ps, lib: Lib, ram: bytes, cases: int, rng, ck: Check) -> None:
    """pace_title's skip against k + 1 translated passes (the docstring's cases)."""
    g = ("game",)
    ins = hs.pg.prog.cfgs["game"].insns
    cyc = {k: sum(H.base(i.mnem, i.mode) for i in H.walk(ins, 0x5726, p, "test"))
           for k, p in H.TITLE_IDLE.items()}
    for k in range(cases):
        v = rng.choice([0, 1, 2, 0x7F, 0x80, 0xFF] + [rng.randrange(1, 0x80)] * 6)
        trig, last = rng.choice([1, 1, 0, rng.getrandbits(8)]), rng.choice([0, 1, 1])
        stick = rng.choice([0x0F] * 5 + [0x0E, 0x07, rng.getrandbits(8)])
        consol = rng.choice([7] * 5 + [6, 3, rng.getrandbits(8)])
        a5 = rng.randrange(0, 60000)
        d = rng.choice([0, -rng.randrange(1, 500), rng.randrange(1, 200),
                        rng.randrange(1, 20000), rng.randrange(20000, 90000)])
        if k % 8 == 0:      # a trigger edge (pressed, up before), all else idle: a start
            v, trig, last, stick, consol = rng.randrange(1, 0x80), 0, 1, 0x0F, 7
            d = rng.randrange(200, 20000)
        elif k == 1:        # one pass, with X different before and after its trigger store
            v, trig, last, stick, consol = 0x7F, 1, 0, 0x0F, 7
            d = cyc["up"]
        elif k == 2:        # the held and released paths disagree at this time limit
            v, trig, last, stick, consol = 0x7F, 0, 0, 0x0F, 7
            d = min(cyc.values())
        a3 = (a5 + d) & 0xFFFFFFFF
        idle = 1 <= v <= 0x7F and stick == 0x0F and consol & 7 == 7 and not (trig == 0 and last)
        t = cyc["up" if trig else "held"]
        want = min(v, min(d, 0xFFFF) // t) if idle and d > 0 else 0
        mem = bytearray(ram)
        mem[COUNTER], mem[TRIG], mem[LAST], mem[STICK] = v, trig, last, stick
        rg = regs(rng, rng.getrandbits(8), a5, a3)
        sr = 0x2700 | rng.getrandbits(1) << 4
        hs.limit = 0xFFFFFF
        lib.set((0, 0), k_of("kKTitle"))
        s1 = hs.run(hs.pg.host[g + (0x5726,)], {hs.pg.host[g + (0x5777,)]}, rg, mem, sr,
                    consol=consol)
        st1, w1, intena = hs.state(), list(hs.waits), hs.c.read(D.INTENA, 2)
        s2 = ps.run(ps.pg.host[g + (0x5726,)], set(), rg, mem, sr,
                    hits={ps.pg.host[g + (0x5777,)]: want + 1}, consol=consol)
        st2 = ps.state()
        name = (f"pace_title skip counter=${v:02X} trigger=${trig:02X} last={last} "
                f"stick=${stick:02X} consol=${consol:02X} a3-a5={d} (k={want})")
        if s1 or s2:
            ck.fail(f"{name}: stopped: row {s1}, loop {s2}")
            continue
        # a wait folds a5 into guest time: the row's a5 counts from 0 after it
        st1["a5"] = (st1["a5"] + sum(w[0] for w in w1 if isinstance(w[0], int))) & 0xFFFFFFFF
        bad = diff(st1, st2, ("A", "X", "Y", "a5", "S", "mem"))
        if intena != b"\xc0\x00":
            bad.append(f"INTENA ${intena.hex()} after")
        if bad:
            ck.fail(f"{name}: " + "; ".join(bad))
        ck.count("title skip cases")
        ck.count("title edge cases", trig == 0 and bool(last) and stick == 0x0F and consol == 7)
        ck.count("title skips", bool(want))
        ck.count("title skips to the counter", bool(want) and want == v)
        ck.count("title skips to real time", bool(want) and want < v)


def poly_bits() -> list[int]:
    s = [1] * 17
    while len(s) < 2 * POLY + 200:
        n = len(s) - 17
        s.append(s[n] ^ s[n + 5])
    return s


def alley_clock(lib: Lib, ck: Check, stop_on_failure: bool = False) -> None:
    """Compare the native jump to each individual VCOUNT sample at full guest precision."""
    mask = (1 << 48) - 1
    hit = 0x41 * 2 * LINE << 16
    past = hit + (2 * LINE << 16)
    kal = k_of("kKAlley")
    steps = [(s, 1) for s in (0, 0xFFFF, 0x10000, 0x10001, 12 * kal, 100 << 16,
                             (117 << 16) - 1, 117 << 16, 229 << 16)] + [(kal, 12)]
    cases = []
    for k16, turn in steps:
        stride = turn * k16
        for x in (0, 1, 2, 20, 255):
            last = (x - 1) & 255
            for at in (hit, past, (FRAME << 16) + hit, (1 << 48) + hit):
                for offset in (-1, 0, 1):
                    # The boundary just before, exactly at, or just after the last sample.
                    cases.append((at - last * stride + offset, x, k16, turn))
            for at in (hit, past, FRAME << 16, 1 << 48):
                for offset in (-1, 0, 1):
                    cases.append((at + offset, x, k16, turn))
    rng = random.Random(0x55FE)
    for _ in range(2048):
        k16 = rng.choice([kal, rng.randrange(1 << 18), rng.getrandbits(32)])
        cases.append((rng.getrandbits(48), rng.getrandbits(32), k16, rng.randrange(256)))
    for t, x, k16, turn in cases:
        # Include signed a5 - d6 and a fractional carry into the first read.
        a5, d6 = rng.getrandbits(32), rng.getrandbits(16)
        count = ((a5 - d6 + (1 << 31)) & 0xFFFFFFFF) - (1 << 31)
        g = (t - count * k16) & mask
        lib.set((g >> 16, g & 0xFFFF), k16)
        first = t & mask
        last = (x - 1) & 255
        for j in range(last + 1):
            sample = ((first + j * turn * k16) & mask) >> 16
            v = sample % FRAME // (2 * LINE)
            if v == 0x41:
                break
        passes, hits = lib.passes()[0], lib.stats()[ST_66BA]
        result, stop = lib.call(4, a5, d6, x, turn)
        deltas = (lib.passes()[0] - passes, lib.stats()[ST_66BA] - hits)
        if stop or result != (j << 8 | v) or deltas != (j == last, v == 0x41):
            ck.fail(f"alley clock at {first:012X}, X={x & 255}, step={turn * k16}: "
                    f"{result >> 8}/{result & 255:02X} {deltas} {stop}, "
                    f"want {j}/{v:02X} {(int(j == last), int(v == 0x41))}")
            if stop_on_failure:
                break
        ck.count("alley clock cases")
        ck.count("alley clock first hits", v == 0x41 and j == 0)
        ck.count("alley clock later hits", v == 0x41 and j > 0)
        ck.count("alley clock last misses", v != 0x41 and j == last)


def functions(lib: Lib, rng, ck: Check, cases: int) -> None:
    def check_scale(c, k16):
        p = c * k16
        want = ((p >> 16) & 0xFFFFFFFF, p & 0xFFFF)
        if lib.scale(c, k16) != want:
            ck.fail(f"timeScale({c}, {k16}) = {lib.scale(c, k16)}, want {want}")
        ck.count("scale cases")

    for c in (-(1 << 31), -65537, -65536, -1, 0, 65535, 65536, (1 << 31) - 1):
        for k16 in (0x10000, 0x3FFFF, 0xFFFF0001, 0xFFFFFFFF):
            check_scale(c, k16)
    for i in range(cases * 8):
        c = rng.randrange(-(1 << 31), 1 << 31)
        # half the counts below 2^17 in size, as most of the runtime's are: both of timeScale's
        # paths and their boundary (from the same draw: the later cases' draws stay as they were)
        if not i & 1:
            c >>= 14
        k16 = rng.randrange(0x10000, 0x40000)
        check_scale(c, k16)
    # Hold the boundary of the word-count path and carry from the origin's
    # fraction. The same origin also tests 32-bit whole-cycle wrap.
    lib.l.pace_guest_time.argtypes = (ctypes.c_uint32, ctypes.c_uint16,
                                     ctypes.POINTER(ctypes.c_uint32))
    sample = (ctypes.c_uint32 * 2)()
    for k16 in (0x10000, k_of("kKAlley"), 0x3FFFF, 0xFFFFFFFF):
        for count in (-65536, -1, 0, 1, 65535, 65536, 0x7FFFFFFF):
            for frac in (0, 1, 0xFFFF):
                origin = (0xFFFFFFF0, frac)
                lib.set(origin, k16)
                lib.l.pace_guest_time(count + 5, 5, sample)
                t = (origin[0] << 16 | frac) + count * k16
                want = ((t >> 16) & 0xFFFFFFFF, t & 0xFFFF)
                if tuple(sample) != want:
                    ck.fail(f"guest time at {count}, K {k16}, origin {origin}: {list(sample)}, want {want}")
    s = poly_bits()
    # 131071 is prime: a sequence that repeats after it and is not constant has that period
    if s[100:300] != s[100 + POLY:300 + POLY] or len(set(s[:POLY])) != 2:
        ck.fail("the bit recurrence's period is not 131071")
    lib.set(skctl=3)
    # Step within a cached period, cross a period boundary, then wrap the
    # whole-cycle clock and read again from before the cached origin.
    samples = [POLY - 2, POLY - 1, POLY, POLY + 1, 0xFFFFFFFF, 0, 1, POLY, 1]
    samples.extend(rng.getrandbits(32) for _ in range(cases * 8))
    for t in samples:
        i = t % POLY
        want = sum(s[i + 9 + m] << m for m in range(8))
        got = lib.l.pace_random_at(t)
        if got != want:
            ck.fail(f"RANDOM at {t}: ${got:02X}, the polynomial ${want:02X}")
        if lib.l.pace_vcount_at(t) != t % FRAME // LINE // 2:
            ck.fail(f"VCOUNT at {t}: {lib.l.pace_vcount_at(t)}")
        ck.count("random and vcount cases")
    lib.set(skctl=0)
    if lib.l.pace_random_at(12345) != 0xFF:
        ck.fail("RANDOM with SKCTL's low bits clear is not $FF")
    # These samples take the cached phase across the whole-cycle wrap and back.
    for t in (0xFFFFFFFF, 0, 228, 0xFFFFFFFF, FRAME, FRAME - 1):
        got = lib.l.pace_vcount_at(t)
        if got != t % FRAME // (2 * LINE):
            ck.fail(f"VCOUNT after a phase change at {t}: {got}")
    # WSYNC: the next line's start
    for _ in range(cases):
        g = (rng.getrandbits(32), rng.getrandbits(16))
        k16, a5, d6 = rng.randrange(0x10000, 0x30000), rng.getrandbits(16), rng.getrandbits(8)
        lib.set(g, k16)
        lib.call(2, a5, d6)
        g2 = lib.get()
        t0 = (g[0] << 16 | g[1]) + (a5 - d6) * k16
        t1 = (g2[0] << 16 | g2[1]) + (a5 - d6) * k16
        c0, c1 = t0 >> 16 & 0xFFFFFFFF, t1 >> 16 & 0xFFFFFFFF
        if t1 & 0xFFFF or c1 % LINE or not 0 < ((c1 - c0) & 0xFFFFFFFF) <= LINE:
            ck.fail(f"WSYNC from {c0}.{t0 & 0xFFFF} to {c1}.{t1 & 0xFFFF}")
        ck.count("wsync cases")
    # an HPOS or SIZE write: main code's at a5's guest time (the block's end), its scanline and
    # cycle in the NTSC frame; the deferred VBI's to presentPmVbi; a DLI's to neither (its timed
    # entry records it, entries.s)
    out = (ctypes.c_int * 6)()
    for _ in range(cases):
        g = (rng.getrandbits(32), rng.getrandbits(16))
        k16, a5 = rng.randrange(0x10000, 0x30000), rng.getrandbits(16)
        reg, v = rng.randrange(0x0D), rng.getrandbits(8)
        lib.set(g, k16)
        c = ((g[0] << 16 | g[1]) + a5 * k16) >> 16 & 0xFFFFFFFF
        lib.l.pace_pm(a5, reg << 8 | v, 0, 0, out)
        want = [1, 0, c % FRAME // LINE, c % FRAME % LINE, reg, v]
        if list(out) != want:
            ck.fail(f"an HPOS or SIZE write at {c}: {list(out)}, want {want}")
        for vbi, dli in ((1, 0), (0, 1), (1, 1)):
            lib.l.pace_pm(a5, reg << 8 | v, vbi, dli, out)
            if list(out) != ([0] * 6 if dli else [2, 0, 0, 0, reg, v]):
                ck.fail(f"an HPOS or SIZE write in a handler (VBI {vbi}, DLI {dli}): {list(out)}")
        ck.count("pm write cases")
    # a colour write that changes the latch (main code's: entries.s passes the handlers' by): at
    # a5's guest time, its scanline and cycle in the NTSC frame, as an HPOS write's
    for _ in range(cases):
        g = (rng.getrandbits(32), rng.getrandbits(16))
        k16, a5 = rng.randrange(0x10000, 0x30000), rng.getrandbits(16)
        reg, v = rng.randrange(0x12, 0x1B), rng.getrandbits(8)
        lib.set(g, k16)
        c = ((g[0] << 16 | g[1]) + a5 * k16) >> 16 & 0xFFFFFFFF
        lib.l.pace_col(a5, reg << 8 | v, out)
        want = [3, 0, c % FRAME // LINE, c % FRAME % LINE, reg, v]
        if list(out) != want:
            ck.fail(f"a colour write at {c}: {list(out)}, want {want}")
        ck.count("colour write cases")
    # the access log's positions (accessLines, accesses.cpp): each entry's scanline and cycle at
    # a5's guest time in the NTSC frame, as clockLine(a5, 0) finds them, over a run of rising a5
    # (counts past $FFFF among them) whose frames wrap
    lines = (ctypes.c_uint8 * (3 * 64))()
    for _ in range(cases // 8):
        g = (rng.getrandbits(32), rng.getrandbits(16))
        k16 = rng.choice((0x26A04, 0x1BCE1, 0x1AAA4, 0x29013, rng.randrange(0x10000, 0x30000)))
        a5s, a5 = [], rng.choice((0, rng.getrandbits(16), 0xFF00, rng.getrandbits(20)))
        for _ in range(rng.randrange(1, 65)):
            a5s.append(a5 & 0xFFFFFFFF)
            a5 += rng.choice((0, 1, rng.randrange(400), rng.randrange(20000)))
        lib.set(g, k16)
        lib.l.pace_access_lines((ctypes.c_uint32 * 64)(*a5s), len(a5s), lines)
        for i, a in enumerate(a5s):
            c = ((g[0] << 16 | g[1]) + a * k16) >> 16 & 0xFFFFFFFF
            want = (c % FRAME // LINE, c % FRAME % LINE)
            got = (lines[3 * i] | lines[3 * i + 1] << 8, lines[3 * i + 2])
            if got != want:
                ck.fail(f"the access log's position at a5 {a}, K {k16}: {got}, want {want}")
                break
        ck.count("access line runs")
    # an AUDC write into or out of volume-only: main code's to the sound at a5's guest time (the
    # block's end) with its channel and value; a handler's to nothing (it only latches)
    snd = (ctypes.c_uint32 * 4)()
    for _ in range(cases):
        g = (rng.getrandbits(32), rng.getrandbits(16))
        k16, a5 = rng.randrange(0x10000, 0x30000), rng.getrandbits(16)
        ch, v = rng.randrange(4), rng.getrandbits(8)
        lib.set(g, k16)
        c = ((g[0] << 16 | g[1]) + a5 * k16) >> 16 & 0xFFFFFFFF
        lib.l.pace_sound(a5, (0x21 + 2 * ch) << 8 | v, 0, 0, snd)
        if list(snd) != [1, c, ch, v]:
            ck.fail(f"an AUDC write at {c}: {list(snd)}, want {[1, c, ch, v]}")
        for vbi, dli in ((1, 0), (0, 1), (1, 1)):
            lib.l.pace_sound(a5, (0x21 + 2 * ch) << 8 | v, vbi, dli, snd)
            if list(snd) != [0] * 4:
                ck.fail(f"an AUDC write in a handler (VBI {vbi}, DLI {dli}): {list(snd)}")
        ck.count("audc write cases")
    # the collision model's entries (collide.cpp): a read's and HITCLR's scanline and cycle at
    # the instruction's start (a5 - d6, less its 4 cycles); a PM store's scanline at a5 (its
    # block's end) once a5 reaches rt_coll_next, which then moves to the a5 of the next scanline
    def line_at(g, k16, n):
        c = ((g[0] << 16 | g[1]) + n * k16) >> 16 & 0xFFFFFFFF
        return c % FRAME // LINE, c % FRAME % LINE
    for _ in range(cases):
        g = (rng.getrandbits(32), rng.getrandbits(16))
        k16, a5, d6 = rng.randrange(0x10000, 0x30000), rng.getrandbits(15) + 64, rng.getrandbits(5)
        reg = rng.randrange(8, 16)
        lib.set(g, k16)
        line, cyc = line_at(g, k16, a5 - d6 - 4)
        out, stop = lib.coll(1, a5, d6, reg)
        if stop or out[:4] != [2, line, cyc, reg] or out[5] != 0x5A:
            ck.fail(f"a collision read at a5 {a5} d6 {d6}: {out} {stop}, want line {line} cycle {cyc}")
        out, stop = lib.coll(2, a5, d6)
        if stop or out[:3] != [3, line, cyc]:
            ck.fail(f"HITCLR at a5 {a5} d6 {d6}: {out} {stop}, want line {line} cycle {cyc}")
        addr = rng.randrange(0xA300, 0xA800)
        lib.l.pace_coll_set_next(0)
        out, stop = lib.coll(0, a5, addr)
        nxt = out[4]
        if stop or out[:3] != [1, line_at(g, k16, a5)[0], addr]:
            ck.fail(f"a PM store at a5 {a5} past rt_coll_next: {out} {stop}")
        # rt_coll_next: the next scanline's, rounded up (at most a counted cycle late)
        if not (nxt > a5 and line_at(g, k16, nxt)[0] != line_at(g, k16, a5)[0]
                and (nxt - 2 <= a5 or line_at(g, k16, nxt - 2)[0] == line_at(g, k16, a5)[0])):
            ck.fail(f"a PM store at a5 {a5}: rt_coll_next {nxt}, lines {line_at(g, k16, a5)} "
                    f"{line_at(g, k16, nxt)}")
        if nxt - 1 > a5:
            out, stop = lib.coll(0, nxt - 1, addr)
            if stop or out[:3] != [0, 0, addr]:
                ck.fail(f"a PM store before rt_coll_next: {out} {stop}")
        for vbi, dli in ((1, 0), (0, 1)):
            for which in (0, 1, 2):
                _, stop = lib.coll(which, a5, d6 if which else addr, reg, vbi, dli)
                if not stop or "handler" not in stop:
                    ck.fail(f"collision entry {which} in a handler (VBI {vbi}): {stop or 'no stop'}")
        ck.count("collision entry cases")
    k16 = k_of("kKAlley")
    divisor = k16 >> 4
    for phase in range(LINE):
        for clock in (0, 65535, 65536):
            # Set the clock to the requested cycle at the end of the store's block.
            t = ((130 * LINE + phase) << 16) - clock * k16
            lib.set((t >> 16 & 0xFFFFFFFF, t & 0xFFFF), k16)
            lib.l.pace_coll_set_next(0)
            out, stop = lib.coll(0, clock, 0xA401)
            want = clock + ((LINE - phase) * 4096 + divisor - 1) // divisor
            if stop or out[:3] != [1, 130, 0xA401] or out[4] != want:
                ck.fail(f"alley PM store at cycle {phase}, a5 {clock}: {out} {stop}, next {want}")
    # every fold moves a5, and rt_coll_next with it
    for which, what in ((2, "WSYNC"), (3, "the VBI's fold"), (5, "a wait")):
        lib.set((1000, 0), 0x20000, (1000, 0))
        lib.l.pace_coll_set_next(12345)
        lib.call(which, 10, 0)
        if lib.l.pace_coll_next() != 0:
            ck.fail(f"{what} leaves rt_coll_next {lib.l.pace_coll_next()}")
    ck.count("collision fold cases", 3)
    # in the deferred VBI: VCOUNT stops; WSYNC moves neither guest time nor rt_coll_next
    lib.set(in_vbi=1)
    _, stop = lib.call(0, 100, 0)
    if not stop or "VCOUNT" not in stop:
        ck.fail(f"VCOUNT in the deferred VBI: {stop or 'no stop'}")
    lib.set((1000, 77), 0x20000, in_vbi=1)
    lib.l.pace_coll_set_next(12345)
    _, stop = lib.call(2, 100, 0)
    if stop or lib.get()[:2] != [1000, 77] or lib.l.pace_coll_next() != 12345:
        ck.fail(f"WSYNC in the deferred VBI: {stop or 'no stop'}, guest time {lib.get()[:2]}, "
                f"rt_coll_next {lib.l.pace_coll_next()}")
    g = (5_000_000, 0)
    lib.set(g, 0x20000, (9_000_500, 0), in_vbi=1)
    lib.l.pace_delivery(9_000_000, 0)
    v, _ = lib.call(1, 777, 3)
    lib.set(skctl=3)
    if v != lib.l.pace_random_at(5_000_500):
        ck.fail("RANDOM in the deferred VBI is not at the delivery's guest time + the real time")
    # in a DLI: VCOUNT and WSYNC (not by its timed entry) stop, RANDOM as in the deferred VBI
    lib.set()
    lib.l.pace_set_dli(1)
    for which, what in ((0, "VCOUNT"), (2, "WSYNC")):
        _, stop = lib.call(which, 100, 0)
        if not stop or what not in stop or "DLI" not in stop:
            ck.fail(f"{what} in a DLI: {stop or 'no stop'}")
    lib.set(g, 0x20000, (9_000_700, 0))
    lib.l.pace_set_dli(1)
    lib.l.pace_delivery(9_000_000, 0)
    v, stop = lib.call(1, 777, 3)
    lib.set(skctl=3)
    if stop or v != lib.l.pace_random_at(5_000_700):
        ck.fail(f"RANDOM in a DLI is not at the delivery's guest time + the real time "
                f"({stop or 'no stop'})")
    lib.l.pace_set_dli(0)
    # the wait's policy
    kal = k_of("kKAlley")
    ral = k_of("kRAlley")
    for _ in range(cases):
        real = rng.getrandbits(32)
        a5 = rng.getrandbits(14)
        f = lib.scale(a5, kal)
        lag = rng.choice([rng.randrange(-5000, 0), rng.randrange(0, FRAME),
                          rng.randrange(FRAME + 1, 5 * FRAME)])
        t = ((real - lag) << 16) - (f[0] << 16 | f[1])      # after the fold: real - lag
        g = (t >> 16 & 0xFFFFFFFF, t & 0xFFFF)
        lib.set(g, 0x10000, (real, 0))
        lib.l.pace_paced(1)
        before = lib.stats()
        limit, _ = lib.call(5, a5, 0)
        after = lib.get()
        st = lib.stats()
        guest = after[0]
        name = f"wait lag {lag} a5 {a5}"
        if after[2] != kal:
            ck.fail(f"{name}: K not the row's")
        if lag < 0:
            if after[5] != guest or limit != 0 or st[ST_SPINS] != before[ST_SPINS] + 1:
                ck.fail(f"{name}: no spin to guest time (limit {limit})")
        else:
            if lib.l.pace_real_reads() != 1:
                ck.fail(f"{name}: the wait must sample real time once")
            now_lag = (real - guest) & 0xFFFFFFFF
            want_lag = min(lag, FRAME)
            if now_lag != want_lag:
                ck.fail(f"{name}: lag {now_lag} after, want {want_lag}")
            if st[ST_DROPPED] - before[ST_DROPPED] != max(0, lag - FRAME):
                ck.fail(f"{name}: dropped {st[ST_DROPPED] - before[ST_DROPPED]}")
            if limit * kal > want_lag << 16 or limit != (want_lag * ral) >> 16:
                ck.fail(f"{name}: limit {limit} for lag {want_lag}")
        ck.count("wait cases")
    # entering a paced screen, and the unpaced rule
    lib.set((1000, 0), kal, (50_000, 0))
    lib.l.pace_paced(0)
    lib.call(5, 0, 0)
    if lib.get()[0] != 50_000 or lib.l.pace_real_reads() != 1:
        ck.fail("entering a paced screen: guest time did not come from one real-time sample")
    lib.set((1000, 0), kal, (90_000, 0))
    lib.l.pace_vbi_fold.restype = ctypes.c_uint32
    for k in range(5):
        before = lib.get()
        lib.call(3, 10, 0)
        g = lib.get()[0]
        fold = lib.l.pace_vbi_fold()
        t = ((before[0] << 16 | before[1]) + 10 * kal) >> 16 & 0xFFFFFFFF
        if fold != t:                                   # the frame's end, before real time
            ck.fail(f"VBI {k + 1}: the fold's end {fold}, want {t}")
        if k < 4 and g == 90_000:
            ck.fail(f"VBI {k + 1} after a wait set guest time to real time")
        if k == 4 and g != 90_000:
            ck.fail("the fifth VBI without a wait left guest time off real time")
    ck.count("policy cases", 2)
    rates(lib, rng, ck, cases, kal)


def rates(lib: Lib, rng, ck: Check, cases: int, kal: int) -> None:
    """T16 point 7's sums (clock.cpp, rt_clock_wait): over consecutive waits of the alley's row,
    the real time from the last wait's start (its spin included), the guest time the code ran
    (the fold's, from the last wait's end) and the passes; a stretch broken by another row's wait
    or by the unpaced rule adds nothing."""
    def signed(v: int) -> int:
        v &= 0xFFFFFFFF
        return v - (1 << 32) if v & 0x80000000 else v

    def td(a, b) -> int:
        return signed(a[0] - b[0]) - (1 if a[1] < b[1] else 0)

    RR, RG, RP = ST_RATE_REAL, ST_RATE_GUEST, ST_RATE_PASSES
    lib.set((7_000_000, 0), kal, (7_000_000, 0))
    lib.l.pace_paced(1)
    lib.call(5, 0, 2)                                   # the title's row: no alley stretch open
    lib.call(5, 0, 0)
    want = [0, 0, 0]
    start = (7_000_000, 0)                              # the last alley wait's real time
    base = lib.stats()
    for k in range(cases):
        g = lib.get()
        end_guest, end_real = (g[0], g[1]), (g[3], g[4])
        # every seventh case breaks the stretch, a room's wait and the unpaced rule in turn
        broken = k % 7 == 3 or rng.random() < 0.1
        if broken:
            if (k // 7) % 2 == 0 if k % 7 == 3 else rng.random() < 0.5:
                lib.call(5, rng.getrandbits(10), 1)    # a room's wait between
            else:
                for _ in range(5):                      # the unpaced rule
                    lib.call(3, 0, 0)
            g = lib.get()
            end_guest, end_real = (g[0], g[1]), (g[3], g[4])
        passes = rng.randrange(0, 4)
        for _ in range(passes):
            lib.call(4, 0, 0, 1, 12)                    # one turn: a pass's last
        real = (end_real[0] + rng.randrange(0, 3 * FRAME)) & 0xFFFFFFFF
        a5 = rng.getrandbits(15)
        lib.set(end_guest, kal, (real, 0))
        lib.call(5, a5, 0)
        if not broken:
            f = lib.scale(a5, kal)
            t = ((end_guest[0] << 16 | end_guest[1]) + (f[0] << 16 | f[1])) & ((1 << 48) - 1)
            want[0] += td((real, 0), start)
            want[1] += td((t >> 16, t & 0xFFFF), end_guest)
            want[2] += passes
        start = (real, 0)
        ck.count("rate cases")
    st = lib.stats()
    got = [(st[RR] - base[RR]) & 0xFFFFFFFF, (st[RG] - base[RG]) & 0xFFFFFFFF,
           (st[RP] - base[RP]) & 0xFFFFFFFF]
    if got != [w & 0xFFFFFFFF for w in want]:
        ck.fail(f"the alley's rate sums (real, guest, passes) {got}, want {want}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capdir", type=Path)
    ap.add_argument("lib", type=Path)
    ap.add_argument("ram", type=Path)
    ap.add_argument("--cases", type=int, default=400)
    ap.add_argument("--seed", type=int, default=16)
    ap.add_argument("--plant", choices=sorted(PLANTS))
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--alley-clock-only", action="store_true")
    ap.add_argument("--tmp", type=Path, default=REPO / "tmp/pace")
    a = ap.parse_args(argv)
    if a.alley_clock_only:
        ck = Check()
        alley_clock(Lib(a.lib), ck, a.expect_fail)
        for b in ck.bad:
            print("MISMATCH " + b)
        if a.expect_fail:
            print("pace: ok, the plant fails (1 mismatch)" if ck.bad else "pace: FAIL the plant passed")
            return int(not ck.bad)
        print(f"pace: {'FAIL' if ck.bad else 'ok'} ({ck.n.get('alley clock cases', 0)} alley clock cases)")
        return int(bool(ck.bad))
    bad = M.verify_tools()
    if bad:
        print("\n".join(f"pace: FAIL {b}" for b in bad))
        return 1
    a.tmp.mkdir(parents=True, exist_ok=True)
    lib = Lib(a.lib)
    ram = a.ram.read_bytes()
    if len(ram) != 0x10000:
        print(f"pace: FAIL {a.ram} is not 64 KB")
        return 1
    rng = random.Random(a.seed)
    ctx = contextlib.nullcontext()
    if a.plant == "alley-turn":
        s = H.SERVICES["pace_alley"]
        ctx = patched(H.SERVICES, "pace_alley",
                                 H.Service(code=s.code, subst=s.subst, turn=s.turn[:-1],
                                           wait=s.wait))
    if a.plant == "skip-cycles":        # the held path counted as the trigger up
        ctx = patched(H.TITLE_IDLE, "held", H.TITLE_IDLE["up"])
    text = runtime_text(a.plant)
    with ctx:
        hle_pg = B.Program(a.capdir, a.tmp, hle=True, extra=text, defined=DEFINED, calls=CALLS,
                           inline={"rt_in_consol": CONSOL_IN})
    plain_pg = B.Program(a.capdir, a.tmp, hle=False, extra=text, defined=DEFINED, calls=CALLS,
                         inline={"rt_in_consol": CONSOL_IN})
    ck = Check()
    for x in (0x560F, 0x1E44, 0x5726):
        print(f"pace: flags live at ${x:04X}: {' '.join(live(plain_pg, x)) or 'none'}")
    rows(hle_pg, plain_pg, lib, ram, a.cases, rng, ck)
    alley_clock(lib, ck)
    functions(lib, rng, ck, a.cases)
    for b in ck.bad:
        print("MISMATCH " + b)
    n = ck.n
    print("pace: " + ", ".join(f"{k} {v}" for k, v in sorted(n.items()) if k != "bad"))
    need = ("alley cases", "alley cases calling $66BA", "alley clock first hits",
            "alley clock later hits", "alley clock last misses", "room cases", "hook cases",
            "title skip cases", "title edge cases", "title skips", "title skips to the counter",
            "title skips to real time",
            "wait entry cases", "scale cases", "random and vcount cases", "wsync cases", "pm write cases",
            "collision entry cases", "collision fold cases", "wait cases", "policy cases",
            "rate cases")
    missing = [k for k in need if not n.get(k)]
    ok = not n.get("bad") and not missing
    if missing:
        print(f"pace: FAIL no {', '.join(missing)}")
    if a.expect_fail:
        failed = bool(n.get("bad"))
        print(f"pace: {'ok, the plant fails' if failed else 'FAIL no planted mismatch'} "
              f"({n.get('bad', 0)} mismatches)")
        return int(not failed)
    print(f"pace: {'ok' if ok else 'FAIL'} ({n.get('bad', 0)} mismatches)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
