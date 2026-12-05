#!/usr/bin/env python3
"""entries.s's dli_record on the host 68000 core against present.cpp's rt_present_dli_w (make
test-present, docs/runtime.md "The DLIs").

A DLI's timed chip entries (TLATCH, antic_w_wsync_t) append the write's steps to the collecting
frame's PresentInput themselves. The entries are cut from entries.s and assembled alone
(tests/m68k_core.py's vasm -m68000), with rt_chip_latch, rt_dli_a5, rt_present_cur and a
PresentInput at fixed addresses. present.cpp, built for the host (LIB, tools/present_check.sh),
is the reference: each case sets the same PresentInput at random (its steps so far, the running
DLI's count, the DLIs, the registers, near the step and DLI limits too), a5, rt_dli_a5 and d6.w
around the write's count and a value, then calls one entry on the core and rt_present_dli_w with
the count and the write on the library. Against it:

- the whole PresentInput after the call is the library's, byte for byte (with room for 258 more
  steps the entry appends them itself; nearer the end it calls rt_present_dli_w, here the
  library's, with the count and the write);
- the entry latches the value at its index (WSYNC latches nothing), and changes no other byte;
- every register is kept, and the stack is balanced.

The PresentInput's list of the steps the collision model reads (noted) is part of it: HPOS, SIZE
and the DMA registers' writes are added to it, or past its end mark it over.

--plant NAME: the entries with one deliberate error; the run must then fail
(--expect-fail), and stops at the first case that does.

usage: dli_record_diff.py LIB [--cases N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "dli-record: ok (...)" or "dli-record: FAIL ...".
"""
from __future__ import annotations

import argparse
import ctypes
import random
import re
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import m68k_core as M  # noqa: E402

ENTRIES = REPO / "src/runtime/entries.s"

LATCH, DLIA5, CUR, ENTRY, PI = 0x20000, 0x20050, 0x20054, 0x20058, 0x21000
CODE, STACK = 0x1000, 0x1F000
# present.cpp's PresentInput (its static_asserts hold the offsets dli_record uses)
SIZE = 0x1C6C + 2 * 255
O_REGS, O_STEP, O_NSTEPS, O_AT, O_DLIS = 0x50, 0x160, 0x1960, 0x1962, 0x1964
O_FRAME, O_NNOTED, O_NOTED, NOTED = 0x1C68, 0x1C6A, 0x1C6C, 255
STEPS, MAXDLI = 1536, 32

PLANTS = {
    "run-max": ("\tmove.l\t#255,(a1)+\t\t; kStepRun, 255 cycles\n", "\tmove.l\t#254,(a1)+\n"),
    "at-clamp": ("\tbcc.s\t.at\n\tmoveq\t#0,d1\n", "\tbra.s\t.at\n\tmoveq\t#0,d1\n"),
    "count": ("\tsub.w\td6,d1\t\t\t; less d6.w, as a long\n", "\tnop\n"),
    "wsync-kind": ("\tor.l\t#3<<24,d2\t\t; kStepWsync", "\tor.l\t#2<<24,d2\t\t; kStepWsync"),
    "regs": ("\tmove.b\td7,PI_REGS(a0,d0.w)\n", "\tnop\n\tnop\n"),
    "room": ("\tcmp.w\t#PI_STEPS-PI_WORST,d2\n", "\tcmp.w\t#PI_STEPS-PI_WORST+60,d2\n"),
    "dlis": ("\tcmpi.b\t#PI_MAXDLI,PI_DLIS(a0)\n\tbhs.w\t.out\n", "\tnop\n\tnop\n\tnop\n\tnop\n\tnop\n"),
    "keep-d2": ("\tmovem.l\t(a7)+,d2/a0-a1\n", "\tmovem.l\t(a7)+,a0-a1\n\taddq.l\t#4,a7\n"),
    "note-dma": ("\tcmp.b\t#$40,d0\n\tbeq.s\t.note\n", "\tcmp.b\t#$40,d0\n\tnop\n"),
    "note-index": ("\tsubq.w\t#1,d2\t\t\t; the step's index\n", "\tnop\n"),
    "note-full": ("\tcmp.b\t#PI_NOTEDMAX,d1\n", "\tcmp.b\t#PI_NOTEDMAX-1,d1\n"),
    "slow-count": ("\tmove.w\td6,d2\n\tsub.l\td2,d1\n\tmove.l\td1,-(a7)\n",
                   "\tmove.w\td6,d2\n\tmove.l\td1,-(a7)\n"),
}

TLATCH = re.compile(r"^\tTLATCH\t(\w+),\$([0-9a-f]+)$", re.M)


