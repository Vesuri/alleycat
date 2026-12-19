#!/usr/bin/env python3
"""The clock's entries that run without C in main code (src/runtime/entries.s: rt_hle_pace_alley's
turns from the alley frame, and pokey_r_random) on the host 68000 core (make test-pace,
docs/runtime.md "Pacing", docs/translator-design.md T16).

The two entries are cut from entries.s and assembled alone (tests/m68k_core.py's vasm -m68000),
with their data at fixed addresses: rt_alley_frame, rt_passes, g_pace, g_guest, g_k16,
rt_chip_latch, g_inVbi, g_inDli and RANDOM's table, built here as polyInit builds it. Their C
calls (rt_clock_alley, and pokey_r_random_c, the CLOCK entry of rt_clock_random) go to
src/runtime/clock.cpp built for the host (LIB, tests/pace_shim.cpp), and after each the frame
rt_clock_alley filled is copied into the core's. Sequences of calls from a guest time at random,
the way main code makes them (a5 rising by a pass's counts between them, a VBI's fold now and
then, which LIB's rt_clock_vbi moves the frame for and a5 restarts at 0, or, unpaced, sets guest
time to real time, a WSYNC, and a wait, of the alley's row or another's; and a read before the
last now and then, which main code never makes), each call against the definitions computed
here, independent of both:

- the hook: from the read's guest time g + (a5 - d6) x K at full precision, the first of X turns
  (256 for 0) whose VCOUNT (the time's line in its NTSC frame, halved) is $41, else the last: d7's
  low byte that VCOUNT, X less the turns before it, a5 plus their counted cycles, one alley pass
  if it is the last turn and one $66BA count if it reads $41 (the core's counters and LIB's
  together), INTENA $4000 during a C call and $C000 after; d0, d2-d5, a2-a6 and X's high bytes
  kept, the stack balanced. Some calls of every kind must run without C: a read in the window, a
  later turn in it, a last turn's miss.
- RANDOM: the time's whole cycle modulo 131,071, the 8 bits of the polynomial from there (the bit
  recurrence of pace_diff.py), $FF with POKEY in reset, a loud stop with poly9; in a handler,
  rt_clock_random called with INTENA untouched; K at random among the rows'. d0-d6 and a2-a6
  kept. Some calls must run without C, with the count's fraction carrying.

--plant NAME runs the entries with one deliberate error (PLANTS); the run must then fail
(--expect-fail) and stops at the first sequence that does.

usage: clock_fast_diff.py LIB [--seqs N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "clock-fast: ok (...)" or "clock-fast: FAIL ...".
"""
from __future__ import annotations

import argparse
import random
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import m68k_core as M  # noqa: E402
import pace_diff as P  # noqa: E402

ENTRIES = REPO / "src/runtime/entries.s"
FRAME_AT, PASSES_AT, PACE_AT = 0x20000, 0x20020, 0x20100
GUEST_AT, K16_AT, LATCH_AT = 0x20200, 0x20210, 0x20300
INVBI, INDLI, INTENA = 0x20400, 0x20401, 0x20402
POLY_AT, CODE, STACK = 0x24000, 0x1000, 0x1F000
ST_RANDOMS = 18             # PaceStats.randoms, word 18 (clock.cpp's static_assert)
MASK48 = (1 << 48) - 1

PLANTS = {
    "turns": ("\taddi.w\t#11,d7\n", "\taddi.w\t#10,d7\n"),
    "vcount": ("\tmulu.w\t#36793,d7\n", "\tmulu.w\t#36792,d7\n"),
    "phase": ("\tadd.l\t16(a0),d7\n", "\tnop\n"),
    "next-frame": ("\tsubi.w\t#29868,d7\t\t; in the next frame\n", "\tnop\n"),
    "before": ("\tblt.w\t.slow12\t\t\t; before the window is the next\n", "\tnop\n"),
    "pass": ("\tcmpi.b\t#1,d1\n\tbne.s\t.at41\n", "\tcmpi.b\t#2,d1\n\tbne.s\t.at41\n"),
    "random-carry": ("\tbcc.s\t.f\n", "\tbra.s\t.f\n"),
    "random-fold": ("\tbcs.s\t.m\n", "\tbra.s\t.m\n"),
    "random-reset": ("\tbeq.w\tpokey_r_random_c\t; SKCTL: POKEY held in reset\n", "\tnop\n"),
}


