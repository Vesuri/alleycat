#!/usr/bin/env python3
"""rt_keep (src/runtime/entries.s) on the host 68000 core against keep.cpp's rule (make
test-present, docs/runtime.md "The keeps").

The entry is cut from entries.s and assembled alone (tests/m68k_core.py's vasm -m68000), with its
data at fixed addresses and a stub for rt_keep_store that records its arguments and clobbers
C's scratch registers (d0, d1, a0, a1). Each case sets
at random rt_keep_map (dense and sparse), a5, the registers and the CCR, and a1
a store's host address (guest memory's base plus the guest address, near the maps' set bytes
and their bit edges); then calls the entry once. Against the rule:

- a byte whose bit rt_keep_map has (bit a & 7 of byte a >> 3) calls
  rt_keep_store once with a5 and the guest address (zero-extended), with INTENA masked ($4000)
  around the call and enabled ($C000) last; any other byte calls nothing and leaves INTENA;
- the map and guest memory are unchanged, every register and the CCR are kept, and the stack
  is balanced.

--plant NAME: the entry with one deliberate error; the run must then fail
(--expect-fail), and stops at the first case that does.

usage: keep_entry_diff.py [--cases N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "keep-entry: ok (...)" or "keep-entry: FAIL ...".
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

ENTRIES = REPO / "src/runtime/entries.s"

MAP, GUESTP, INTENA = 0x20000, 0x24000, 0x24004
GUEST = 0x40000
CODE, STACK = 0x1000, 0x1F000

PLANTS = {
    "map": ("\tbeq.s\t.out\t\t\t; no byte a store keeps, or done for the frame", "\tnop"),
    "address": ("\tsub.l\trt_guest,d1\t\t; the guest address", "\tsub.l\trt_guest,d1\n\taddq.w\t#1,d1"),
    "a1": ("\tmovem.l\t(a7)+,a1\n", "\taddq.l\t#4,a7\n"),
    "unmask": ("\tmove.w\t#$c000,rt_intena\n.out:", ".out:"),
    "ccr": ("\tmove.w\t(a7)+,ccr\n\trts", "\taddq.l\t#2,a7\n\trts"),
    "a5": ("\tmove.l\ta5,-(a7)\n\tjsr\trt_keep_store", "\tmove.l\ta4,-(a7)\n\tjsr\trt_keep_store"),
}


def entry_text(plant: str | None) -> str:
    src = ENTRIES.read_text()
    a = src.index("rt_keep:\n")
    end = ".out:\tmovem.l\t(a7)+,d0-d1/a0\n\tmove.w\t(a7)+,ccr\n\trts\n"
    text = src[a:src.index(end, a) + len(end)]
    if plant:
        old, new = PLANTS[plant]
        if text.count(old) != 1:
            raise SystemExit(f"keep-entry: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    return text


def program(plant: str | None, tmp: Path) -> tuple[bytes, dict]:
    head = "\n".join(f"{n}\tequ\t${v:x}" for n, v in (
        ("rt_keep_map", MAP), ("rt_guest", GUESTP),
        ("rt_intena", INTENA)))
    src = (f"{head}\n\torg\t${CODE:x}\nstart:\tjsr\trt_keep\ndone:\tnop\n"
           f"{entry_text(plant)}rt_keep_store:\n\trts\n")
    code = M.assemble(src, tmp / "keep.bin")
    done = code.index(b"\x4e\x71")
    if done not in (4, 6):
        raise SystemExit(f"keep-entry: FAIL the call's return at {done}")
    return code, {"start": CODE, "done": CODE + done, "store": CODE + len(code) - 2}


def r32(c, a):
    return int.from_bytes(c.read(a, 4), "big")


REGS = ("d0", "d1", "d2", "d3", "d4", "d5", "d6", "d7", "a0", "a1", "a2", "a3", "a4", "a5", "a6")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=28)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"keep-entry: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        code, lab = program(a.plant, Path(td))
    c = M.Core()
    c.map(0, 0x40000)
    c.map(GUEST, 0x10000)
    c.write(CODE, code)
    calls: list[tuple[int, int, int]] = []

    def store(core):
        sp = core.r("a7")
        calls.append((r32(core, sp + 4), r32(core, sp + 8),
                      int.from_bytes(core.read(INTENA, 2), "big")))
        for r in ("d0", "d1", "a0", "a1"):    # C's scratch registers
            core.w(r, 0xDEAD0000 | len(r))
        return False
    c.stubs[lab["store"]] = store
    c.stubs[lab["done"]] = lambda core: True
    bad: list[str] = []
    n = {"cases": 0, "C calls": 0, "not kept": 0}

    for case in range(a.cases):
        dense = rng.random() < 0.5
        kmap = bytearray(rng.getrandbits(8) if dense else rng.choice((0, 0, 0, 1 << rng.randrange(8)))
                         for _ in range(0x2000))
        if rng.random() < 0.5:                  # a set byte of the map, its bit edges among them
            k = rng.randrange(0x2000)
            kmap[k] = rng.choice((1, 0x80, 0xFF, rng.getrandbits(8)))
            addr = 8 * k + rng.randrange(8)
        else:
            addr = rng.randrange(0x10000)
        regs = {r: rng.getrandbits(32) for r in REGS}
        regs["a1"] = GUEST + addr
        a5 = regs["a5"]
        ccr = rng.getrandbits(5)
        mem = bytes(rng.getrandbits(8) for _ in range(0x100)) * 0x100
        c.write(GUEST, mem)
        c.write(MAP, bytes(kmap))
        c.write(GUESTP, GUEST.to_bytes(4, "big"))
        c.write(INTENA, b"\x12\x34")
        for r, v in regs.items():
            c.w(r, v)
        calls.clear()
        fault = c.run(lab["start"], 0xFFFFF0, sr=0x2000 | ccr, sp=STACK)

        inmap = kmap[addr >> 3] >> (addr & 7) & 1
        if inmap:
            want, intena = [(a5, addr, 0x4000)], 0xC000
            n["C calls"] += 1
        else:
            want, intena = [], 0x1234
            n["not kept"] += 1
        n["cases"] += 1
        got = []
        if fault:
            got.append(f"fault {fault}")
        for r in REGS:
            if c.r(r) != regs[r]:
                got.append(f"{r} ${c.r(r):08X}, was ${regs[r]:08X}")
        if c.r("a7") != STACK:
            got.append(f"a7 ${c.r('a7'):X}")
        if c.r("sr") & 0x1F != ccr:
            got.append(f"CCR ${c.r('sr') & 0x1F:02X}, was ${ccr:02X}")
        if calls != want:
            got.append(f"rt_keep_store {calls}, want {want}")
        if int.from_bytes(c.read(INTENA, 2), "big") != intena:
            got.append(f"INTENA last ${int.from_bytes(c.read(INTENA, 2), 'big'):04X}")
        if bytes(c.read(MAP, 0x2000)) != bytes(kmap):
            got.append("the map changed")
        if bytes(c.read(GUEST, 0x10000)) != mem:
            got.append("guest memory changed")
        if got and len(bad) < 8:
            bad.append(f"case {case}: address ${addr:04X} map {inmap}: "
                       + "; ".join(got))
        if got:
            n["bad"] = n.get("bad", 0) + 1
            if a.expect_fail:
                break

    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    for b in bad:
        print(f"keep-entry: {b}")
    print(f"keep-entry: {summary}")
    nbad = n.get("bad", 0)
    if a.expect_fail:
        print(f"keep-entry: {'ok, the plant fails' if nbad else 'FAIL nothing differs'} "
              f"(at case {n['cases']})")
        return 0 if nbad else 1
    short = [k for k in ("C calls", "not kept") if n[k] < 20]
    if nbad or short:
        print(f"keep-entry: FAIL ({nbad} cases differ{'; too few: ' + ', '.join(short) if short else ''})")
        return 1
    print(f"keep-entry: ok ({n['cases']} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
