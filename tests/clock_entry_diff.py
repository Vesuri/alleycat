#!/usr/bin/env python3
"""The guest clock's entries (src/runtime/entries.s, CLOCK: antic_r_vcount, pokey_r_random_c,
antic_w_wsync; pokey_r_random's path without C is tests/clock_fast_diff.py's) on the host 68000 core (make test-pace, docs/runtime.md "Pacing").

The macro and its three entries are cut from entries.s and assembled alone (tests/m68k_core.py's
vasm -m68000), with their data at fixed addresses and a stub for each C function that records
its arguments, reads INTENA as the call finds it, and returns a value. Each case sets the
handler flags (g_inVbi, g_inDli), the registers and INTENA's last value at random, and calls
one entry. Against the contract:

- the C function is called once, with a5 and d6.w as its two arguments;
- in main code (both flags clear) INTENA is $4000 during the call (the VBI masked while a5 is
  read: the VBI's fold writes it) and $C000 at the end;
- in a handler (either flag set) INTENA is never written: the handler runs under its own mask,
  and a band generator under the main-code access's that evaluates it (a VBI let in there
  swaps the frame under the handler);
- d7's low byte is the call's value; d0-d6 and a0-a6 are kept, and the stack is balanced.

--plant NAME: the macro with one deliberate error; the run must then fail (--expect-fail), and
stops at the first case that does.

usage: clock_entry_diff.py [--cases N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "clock-entry: ok (...)" or "clock-entry: FAIL ...".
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
INVBI, INDLI, INTENA = 0x22000, 0x22001, 0x22002
CODE, STACK = 0x1000, 0x1F000
FUNCS = ("rt_clock_vcount", "rt_clock_random", "rt_clock_wsync")
ENTRY = ("antic_r_vcount", "pokey_r_random_c", "antic_w_wsync")

PLANTS = {
    "handler": ("\tbne.s\t.in\\@\n", "\tnop\n"),
    "unmask": ("\tbne.s\t.out\\@\n\tmove.w\t#$c000,rt_intena\n", "\tbne.s\t.out\\@\n\tnop\n"),
    "mask": ("\tmove.w\t#$4000,rt_intena\n.in\\@:", "\tnop\n.in\\@:"),
    "flag": ("\tor.b\tg_inDli,d0\n", "\tnop\n"),
    "result": ("\tmove.b\td0,d7\n", "\tnop\n"),
}


def macro_text(plant: str | None) -> str:
    src = ENTRIES.read_text()
    a = src.index("CLOCK\tmacro")
    end = "\tCLOCK\tantic_w_wsync,rt_clock_wsync\n"
    text = src[a:src.index(end, a) + len(end)]
    if plant:
        old, new = PLANTS[plant]
        if text.count(old) != 1:
            raise SystemExit(f"clock-entry: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    return text


def program(plant: str | None, tmp: Path) -> tuple[bytes, dict]:
    head = "\n".join(f"{n}\tequ\t${v:x}" for n, v in (
        ("g_inVbi", INVBI), ("g_inDli", INDLI), ("rt_intena", INTENA)))
    calls = "".join(f"call{k}:\tjsr\t{e}\n\tbra.w\tdone\n" for k, e in enumerate(ENTRY))
    stubs = "".join(f"{f}:\trts\n" for f in FUNCS)
    src = (f"{head}\n\torg\t${CODE:x}\n{calls}done:\tnop\n{macro_text(plant)}{stubs}")
    code = M.assemble(src, tmp / "clock_entry.bin")
    # the labels: the three calls of one size each (vasm may shorten the jsr); done the first
    # nop; the stubs the last three rts
    done = code.index(b"\x4e\x71")
    if done % 3:
        raise SystemExit(f"clock-entry: FAIL the calls' layout ({done})")
    n = len(code)
    lab = {"call": [CODE + done // 3 * k for k in range(3)], "done": CODE + done,
           "funcs": [CODE + n - 6 + 2 * k for k in range(3)]}
    return code, lab


def r16(c, a):
    return int.from_bytes(c.read(a, 2), "big")


def r32(c, a):
    return int.from_bytes(c.read(a, 4), "big")


REGS = ("d0", "d1", "d2", "d3", "d4", "d5", "d6", "a0", "a1", "a2", "a3", "a4", "a5", "a6")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=600)
    ap.add_argument("--seed", type=int, default=23)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"clock-entry: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        code, lab = program(a.plant, Path(td))
    c = M.Core()
    c.map(0, 0x40000)
    c.write(CODE, code)
    seen: list[tuple] = []
    value = [0]

    def stub(k):
        def fn(core):
            sp = core.r("a7")
            seen.append((k, r32(core, sp + 4), r32(core, sp + 8), r16(core, INTENA)))
            core.w("d0", value[0])
            return False
        return fn
    for k, f in enumerate(lab["funcs"]):
        c.stubs[f] = stub(k)
    c.stubs[lab["done"]] = lambda core: True
    c.watch = (INTENA, INTENA + 2)
    bad: list[str] = []
    n = {"cases": 0, "main": 0, "handler": 0}
    for case in range(a.cases):
        k = rng.randrange(3)
        vbi, dli = rng.choice(((0, 0), (0, 0), (1, 0), (0, 1), (1, 1)))
        c.write(INVBI, bytes([vbi]))
        c.write(INDLI, bytes([dli]))
        before = rng.choice((0x4000, 0xC000, 0x1234))
        c.write(INTENA, before.to_bytes(2, "big"))
        regs = {r: rng.getrandbits(32) for r in REGS}
        regs["d7"] = rng.getrandbits(32)
        for r, v in regs.items():
            c.w(r, v)
        value[0] = rng.getrandbits(32)
        seen.clear()
        c.written.clear()
        fault = c.run(lab["call"][k], 0xFFFFF0, sr=0x2000, sp=STACK)
        got = []
        if fault:
            got.append(f"fault: {fault}")
        if len(seen) != 1 or seen[0][0] != k:
            got.append(f"C calls {[(FUNCS[s[0]]) for s in seen]}, want one of {FUNCS[k]}")
        else:
            _, a5, d6, during = seen[0]
            if a5 != regs["a5"] or d6 != regs["d6"] & 0xFFFF:
                got.append(f"the call's arguments ${a5:08X} ${d6:X}, want a5 ${regs['a5']:08X} "
                           f"and d6.w ${regs['d6'] & 0xFFFF:X}")
            if vbi or dli:
                if c.written:
                    got.append("INTENA written in a handler")
                elif during != before:
                    got.append(f"INTENA ${during:04X} during the call in a handler, was "
                               f"${before:04X}")
            else:
                if during != 0x4000:
                    got.append(f"INTENA ${during:04X} during the call in main code, want $4000")
                if r16(c, INTENA) != 0xC000:
                    got.append(f"INTENA ${r16(c, INTENA):04X} after the call in main code, "
                               f"want $C000")
        for r in REGS:
            if c.r(r) != regs[r] and r != "a7":
                got.append(f"{r} ${c.r(r):08X}, was ${regs[r]:08X}")
        want7 = (regs["d7"] & ~0xFF) | (value[0] & 0xFF)
        if c.r("d7") != want7:
            got.append(f"d7 ${c.r('d7'):08X}, want ${want7:08X}")
        if c.r("a7") != STACK:
            got.append(f"the stack ${c.r('a7'):X}, want ${STACK:X}")
        n["cases"] += 1
        n["handler" if vbi or dli else "main"] += 1
        if got:
            bad.append(f"case {case} ({ENTRY[k]}, g_inVbi {vbi}, g_inDli {dli}): "
                       + "; ".join(got))
            if a.expect_fail:
                break
    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    if a.expect_fail:
        if bad:
            print(bad[0])
        print(f"clock-entry: {'ok, the plant fails' if bad else 'FAIL nothing differs'} "
              f"({summary})")
        return 0 if bad else 1
    for b in bad[:10]:
        print("clock-entry:", b)
    if bad:
        print(f"clock-entry: FAIL {len(bad)} cases ({summary})")
        return 1
    print(f"clock-entry: ok ({summary})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