def entries_text(plant: str | None) -> str:
    src = ENTRIES.read_text()
    a = src.index("; pace_alley (translator/hle.py)")
    hook = src[a:src.index("; pace_room (translator/hle.py)", a)]
    b = src.index("; RANDOM in main code without C")
    end = "\tbra.w\tpokey_r_random_c\n"
    rnd = src[b:src.index(end, b) + len(end)]
    text = hook + rnd
    if plant:
        old, new = PLANTS[plant]
        if text.count(old) != 1:
            raise SystemExit(f"clock-fast: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    return text


def program(plant: str | None, tmp: Path) -> tuple[bytes, dict]:
    head = "\n".join(f"{n}\tequ\t${v:x}" for n, v in (
        ("rt_alley_frame", FRAME_AT), ("rt_passes", PASSES_AT), ("g_pace", PACE_AT),
        ("g_guest", GUEST_AT), ("g_k16", K16_AT), ("rt_chip_latch", LATCH_AT),
        ("g_inVbi", INVBI), ("g_inDli", INDLI), ("rt_intena", INTENA), ("rt_poly17", POLY_AT)))
    src = (f"{head}\n\torg\t${CODE:x}\ncall0:\tjsr\trt_hle_pace_alley\n\tnop\n"
           f"call1:\tjsr\tpokey_r_random\n\tnop\n{entries_text(plant)}"
           f"rt_clock_alley:\trts\npokey_r_random_c:\trts\n")
    code = M.assemble(src, tmp / "clock_fast.bin")
    nops = [i for i in range(0, len(code), 2) if code[i:i + 2] == b"\x4e\x71"]
    n = len(code)
    return code, {"call": [CODE, CODE + nops[0] + 2], "done": [CODE + nops[0], CODE + nops[1]],
                  "alley": CODE + n - 4, "random": CODE + n - 2}


def poly_table() -> bytes:
    reg, out = 0x1FFFF, bytearray()
    for _ in range(16385):
        reg = ((((reg >> 5) ^ reg) & 0xFF) << 9) + (reg >> 8)
        out.append((reg >> 1) & 0xFF)
    return bytes(out)


def r32(c, a):
    return int.from_bytes(c.read(a, 4), "big")


def want_hook(g48: int, k16: int, count: int, x: int, turn: int) -> tuple[int, int]:
    first = (g48 + count * k16) & MASK48
    last = (x - 1) & 255
    for j in range(last + 1):
        v = (((first + j * turn * k16) & MASK48) >> 16) % P.FRAME // (2 * P.LINE)
        if v == 0x41:
            break
    return j, v


KEEP = ("d0", "d2", "d3", "d4", "d5", "a2", "a3", "a4", "a6")


class Run:
    def __init__(self, lib: P.Lib, code: bytes, lab: dict, bits: list[int]):
        self.lib, self.lab, self.bits = lib, lab, bits
        c = self.c = M.Core()
        c.map(0, 0x40000)
        c.write(CODE, code)
        c.write(POLY_AT, poly_table())
        self.cs: list[tuple] = []
        c.stubs[lab["alley"]] = self.alley
        c.stubs[lab["random"]] = self.random
        for k in lab["done"]:
            c.stubs[k] = lambda core: True
        c.watch = (INTENA, INTENA + 2)
        self.n = {"hook calls": 0, "hook in C": 0, "hook in the window": 0,
                  "hook later turns": 0, "hook misses": 0, "random reads": 0, "random in C": 0,
                  "random carries": 0}

    def arg(self, k):
        return r32(self.c, self.c.r("a7") + 4 + 4 * k)

    def alley(self, core):
        v, stop = self.lib.call(4, self.arg(0), self.arg(1), self.arg(2), self.arg(3))
        self.cs.append(("alley", stop, int.from_bytes(core.read(INTENA, 2), "big")))
        core.w("d0", v)
        self.sync()
        return False

    def random(self, core):
        v, stop = self.lib.call(1, core.r("a5"), core.r("d6") & 0xFFFF)
        self.cs.append(("random", stop, int.from_bytes(core.read(INTENA, 2), "big")))
        core.w("d7", (core.r("d7") & ~0xFF) | (v & 0xFF))
        return False

    def sync(self):
        """The core's copies of LIB's alley frame, guest time and K."""
        import ctypes
        out = (ctypes.c_uint32 * 5)()
        self.lib.l.pace_alley_frame(out)
        self.c.write(FRAME_AT, b"".join(int(v).to_bytes(4, "big") for v in out))
        g = self.lib.get()
        self.c.write(GUEST_AT, g[0].to_bytes(4, "big") + g[1].to_bytes(2, "big"))
        self.c.write(K16_AT, g[2].to_bytes(4, "big"))

    def counters(self):
        st = self.lib.stats()
        return (r32(self.c, PASSES_AT) + self.lib.passes()[0],
                r32(self.c, PACE_AT + 64) + st[P.ST_66BA],
                r32(self.c, PACE_AT + 72) + st[ST_RANDOMS])

    def call(self, k: int, regs: dict):
        c = self.c
        for r, v in regs.items():
            c.w(r, v)
        c.write(INTENA, b"\xc0\x00")
        self.cs = []
        before = self.counters()
        fault = c.run(self.lab["call"][k], 0xFFFFF0, sr=0x2000, sp=STACK)
        after = self.counters()
        return fault, [b - a for a, b in zip(before, after)]

    def hook(self, rng, a5: int, x: int, d6: int, turn: int) -> tuple[int, list[str]]:
        g = self.lib.get()
        g48, k16 = (g[0] << 16) | g[1], g[2]
        count = ((a5 - d6 + (1 << 31)) & 0xFFFFFFFF) - (1 << 31)
        j, v = want_hook(g48, k16, count, x, turn)
        regs = {r: rng.getrandbits(32) for r in KEEP}
        regs.update(a5=a5, a1=rng.getrandbits(32), a0=rng.getrandbits(32),
                    d1=rng.getrandbits(24) << 8 | x, d6=rng.getrandbits(16) << 16 | d6,
                    d7=rng.getrandbits(24) << 8 | turn)
        fault, d = self.call(0, regs)
        c, bad = self.c, []
        last = (x - 1) & 255
        if fault:
            bad.append(f"fault {fault}")
        stops = [s for s in self.cs if s[1]]
        if stops:
            bad.append(f"stopped: {stops[0][1]}")
        for _, _, during in self.cs:
            if during != 0x4000:
                bad.append(f"INTENA ${during:04X} during the C call")
        if c.r("d7") & 0xFF != v:
            bad.append(f"VCOUNT ${c.r('d7') & 0xFF:02X}, want ${v:02X}")
        if c.r("d1") != (regs["d1"] & ~0xFF) | ((x - j) & 0xFF):
            bad.append(f"d1 ${c.r('d1'):08X}, want X ${(x - j) & 0xFF:02X} ({j} turns)")
        if c.r("a5") != (a5 + j * turn) & 0xFFFFFFFF:
            bad.append(f"a5 ${c.r('a5'):08X}, want ${(a5 + j * turn) & 0xFFFFFFFF:08X}")
        if d[:2] != [int(j == last), int(v == 0x41)]:
            bad.append(f"passes and $66BA counts {d[:2]}, want {[int(j == last), int(v == 0x41)]}")
        bad += self.kept(regs, KEEP)
        self.n["hook calls"] += 1
        if self.cs:
            self.n["hook in C"] += 1
        elif v != 0x41:
            self.n["hook misses"] += 1
        else:
            self.n["hook in the window" if j == 0 else "hook later turns"] += 1
        return (a5 + j * turn) & 0xFFFFFFFF, bad

    def kept(self, regs, names) -> list[str]:
        bad = [f"{r} ${self.c.r(r):08X}, was ${regs[r]:08X}" for r in names
               if self.c.r(r) != regs[r]]
        if self.c.r("a7") != STACK:
            bad.append(f"the stack ${self.c.r('a7'):X}")
        if self.c.read(INTENA, 2) != b"\xc0\x00":
            bad.append(f"INTENA ${self.c.read(INTENA, 2).hex()} after")
        return bad

    def random_read(self, rng, a5: int, d6: int, handler: tuple) -> list[str]:
        g = self.lib.get()
        g48, k16 = (g[0] << 16) | g[1], g[2]
        count = ((a5 - d6 + (1 << 31)) & 0xFFFFFFFF) - (1 << 31)
        t = ((g48 + count * k16) & MASK48) >> 16
        skctl = int.from_bytes(self.c.read(LATCH_AT + 0x2F, 1), "big")
        i = t % P.POLY
        want = sum(self.bits[i + 9 + m] << m for m in range(8)) if skctl & 3 else 0xFF
        self.c.write(INVBI, bytes([handler[0]]))
        self.c.write(INDLI, bytes([handler[1]]))
        regs = {r: rng.getrandbits(32) for r in KEEP + ("d1",)}
        regs.update(a5=a5, d6=rng.getrandbits(16) << 16 | d6, d7=rng.getrandbits(32))
        fault, d = self.call(1, regs)
        bad = []
        if fault:
            bad.append(f"fault {fault}")
        if any(handler):
            if [s[0] for s in self.cs] != ["random"]:
                bad.append(f"in a handler: C calls {[s[0] for s in self.cs]}, want rt_clock_random")
            self.n["random in C"] += 1
            return bad
        stops = [s for s in self.cs if s[1]]
        if stops:
            bad.append(f"stopped: {stops[0][1]}")
        for _, _, during in self.cs:     # the CLOCK entry masks the VBI itself
            if during != 0xC000:
                bad.append(f"INTENA ${during:04X} entering the CLOCK entry, want $C000")
        if self.c.r("d7") & 0xFF != want:
            bad.append(f"RANDOM ${self.c.r('d7') & 0xFF:02X}, want ${want:02X} (t ${t:08X})")
        if d[2] != 1:
            bad.append(f"randoms counted {d[2]}")
        bad += self.kept(regs, KEEP + ("d1",))
        if self.c.r("d6") != regs["d6"]:
            bad.append(f"d6 ${self.c.r('d6'):08X}, was ${regs['d6']:08X}")
        self.n["random reads"] += 1
        if self.cs:
            self.n["random in C"] += 1
        elif 0 <= count <= 0xFFFF and g[1] + (count * (k16 & 0xFFFF) & 0xFFFF) >= 0x10000:
            self.n["random carries"] += 1
        return bad


def sequence(run: Run, rng, kal: int, ks: list[int]) -> list[str]:
    lib = run.lib
    near_wrap = rng.random() < 0.05
    g = ((0xFFFFFFFF - rng.randrange(4 * P.FRAME)) if near_wrap else rng.getrandbits(32),
         rng.getrandbits(16))
    k16 = kal if rng.random() < 0.85 else rng.choice(ks)
    lib.set(g, k16, skctl=rng.choice((3, 3, 3, 1, 2, 0)))
    lib.l.pace_paced(1)
    run.c.write(LATCH_AT + 0x2F, bytes([lib.l.pace_skctl()]))
    run.c.write(LATCH_AT + 0x28, b"\x00")
    run.sync()
    a5 = rng.randrange(0, 4000)
    for step in range(40):
        r = rng.random()
        if r < 0.08:                    # the VBI's fold; now and then an unpaced one
            lib.l.pace_paced(int(rng.random() > 0.1))
            _, stop = lib.call(3, a5)
            if stop:
                return [f"step {step}: the VBI's fold stopped: {stop}"]
            lib.l.pace_paced(1)
            run.sync()
            a5 = rng.randrange(0, 3)
            continue
        if r < 0.1:                     # a WSYNC
            lib.call(2, a5, 0)
            run.sync()
            continue
        if r < 0.13:                    # a wait, mostly the alley's row, a5 0 after
            _, stop = lib.call(5, a5, 0 if rng.random() < 0.8 else rng.randrange(1, 4))
            if stop:
                return [f"step {step}: the wait stopped: {stop}"]
            run.sync()
            a5 = rng.randrange(0, 3)
            continue
        if r < 0.25:
            d6 = rng.randrange(0, 12)
            handler = rng.choice(((0, 0),) * 6 + ((1, 0), (0, 1)))
            bad = run.random_read(rng, a5, d6, handler)
        else:
            x = rng.choice([0, 1, 1, 2, 20, 21, rng.randrange(256), rng.randrange(256)])
            turn = 12 if rng.random() < 0.95 else rng.randrange(1, 40)
            a5, bad = run.hook(rng, a5, x, rng.choice((4, 4, 4, rng.randrange(0, 40))), turn)
        if bad:
            return [f"step {step} (guest ${g[0]:08X}.{g[1]:04X}, K {k16}): " + "; ".join(bad)]
        # now and then a read before the last: main code's never are, so the entry must not
        # take a frame filled after it
        back = rng.randrange(0, 14000) if rng.random() < 0.04 else 0
        a5 = (max(a5 - back, 0) if back else a5 + rng.randrange(0, 1600)) & 0xFFFFFFFF
    return []


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("lib")
    ap.add_argument("--seqs", type=int, default=400)
    ap.add_argument("--seed", type=int, default=41)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"clock-fast: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    lib = P.Lib(Path(a.lib))
    lib.l.pace_skctl.restype = __import__("ctypes").c_uint8
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        code, lab = program(a.plant, Path(td))
    run = Run(lib, code, lab, P.poly_bits())
    kal = P.k_of("kKAlley")
    ks = [P.k_of(n) for n in ("kKRoom", "kKTitle", "kKFishbowl", "kKOther")]
    bad: list[str] = []
    for s in range(a.seqs):
        b = sequence(run, rng, kal, ks)
        if b:
            bad.append(f"sequence {s}: {b[0]}")
            if a.expect_fail or len(bad) >= 10:
                break
    n = run.n
    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    if a.expect_fail:
        if bad:
            print(bad[0])
        print(f"clock-fast: {'ok, the plant fails' if bad else 'FAIL nothing differs'} "
              f"({summary})")
        return 0 if bad else 1
    for b in bad:
        print("clock-fast:", b)
    if not bad:
        for k in ("hook in the window", "hook later turns", "hook misses", "random carries"):
            if not n[k]:
                bad.append(k)
                print(f"clock-fast: no case of {k} without C")
        if n["hook calls"] - n["hook in C"] < n["hook calls"] // 2:
            bad.append("fast")
            print(f"clock-fast: only {n['hook calls'] - n['hook in C']} of {n['hook calls']} "
                  f"hook calls ran without C")
    if bad:
        print(f"clock-fast: FAIL ({summary})")
        return 1
    print(f"clock-fast: ok ({summary})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