def entries_text(plant: str | None) -> tuple[str, list[tuple[str, int]]]:
    src = ENTRIES.read_text()
    a = src.index("TLATCH\tmacro")
    end = "\tjsr\trt_present_dli_w\n\taddq.l\t#8,a7\n\tbra.s\t.out\n"
    text = src[a:src.index(end, a) + len(end)]
    if plant:
        old, new = PLANTS[plant]
        if text.count(old) != 1:
            raise SystemExit(f"dli-record: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    names = [(m.group(1) + "_t", int(m.group(2), 16)) for m in TLATCH.finditer(text)]
    names.append(("antic_w_wsync_t", 0x4A))
    return text, names


def program(plant: str | None, tmp: Path) -> tuple[bytes, list[tuple[str, int]], int]:
    text, names = entries_text(plant)
    head = "\n".join(f"{n}\tequ\t${v:x}" for n, v in (
        ("rt_chip_latch", LATCH), ("rt_dli_a5", DLIA5), ("rt_present_cur", CUR)))
    # rt_present_dli_w, the steps' end: a stub the run gives to the library (main)
    # the call: the entry's address from ENTRY, every register as the case sets it
    table = "".join(f"\tdc.l\t{n}\n" for n, _ in names)
    src = (f"{head}\n\torg\t${CODE:x}\nstart:\tpea\tdone(pc)\n\tmove.l\t${ENTRY:x},-(a7)\n\trts\n"
           f"done:\tnop\n\tnop\ntable:\n{table}{text}rt_present_dli_w:\n\trts\n")
    code = M.assemble(src, tmp / "dli_record.bin")
    done = code.index(b"\x4e\x71\x4e\x71")
    return code, names, done


REGS = ("d0", "d1", "d2", "d3", "d4", "d5", "d6", "d7", "a0", "a1", "a2", "a3", "a4", "a5", "a6")


def swapped(b) -> bytearray:
    """A PresentInput between the library's byte order and the core's: the words dli_record
    reads and writes, and the frame (the other words it leaves alone)."""
    g = bytearray(b)
    for o in (O_NSTEPS, O_AT, O_FRAME) + tuple(O_NOTED + 2 * k for k in range(NOTED)):
        g[o], g[o + 1] = g[o + 1], g[o]
    return g


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("lib")
    ap.add_argument("--cases", type=int, default=6000)
    ap.add_argument("--seed", type=int, default=23)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"dli-record: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        code, names, done = program(a.plant, Path(td))
    c = M.Core()
    c.map(0, 0x40000)
    c.write(CODE, code)
    entry = [int.from_bytes(code[done + 4 + 4 * k:done + 8 + 4 * k], "big")
             for k in range(len(names))]
    c.stubs[CODE + done] = lambda core: True
    slow_calls = [0]

    L = ctypes.CDLL(a.lib)
    L.present_init()
    L.rt_present_dli_w.argtypes = (ctypes.c_uint32, ctypes.c_uint32)
    cur = ctypes.c_void_p.in_dll(L, "rt_present_cur")
    latch_c = (ctypes.c_uint8 * 0x50).in_dll(L, "rt_chip_latch")

    def slow(core):
        # the entry's call of rt_present_dli_w near the steps' end: the library's, on the core's
        # PresentInput
        sp = core.r("a7")
        e = int.from_bytes(core.read(sp + 4, 4), "big")
        w = int.from_bytes(core.read(sp + 8, 4), "big")
        ctypes.memmove(cur.value, bytes(swapped(core.read(PI, SIZE))), SIZE)
        L.rt_present_dli_w(e, w)
        core.write(PI, bytes(swapped(ctypes.string_at(cur.value, SIZE))))
        slow_calls[0] += 1
        return False
    c.stubs[CODE + len(code) - 2] = slow

    bad: list[str] = []
    n = {"cases": 0, "runs": 0, "long gaps": 0, "clamped": 0, "WSYNC": 0, "steps full": 0,
         "DLIs full": 0, "near the end": 0, "noted": 0, "notes full": 0}
    for case in range(a.cases):
        inp = bytearray(rng.getrandbits(8) for _ in range(SIZE))
        # the steps so far: the fast path's (room for its longest gap, 258 steps), its limit
        # and past it, and the steps' end
        room = STEPS - 258
        nsteps = rng.choice((0, rng.randrange(room), rng.randrange(room), rng.randrange(room),
                             room, room + 1, room + rng.randrange(1, 60), rng.randrange(STEPS),
                             STEPS - 1, STEPS, STEPS - rng.randrange(4)))
        at = rng.choice((0, rng.randrange(300), rng.randrange(0x10000)))
        dlis = rng.choice((0, rng.randrange(MAXDLI), rng.randrange(MAXDLI), MAXDLI - 1, MAXDLI,
                           rng.randrange(256)))
        inp[O_NSTEPS:O_NSTEPS + 2] = nsteps.to_bytes(2, "little")
        inp[O_AT:O_AT + 2] = at.to_bytes(2, "little")
        inp[O_DLIS] = dlis
        inp[O_DLIS + 4] = 0             # stepOver
        inp[O_NNOTED] = rng.choice((0, rng.randrange(NOTED), NOTED - 1, NOTED))
        inp[O_NNOTED + 1] = 0           # notedOver
        k = rng.randrange(len(names))
        name, reg = names[k]
        cycles = 4
        value = rng.getrandbits(8)
        # the count: around the running DLI's, a gap of a few cycles, a long one, or before it
        want = rng.choice((at + rng.randrange(0, 12), at + rng.randrange(250, 800),
                           rng.randrange(0, 6), rng.getrandbits(32),
                           at + rng.randrange(40000, 65536 - at % 65536 + 40000)))
        d6 = rng.getrandbits(32)
        dli_a5 = rng.getrandbits(32)
        a5 = (dli_a5 + (d6 & 0xFFFF) + want) & 0xFFFFFFFF
        end = (a5 - dli_a5 - (d6 & 0xFFFF)) & 0xFFFFFFFF
        latch = bytearray(rng.getrandbits(8) for _ in range(0x50))
        regs = {r: rng.getrandbits(32) for r in REGS}
        regs["d6"], regs["a5"] = d6, a5
        regs["d7"] = (regs["d7"] & ~0xFF) | value

        # the library
        ctypes.memmove(cur.value, bytes(inp), SIZE)
        ctypes.memmove(latch_c, bytes(latch), 0x50)
        L.rt_present_dli_w(end, cycles << 16 | reg << 8 | value)
        w_inp = ctypes.string_at(cur.value, SIZE)
        w_latch = bytearray(latch)
        if reg != 0x4A:
            w_latch[reg] = value

        # the core
        c.write(PI, swapped(inp))
        c.write(LATCH, bytes(latch))
        c.write(DLIA5, dli_a5.to_bytes(4, "big"))
        c.write(CUR, PI.to_bytes(4, "big"))
        c.write(ENTRY, entry[k].to_bytes(4, "big"))
        for r, v in regs.items():
            c.w(r, v)
        slow_calls[0] = 0
        fault = c.run(CODE, 0xFFFFF0, sr=0x2000, sp=STACK)
        n["near the end"] += slow_calls[0]

        got = []
        if fault:
            got.append(f"fault {fault}")
        for r, v in regs.items():
            if c.r(r) != v:
                got.append(f"{r} ${c.r(r):08X}, was ${v:08X}")
        if c.r("a7") != STACK:
            got.append(f"a7 ${c.r('a7'):X}")
        # the core's PresentInput is big-endian: its words as the library's
        g = swapped(c.read(PI, SIZE))
        if bytes(g) != w_inp:
            diff = [o for o in range(SIZE) if g[o] != w_inp[o]]
            got.append(f"PresentInput differs at {len(diff)} bytes, first ${diff[0]:X}")
        if bytes(c.read(LATCH, 0x50)) != bytes(w_latch):
            got.append("the latch")
        if got and len(bad) < 8:
            bad.append(f"case {case}: {name} nsteps {nsteps} at {at} dlis {dlis} end {end}: "
                       + "; ".join(got))
        if got:
            n["bad"] = n.get("bad", 0) + 1
            if a.expect_fail:   # a plant: its first failing case is the finding
                break
        n["cases"] += 1
        w_n = int.from_bytes(w_inp[O_NSTEPS:O_NSTEPS + 2], "little")
        if w_inp[O_NNOTED] > inp[O_NNOTED]:
            n["noted"] += 1
        if w_inp[O_NNOTED + 1]:
            n["notes full"] += 1
        if dlis < MAXDLI:
            if end < cycles:
                n["clamped"] += 1
            if w_n > nsteps + 1:
                n["runs"] += 1
            if w_n > nsteps + 3:
                n["long gaps"] += 1
            if reg == 0x4A:
                n["WSYNC"] += 1
            if w_inp[O_DLIS + 4]:
                n["steps full"] += 1
        else:
            n["DLIs full"] += 1

    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    for b in bad:
        print(f"dli-record: {b}")
    print(f"dli-record: {summary}")
    nbad = n.get("bad", 0)
    if a.expect_fail:
        print(f"dli-record: {'ok, the plant fails' if nbad else 'FAIL nothing differs'} "
              f"(at case {n['cases']})")
        return 0 if nbad else 1
    short = [k for k in ("runs", "long gaps", "clamped", "WSYNC", "steps full", "DLIs full",
                         "near the end", "noted", "notes full")
             if n[k] < 20]
    if nbad or short:
        print(f"dli-record: FAIL ({nbad} cases differ{'; too few: ' + ', '.join(short) if short else ''})")
        return 1
    print(f"dli-record: ok ({n['cases']} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
