#!/usr/bin/env python3
"""The colour entries (src/runtime/entries.s, COLLATCH: gtia_w_colpm0 ... gtia_w_colbk) on the
host 68000 core (make test-present, docs/runtime.md "The presenter").

The macro and its nine entries are cut from entries.s and assembled alone (tests/m68k_core.py's
vasm -m68000), with their data at fixed addresses and a stub for rt_present_col that records
its arguments, INTENA and the latch as the call finds them, and clobbers C's scratch registers
(d0, d1, a0, a1). Each case sets at random the handler flags (g_inVbi, g_inDli), the latch, d7
(the latched value or another), the other registers and INTENA's last value, and calls one
entry. Against the contract:

- the latch byte at the entry's index is d7's low byte, and no other latch byte changes;
- in main code (both flags clear), a write of another value than the latch's calls
  rt_present_col once, with a5 and (index << 8 | the value), the latch already written: INTENA
  is $4000 from before the latch is read to after the call and $C000 at the end; a write of the
  value latched calls nothing, its INTENA writes the mask and the unmask;
- every write in a handler calls nothing and leaves INTENA alone;
- every register but a0 and a1 is kept (the entry contract, translator/chips.py), and the
  stack is balanced.

--plant NAME: the macro with one deliberate error; the run must then fail (--expect-fail), and
stops at the first case that does.

usage: col_entry_diff.py [--cases N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "col-entry: ok (...)" or "col-entry: FAIL ...".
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
INVBI, INDLI, INTENA, LATCH = 0x22000, 0x22001, 0x22002, 0x22100
CODE, STACK = 0x1000, 0x1F000
ENTRY = ("gtia_w_colpm0", "gtia_w_colpm1", "gtia_w_colpm2", "gtia_w_colpm3", "gtia_w_colpf0",
         "gtia_w_colpf1", "gtia_w_colpf2", "gtia_w_colpf3", "gtia_w_colbk")

PLANTS = {
    "same": ("\tbeq.s\t.same\\@\n", ""),
    "handler": ("\ttst.b\tg_inDli\n\tbne.s\t.int\\@\n", ""),
    "order": ("\tmove.w\t#$4000,rt_intena\n\tcmp.b\trt_chip_latch+\\2,d7\n",
              "\tcmp.b\trt_chip_latch+\\2,d7\n\tmove.w\t#$4000,rt_intena\n"),
    "latch-after": ("\tmove.b\td7,rt_chip_latch+\\2\n\tmovem.l\td0-d1,-(a7)\n",
                    "\tmovem.l\td0-d1,-(a7)\n"),
    "unmask": (".same\\@:\tmove.w\t#$c000,rt_intena\n", ".same\\@:\n"),
    "index": ("\tori.w\t#\\2<<8,d0\n", "\tori.w\t#(\\2+1)<<8,d0\n"),
    "a5": ("\tmove.l\ta5,-(a7)\n", "\tmove.l\ta4,-(a7)\n"),
    "d1": ("\tmovem.l\t(a7)+,d0-d1\n", "\tmovem.l\t(a7)+,d0\n\taddq.l\t#4,a7\n"),
    "int-latch": (".int\\@:\tmove.b\td7,rt_chip_latch+\\2\n", ".int\\@:\n"),
}


def macro_text(plant: str | None) -> str:
    src = ENTRIES.read_text()
    a = src.index("COLLATCH\tmacro")
    text = src[a:src.index("\tendm\n", a) + 6]
    if plant:
        old, new = PLANTS[plant]
        if text.count(old) != 1:
            raise SystemExit(f"col-entry: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    for k, e in enumerate(ENTRY):
        line = f"\tCOLLATCH\t{e},${0x12 + k:x}\n"
        if src.count(line) != 1:
            raise SystemExit(f"col-entry: FAIL entries.s has {src.count(line)} of {line.strip()}")
        text += line
    return text


def program(plant: str | None, tmp: Path) -> tuple[bytes, dict]:
    head = "\n".join(f"{n}\tequ\t${v:x}" for n, v in (
        ("g_inVbi", INVBI), ("g_inDli", INDLI), ("rt_intena", INTENA), ("rt_chip_latch", LATCH)))
    calls = "".join(f"call{k}:\tjsr\t{e}\n\tbra.w\tdone\n" for k, e in enumerate(ENTRY))
    src = (f"{head}\n\torg\t${CODE:x}\n{calls}done:\tnop\n{macro_text(plant)}"
           f"rt_present_col:\n\trts\n")
    code = M.assemble(src, tmp / "col_entry.bin")
    done = code.index(b"\x4e\x71")
    if done % len(ENTRY):
        raise SystemExit(f"col-entry: FAIL the calls' layout ({done})")
    step = done // len(ENTRY)
    lab = {"call": [CODE + step * k for k in range(len(ENTRY))], "done": CODE + done,
           "stub": CODE + len(code) - 2}
    return code, lab


def r16(c, a):
    return int.from_bytes(c.read(a, 2), "big")


def r32(c, a):
    return int.from_bytes(c.read(a, 4), "big")


REGS = ("d0", "d1", "d2", "d3", "d4", "d5", "d6", "d7", "a2", "a3", "a4", "a5", "a6")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=800)
    ap.add_argument("--seed", type=int, default=18)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"col-entry: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        code, lab = program(a.plant, Path(td))
    c = M.Core()
    c.map(0, 0x40000)
    c.write(CODE, code)
    seen: list[tuple] = []
    order: list[str] = []       # INTENA's values, the latch's reads and writes, in order

    def stub(core):
        sp = core.r("a7")
        seen.append((r32(core, sp + 4), r32(core, sp + 8), r16(core, INTENA),
                     core.read(LATCH, 0x50)))
        for r in ("d0", "d1", "a0", "a1"):
            core.w(r, 0xDEAD0000 | len(r))
        return False
    c.stubs[lab["stub"]] = stub
    c.stubs[lab["done"]] = lambda core: True

    @M.U.MEM_CB
    def write(h, kind, addr, size, value, user):
        if addr == INTENA and size == 2:
            order.append(f"INTENA ${value & 0xFFFF:04X}")
        elif LATCH <= addr < LATCH + 0x50:
            order.append("latch")
        return True

    @M.U.MEM_CB
    def read(h, kind, addr, size, value, user):
        if LATCH <= addr < LATCH + 0x50:
            order.append("read")
        return True
    c.e.hook(M.U.HOOK_MEM_WRITE, write)
    c.e.hook(M.U.HOOK_MEM_READ, read)
    bad: list[str] = []
    n = {"cases": 0, "recorded": 0, "same": 0, "handler": 0}
    for case in range(a.cases):
        k = rng.randrange(len(ENTRY))
        idx = 0x12 + k
        vbi, dli = rng.choice(((0, 0), (0, 0), (0, 0), (1, 0), (0, 1), (1, 1)))
        c.write(INVBI, bytes([vbi]))
        c.write(INDLI, bytes([dli]))
        before = rng.choice((0x4000, 0xC000, 0x1234))
        c.write(INTENA, before.to_bytes(2, "big"))
        latch = bytearray(rng.getrandbits(8) for _ in range(0x50))
        c.write(LATCH, bytes(latch))
        regs = {r: rng.getrandbits(32) for r in REGS}
        if rng.random() < 0.3:
            regs["d7"] = regs["d7"] & ~0xFF | latch[idx]
        for r, v in regs.items():
            c.w(r, v)
        v = regs["d7"] & 0xFF
        handler = bool(vbi or dli)
        rec = not handler and v != latch[idx]
        seen.clear()
        order.clear()
        fault = c.run(lab["call"][k], 0xFFFFF0, sr=0x2000, sp=STACK)
        got = []
        if fault:
            got.append(f"fault: {fault}")
        want = bytearray(latch)
        want[idx] = v
        if bytes(c.read(LATCH, 0x50)) != bytes(want):
            got.append("the latch is not the value at its index alone")
        if rec:
            if len(seen) != 1:
                got.append(f"{len(seen)} calls of rt_present_col, want 1")
            else:
                a5, regval, during, at = seen[0]
                if a5 != regs["a5"] or regval != (idx << 8 | v):
                    got.append(f"the call's arguments ${a5:08X} ${regval:X}, want a5 "
                               f"${regs['a5']:08X} and ${idx << 8 | v:X}")
                if during != 0x4000:
                    got.append(f"INTENA ${during:04X} during the call, want $4000")
                if at[idx] != v:
                    got.append("the latch not written before the call")
            if order != ["INTENA $4000", "read", "latch", "INTENA $C000"]:
                got.append(f"the accesses {order}, want the mask, the compare, the latch, the "
                           f"unmask")
        elif not handler:
            if seen:
                got.append(f"rt_present_col called {len(seen)} times, want none")
            if order != ["INTENA $4000", "read", "INTENA $C000"]:
                got.append(f"the accesses {order}, want the mask, the compare, the unmask")
        else:
            if seen:
                got.append(f"rt_present_col called {len(seen)} times in a handler, want none")
            if order[-1:] != ["latch"] or any(o.startswith("INTENA") for o in order):
                got.append(f"the accesses {order}, want the latch alone")
        for r in REGS:
            if c.r(r) != regs[r]:
                got.append(f"{r} ${c.r(r):08X}, was ${regs[r]:08X}")
        if c.r("a7") != STACK:
            got.append(f"the stack ${c.r('a7'):X}, want ${STACK:X}")
        n["cases"] += 1
        n["handler" if handler else "recorded" if rec else "same"] += 1
        if got:
            bad.append(f"case {case} ({ENTRY[k]}, ${v:02X} over ${latch[idx]:02X}, g_inVbi {vbi}, "
                       f"g_inDli {dli}): " + "; ".join(got))
            if a.expect_fail:
                break
    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    if a.expect_fail:
        if bad:
            print(bad[0])
        print(f"col-entry: {'ok, the plant fails' if bad else 'FAIL nothing differs'} ({summary})")
        return 0 if bad else 1
    for b in bad[:10]:
        print("col-entry:", b)
    short = [k for k in ("recorded", "same", "handler") if n[k] < 50]
    if bad or short:
        print(f"col-entry: FAIL {len(bad)} cases{'; too few: ' + ', '.join(short) if short else ''}"
              f" ({summary})")
        return 1
    print(f"col-entry: ok ({summary})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
