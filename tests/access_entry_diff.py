#!/usr/bin/env python3
"""rt_keep and rt_pm_store (src/runtime/entries.s) on the host 68000 core against the access
log's rule (make test-present, docs/runtime.md "The access log").

Each entry is cut from entries.s and assembled alone (tests/m68k_core.py's vasm -m68000), with its
data at fixed addresses and stubs for the C it calls (rt_access_full, rt_keep_store,
rt_collide_store) that record their arguments and INTENA and clobber C's scratch registers (d0,
d1, a0, a1). Each case sets at random the log's end (empty, part full, one entry short of full),
the handler flags, a5, the registers and the CCR, and the store: for rt_keep a1 a host address
(guest memory's base plus a guest address near rt_keep_map's set bytes and their bit edges, the
map dense or sparse); for rt_pm_store d6 a guest address in and around $A300-$A7FF, a6 guest
memory's base + $8000. Then it calls the entry once. Against the rule:

- a store the entry takes (rt_keep: the byte's bit in rt_keep_map; rt_pm_store: $A300-$A7FF)
  outside a handler appends one 8-byte entry at the log's end: a5, the guest address, the byte
  guest memory holds there, the kind (0 rt_keep, 1 rt_pm_store); with INTENA masked ($4000)
  from before the append and enabled ($C000) last; and when the end reaches the limit,
  rt_access_full is called once, with INTENA masked, after the entry is in;
- in a handler (g_inVbi or g_inDli) such a store calls C once (rt_keep_store, rt_collide_store)
  with a5 and the guest address (zero-extended), and appends nothing;
- any other store calls nothing, appends nothing and leaves INTENA;
- the map and guest memory are unchanged, the log's bytes past the new entry too, every register
  and the CCR are kept, and the stack is balanced.

--plant NAME: an entry with one deliberate error; the run must then fail (--expect-fail), and
stops at the first case that does.

usage: access_entry_diff.py [--cases N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "access-entry: ok (...)" or "access-entry: FAIL ...".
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

MAP, GUESTP, INTENA, INVBI, END, LIMIT = 0x20000, 0x24000, 0x24004, 0x24006, 0x24008, 0x2400C
LOG, LOG_N = 0x25000, 16                # a short log: full in a few cases
GUEST = 0x40000
CODE, STACK = 0x1000, 0x1F000

# (entry, old, new): each old text occurs once in its entry
PLANTS = {
    "keep-map": ("keep", "\tbeq.s\t.out\t\t\t; no byte a store keeps, or done for the frame", "\tnop"),
    "keep-address": ("keep", "\tsub.l\trt_guest,d1\t\t; the guest address", "\tsub.l\trt_guest,d1\n\taddq.w\t#1,d1"),
    "keep-byte": ("keep", "\tmove.b\t(a1),(a0)+\t\t; the byte before", "\tmove.b\t1(a1),(a0)+"),
    "keep-kind": ("keep", "\tclr.b\t(a0)+\t\t\t; a keep", "\tst\t(a0)+"),
    "keep-a5": ("keep", "\tmovea.l\trt_alog_end,a0\n\tmove.l\ta5,(a0)+", "\tmovea.l\trt_alog_end,a0\n\tmove.l\ta4,(a0)+"),
    "keep-full": ("keep", "\tcmpa.l\trt_alog_limit,a0\n\tbcs.s\t.done\n\tmove.l\ta1,-(a7)", "\tcmpa.l\trt_alog_limit,a0\n\tbls.s\t.done\n\tmove.l\ta1,-(a7)"),
    "keep-a1": ("keep", "\tjsr\trt_access_full\n\tmovea.l\t(a7)+,a1", "\tjsr\trt_access_full\n\taddq.l\t#4,a7"),
    "keep-handler": ("keep", "\ttst.w\tg_inVbi\n\tbne.s\t.c\t\t\t; in a handler: C stops\n\tmove.w\t#$4000,rt_intena\n\tmovea.l\trt_alog_end,a0\n\tmove.l\ta5,(a0)+\n\tmove.w\td1", "\ttst.b\tg_inVbi\n\tbne.s\t.c\n\tmove.w\t#$4000,rt_intena\n\tmovea.l\trt_alog_end,a0\n\tmove.l\ta5,(a0)+\n\tmove.w\td1"),
    "keep-unmask": ("keep", "\tmovea.l\t(a7)+,a1\n.done:\tmove.w\t#$c000,rt_intena", "\tmovea.l\t(a7)+,a1\n.done:\tnop"),
    "keep-ccr": ("keep", ".out:\tmovem.l\t(a7)+,d0-d1/a0\n\tmove.w\t(a7)+,ccr", ".out:\tmovem.l\t(a7)+,d0-d1/a0\n\taddq.l\t#2,a7"),
    "pm-range": ("pm", "\tcmpi.w\t#$a800,d6\n\tbcc.s\t.out", "\tcmpi.w\t#$a7ff,d6\n\tbcc.s\t.out"),
    "pm-byte": ("pm", "\teori.w\t#$8000,d0", "\teori.w\t#$8001,d0"),
    "pm-kind": ("pm", "\tmove.b\t#1,(a0)+\t\t; a PM store", "\tclr.b\t(a0)+"),
    "pm-address": ("pm", "\tmove.w\td6,(a0)+\n", "\tmove.w\td0,(a0)+\n"),
    "pm-full": ("pm", "\tcmpa.l\trt_alog_limit,a0\n\tbcs.s\t.done\n\tmovem.l\td1/a1,-(a7)", "\tcmpa.l\trt_alog_limit,a0\n\tbra.s\t.done\n\tmovem.l\td1/a1,-(a7)"),
    "pm-mask": ("pm", "\tbne.s\t.c\t\t\t; in a handler: C stops\n\tmove.w\t#$4000,rt_intena\n\tmove.w\td6,d0", "\tbne.s\t.c\n\tmove.w\td6,d0"),
    "pm-handler": ("pm", "\tbne.s\t.c\t\t\t; in a handler: C stops\n\tmove.w\t#$4000,rt_intena\n\tmove.w\td6,d0", "\tnop\n\tmove.w\t#$4000,rt_intena\n\tmove.w\td6,d0"),
    "pm-regs": ("pm", "\tjsr\trt_access_full\n\tmovem.l\t(a7)+,d1/a1", "\tjsr\trt_access_full\n\taddq.l\t#8,a7"),
}


def entry_text(which: str, plant: str | None) -> str:
    src = ENTRIES.read_text()
    a = src.index("rt_keep:\n" if which == "keep" else "rt_pm_store:\n")
    b = src.index("\n\n", a)
    text = src[a:b + 1]
    if plant and PLANTS[plant][0] == which:
        _, old, new = PLANTS[plant]
        if text.count(old) != 1:
            raise SystemExit(f"access-entry: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    return text


def program(which: str, plant: str | None, tmp: Path) -> tuple[bytes, dict]:
    head = "\n".join(f"{n}\tequ\t${v:x}" for n, v in (
        ("rt_keep_map", MAP), ("rt_guest", GUESTP), ("rt_intena", INTENA), ("g_inVbi", INVBI),
        ("rt_alog_end", END), ("rt_alog_limit", LIMIT)))
    name = "rt_keep" if which == "keep" else "rt_pm_store"
    stub = "rt_keep_store" if which == "keep" else "rt_collide_store"
    src = (f"{head}\n\torg\t${CODE:x}\nstart:\tjsr\t{name}\ndone:\tnop\n"
           f"{entry_text(which, plant)}{stub}:\n\trts\nrt_access_full:\n\trts\n")
    code = M.assemble(src, tmp / f"{which}.bin")
    done = code.index(b"\x4e\x71")
    if done not in (4, 6):
        raise SystemExit(f"access-entry: FAIL the call's return at {done}")
    return code, {"start": CODE, "done": CODE + done, "c": CODE + len(code) - 4,
                  "full": CODE + len(code) - 2}


def r32(c, a):
    return int.from_bytes(c.read(a, 4), "big")


REGS = ("d0", "d1", "d2", "d3", "d4", "d5", "d6", "d7", "a0", "a1", "a2", "a3", "a4", "a5", "a6")


def run(which: str, a, rng: random.Random, n: dict, bad: list) -> bool:
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        code, lab = program(which, a.plant, Path(td))
    c = M.Core()
    c.map(0, 0x40000)
    c.map(GUEST, 0x10000)
    c.write(CODE, code)
    calls: list[tuple] = []

    def stub(kind):
        def f(core):
            sp = core.r("a7")
            args = (r32(core, sp + 4), r32(core, sp + 8)) if kind == "c" else ()
            calls.append((kind,) + args + (int.from_bytes(core.read(INTENA, 2), "big"),
                                           r32(core, END)))
            for r in ("d0", "d1", "a0", "a1"):
                core.w(r, 0xDEAD0000 | len(calls))
            return False
        return f
    c.stubs[lab["c"]] = stub("c")
    c.stubs[lab["full"]] = stub("full")
    c.stubs[lab["done"]] = lambda core: True

    for case in range(a.cases):
        regs = {r: rng.getrandbits(32) for r in REGS}
        kmap = bytearray(0x2000)
        if which == "keep":
            dense = rng.random() < 0.5
            kmap = bytearray(rng.getrandbits(8) if dense else
                             rng.choice((0, 0, 0, 1 << rng.randrange(8))) for _ in range(0x2000))
            if rng.random() < 0.6:
                k = rng.randrange(0x2000)
                kmap[k] = rng.choice((1, 0x80, 0xFF, rng.getrandbits(8)))
                addr = 8 * k + rng.randrange(8)
            else:
                addr = rng.randrange(0x10000)
            regs["a1"] = GUEST + addr
            takes = bool(kmap[addr >> 3] >> (addr & 7) & 1)
        else:
            pick = rng.random()
            addr = (rng.choice((0xA2FF, 0xA300, 0xA7FF, 0xA800, rng.randrange(0x10000)))
                    if pick < 0.3 else rng.randrange(0xA300, 0xA800))
            regs["d6"] = (rng.getrandbits(16) << 16) | addr
            regs["a6"] = GUEST + 0x8000
            takes = 0xA300 <= addr < 0xA800
        a5 = regs["a5"]
        vbi = rng.random() < 0.08
        dli = rng.random() < 0.08
        used = rng.choice((0, rng.randrange(LOG_N), LOG_N - 1))
        ccr = rng.getrandbits(5)
        mem = bytes(rng.getrandbits(8) for _ in range(0x100)) * 0x100
        log = bytes(rng.getrandbits(8) for _ in range(8 * LOG_N))
        c.write(GUEST, mem)
        c.write(MAP, bytes(kmap))
        c.write(GUESTP, GUEST.to_bytes(4, "big"))
        c.write(INTENA, b"\x12\x34")
        c.write(INVBI, bytes([0xFF if vbi else 0, 0xFF if dli else 0]))
        c.write(LOG, log)
        c.write(END, (LOG + 8 * used).to_bytes(4, "big"))
        c.write(LIMIT, (LOG + 8 * LOG_N).to_bytes(4, "big"))
        for r, v in regs.items():
            c.w(r, v)
        calls.clear()
        fault = c.run(lab["start"], 0xFFFFF0, sr=0x2000 | ccr, sp=STACK)

        wlog, wend, intena, want = bytearray(log), LOG + 8 * used, 0x1234, []
        if not takes:
            n["not taken"] += 1
        elif vbi or dli:
            want = [("c", a5, addr, 0x1234, wend)]
            n["C calls"] += 1
        else:
            wlog[8 * used:8 * used + 8] = (a5.to_bytes(4, "big") + addr.to_bytes(2, "big") +
                                           bytes([mem[addr], 0 if which == "keep" else 1]))
            wend += 8
            intena = 0xC000
            if used + 1 == LOG_N:
                want = [("full", 0x4000, wend)]
                n["full"] += 1
            else:
                n["appended"] += 1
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
            got.append(f"calls {calls}, want {want}")
        if int.from_bytes(c.read(INTENA, 2), "big") != intena:
            got.append(f"INTENA last ${int.from_bytes(c.read(INTENA, 2), 'big'):04X}")
        if r32(c, END) != wend:
            got.append(f"the end ${r32(c, END):X}, want ${wend:X}")
        if bytes(c.read(LOG, 8 * LOG_N)) != bytes(wlog):
            got.append("the log")
        if bytes(c.read(MAP, 0x2000)) != bytes(kmap):
            got.append("the map changed")
        if bytes(c.read(GUEST, 0x10000)) != mem:
            got.append("guest memory changed")
        if got:
            n["bad"] = n.get("bad", 0) + 1
            if len(bad) < 8:
                bad.append(f"{which} case {case}: address ${addr:04X} takes {takes} vbi {vbi} "
                           f"dli {dli} used {used}: " + "; ".join(got))
            if a.expect_fail:
                return False
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=31)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"access-entry: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    bad: list[str] = []
    n = {"cases": 0, "appended": 0, "full": 0, "C calls": 0, "not taken": 0}
    for which in ("keep", "pm"):
        if a.plant and PLANTS[a.plant][0] != which:
            continue
        if not run(which, a, rng, n, bad):
            break
    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    for b in bad:
        print(f"access-entry: {b}")
    print(f"access-entry: {summary}")
    nbad = n.get("bad", 0)
    if a.expect_fail:
        print(f"access-entry: {'ok, the plant fails' if nbad else 'FAIL nothing differs'} "
              f"(at case {n['cases']})")
        return 0 if nbad else 1
    short = [k for k in ("appended", "full", "C calls", "not taken") if n[k] < 40]
    if nbad or short:
        print(f"access-entry: FAIL ({nbad} cases differ{'; too few: ' + ', '.join(short) if short else ''})")
        return 1
    print(f"access-entry: ok ({n['cases']} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
