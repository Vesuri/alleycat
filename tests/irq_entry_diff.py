#!/usr/bin/env python3
"""The level-3 entry's head and the level-1/2 return (src/runtime/entries.s, rt_level3 and
rt_level12) on the host 68000 core (make test-pace, docs/runtime.md "Takeover").

Two pieces are cut from entries.s and assembled alone (tests/m68k_core.py's vasm -m68000), the
custom chips' registers mapped as memory, INTENA modelled with its set/clear writes:

- rt_level12, the return from exec's level-1 and level-2 handlers. Each case starts it as exec's
  RTE leaves it (IPL 2, the CPU's frame on the stack, returning to user mode or to a lower
  interrupt), with VERTB and COPER owed or not (rt_irq_owed, their enables off). At one
  instruction boundary drawn at random, where the CPU's mask lets a level-3 interrupt in, a VBI
  comes and is owed, as rt_level3 owes it there (its enable off, rt_irq_owed's bit set). Against
  the contract: back to user mode, nothing stays owed and every owed enable is on again; back to
  an interrupt, rt_irq_owed and INTENA are as they were (the outer return enables them); d0 and
  the stack are kept.
- rt_level3's head, up to its VERTB and COPER paths. With INTENAR's master enable clear (an
  interrupt a 68040/060 took after main code's mask write, which it can still hold) it returns
  at once and writes nothing, the request kept for the unmask; with it set, COPER goes to the
  DLI's path, VERTB to the VBI's, and anything else is the blitter's, dropped.

--plant NAME: one deliberate error (the mask raised after the owed test in rt_level12, as before
the fix; the master enable's test left out); the run must then fail (--expect-fail), and stops
at the first case that does.

usage: irq_entry_diff.py [--cases N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "irq-entry: ok (...)" or "irq-entry: FAIL ...".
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
U = M.U

ENTRIES = REPO / "src/runtime/entries.s"
OWED = 0x22004
CODE, STACK = 0x1000, 0x1F000
CUSTOM = 0xDFF000
INTENAR, INTREQR, INTENA, INTREQ = 0xDFF01C, 0xDFF01E, 0xDFF09A, 0xDFF09C

L12_ORDER = ("\tori.w\t#$0700,sr\t\t; before the test: a VBI between them would be owed and lost\n"
             "\ttst.w\trt_irq_owed\n\tbeq.s\t.rte\n\tbtst\t#5,(a7)"
             "\t\t\t; back to an interrupt: it returns through here or rt_level3\n"
             "\tbne.s\t.rte\n",
             "\ttst.w\trt_irq_owed\n\tbeq.s\t.rte\n\tbtst\t#5,(a7)\n\tbne.s\t.rte\n"
             "\tori.w\t#$0700,sr\n")
PLANTS = {
    "order": ("level12", L12_ORDER),
    "master": ("level3", ("\tbtst\t#6,$dff01c", "\tbra.s\t.on\n\tbtst\t#6,$dff01c")),
}


def cut(src: str, begin: str, end: str, keep_end: bool) -> str:
    a = src.index(begin)
    b = src.index(end, a)
    return src[a:b + len(end)] if keep_end else src[a:b]


def program(part: str, plant: str | None, tmp: Path) -> tuple[bytes, str]:
    src = ENTRIES.read_text()
    if part == "level12":
        text = cut(src, "rt_level12:\n", "\n.rte:\trte\n", True)
        head = f"rt_irq_owed\tequ\t${OWED:x}\n"
    else:
        text = cut(src, "rt_level3:\n", ".vertb:\t", False) + ".vertb:\tnop\n.coper:\tnop\n"
        head = ""
    if plant and PLANTS[plant][0] == part:
        old, new = PLANTS[plant][1]
        if text.count(old) != 1:
            raise SystemExit(f"irq-entry: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    asm = f"{head}\torg\t${CODE:x}\n{text}"
    return M.assemble(asm, tmp / f"irq_{part}.bin"), text


def insns(c: M.Core, code: bytes) -> list[tuple[int, str]]:
    return [(i.address, i.mnemonic) for i in c.md.disasm(code, CODE)]


def r16(c, a):
    return int.from_bytes(c.read(a, 2), "big")


class Chips:
    """INTENA's set/clear writes into INTENAR; the writes to the custom chips, recorded."""

    def __init__(self, c: M.Core):
        self.c = c
        self.writes: list[tuple[int, int]] = []

        @U.MEM_CB
        def hook(h, kind, addr, size, value, user):
            if CUSTOM <= addr < CUSTOM + 0x200:
                self.writes.append((addr, value & 0xFFFF))
                if addr == INTENA and size == 2:
                    self.set_intena(value & 0xFFFF)
            return True
        self.hook = hook
        c.e.hook(U.HOOK_MEM_WRITE, hook)

    def intena(self) -> int:
        return r16(self.c, INTENAR)

    def set_intena(self, v: int) -> None:
        cur = self.intena()
        cur = cur | (v & 0x7FFF) if v & 0x8000 else cur & ~v
        self.c.e.write(INTENAR, (cur & 0x7FFF).to_bytes(2, "big"))  # no flush in a hook


def level12(c: M.Core, chips: Chips, code: bytes, rng: random.Random, a, bad: list, n: dict):
    lst = insns(c, code)
    rte = [ad for ad, m in lst if m == "rte"]
    if len(rte) != 1:
        raise SystemExit(f"irq-entry: FAIL rt_level12 has {len(rte)} RTEs")
    state = {}

    def boundary(addr):
        def fn(core):
            if state["at"] == addr and core.r("sr") & 0x700 < 0x300:
                owed = r16(core, OWED)
                core.e.write(OWED, (owed | 0x20).to_bytes(2, "big"))
                chips.set_intena(0x0020)
                state["came"] = True
            return addr == rte[0]
        return fn
    for ad, _ in lst:
        c.stubs[ad] = boundary(ad)
    for case in range(a.cases):
        owed = rng.choice((0, 0, 0x20, 0x10, 0x30))
        user = rng.random() < 0.7
        fsr = rng.choice((0x0000, 0x0004, 0x0010)) if user else rng.choice((0x2100, 0x2004))
        # INTENA: master and the others' bits at random, VERTB and COPER on unless owed
        en = 0x4000 | (rng.getrandbits(14) & ~0x30) | (0x30 & ~owed)
        c.write(INTENAR, en.to_bytes(2, "big"))
        c.write(OWED, owed.to_bytes(2, "big"))
        sp = STACK - 6
        c.write(sp, fsr.to_bytes(2, "big") + (0x4000).to_bytes(4, "big"))
        d0 = rng.getrandbits(32)
        c.w("d0", d0)
        state["at"] = rng.choice([ad for ad, _ in lst])
        state["came"] = False
        chips.writes.clear()
        fault = c.run(CODE, 0xFFFFF0, sr=0x2200, sp=sp)
        got = []
        if fault:
            got.append(f"fault: {fault}")
        if c.r("a7") != sp:
            got.append(f"the stack ${c.r('a7'):X}, want ${sp:X}")
        if c.r("d0") != d0:
            got.append(f"d0 ${c.r('d0'):08X}, was ${d0:08X}")
        now_owed, now_en = r16(c, OWED), chips.intena()
        came = 0x20 if state["came"] else 0
        if user:
            if now_owed:
                got.append(f"back to user mode with ${now_owed:04X} still owed (a VBI came at "
                           f"${state['at']:X}: {bool(came)})")
            want = owed | came
            if now_en & want != want:
                got.append(f"back to user mode with INTENA ${now_en:04X}, owed ${want:04X} "
                           f"not all enabled")
        else:
            if now_owed != owed | came:
                got.append(f"back to an interrupt, owed ${now_owed:04X}, want ${owed | came:04X}")
            want_en = en & ~came
            if now_en != want_en:
                got.append(f"back to an interrupt, INTENA ${now_en:04X}, want ${want_en:04X}")
        n["level12"] += 1
        n["vbi in it"] += bool(came)
        if got:
            bad.append(f"rt_level12 case {case} (owed ${owed:02X}, to "
                       f"{'user' if user else 'an interrupt'}): " + "; ".join(got))
            if a.expect_fail:
                return
    for ad, _ in lst:
        c.stubs.pop(ad, None)


def level3(c: M.Core, chips: Chips, code: bytes, rng: random.Random, a, bad: list, n: dict):
    lst = insns(c, code)
    ends = {ad: m for ad, m in lst if m == "rte"}
    vertb, coper = lst[-2][0], lst[-1][0]
    ends[vertb], ends[coper] = "vertb", "coper"
    where = {}
    first_rte = min(ad for ad, m in ends.items() if m == "rte")

    def end(addr):
        def fn(core):
            where["at"] = addr
            return True
        return fn
    for ad in ends:
        c.stubs[ad] = end(ad)
    for case in range(a.cases):
        master = rng.random() < 0.5
        en = (rng.getrandbits(14) | 0x30) | (0x4000 if master else 0)
        req = rng.choice((0x0020, 0x0010, 0x0030, 0x0040, 0x0000)) | (rng.getrandbits(14) & 0x3F8F)
        c.write(INTENAR, en.to_bytes(2, "big"))
        c.write(INTREQR, req.to_bytes(2, "big"))
        fsr = rng.choice((0x0000, 0x2100, 0x2200))
        sp = STACK - 6
        c.write(sp, fsr.to_bytes(2, "big") + (0x4000).to_bytes(4, "big"))
        chips.writes.clear()
        where.clear()
        fault = c.run(CODE, 0xFFFFF0, sr=0x2300, sp=sp)
        got = []
        if fault:
            got.append(f"fault: {fault}")
        at = where.get("at")
        if not master:
            if at != first_rte:
                got.append(f"master enable clear: reached {ends.get(at, at)}, want the RTE at "
                           f"${first_rte:X}")
            if chips.writes:
                got.append(f"master enable clear: wrote {chips.writes}")
        else:
            want = "coper" if req & 0x10 else "vertb" if req & 0x20 else "rte"
            if ends.get(at) != want:
                got.append(f"reached {ends.get(at, at)}, want {want}")
            if want == "rte" and chips.writes != [(INTREQ, 0x0040)]:
                got.append(f"the blitter's drop wrote {chips.writes}")
            if want != "rte" and chips.writes:
                got.append(f"wrote {chips.writes} before its path")
        if c.r("a7") != sp:
            got.append(f"the stack ${c.r('a7'):X}, want ${sp:X}")
        n["level3"] += 1
        n["master off"] += not master
        if got:
            bad.append(f"rt_level3 case {case} (INTENAR ${en:04X}, INTREQR ${req:04X}): "
                       + "; ".join(got))
            if a.expect_fail:
                return
    for ad in ends:
        c.stubs.pop(ad, None)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=400)
    ap.add_argument("--seed", type=int, default=29)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"irq-entry: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        code12, _ = program("level12", a.plant, Path(td))
        code3, _ = program("level3", a.plant, Path(td))
    bad: list[str] = []
    n = {"level12": 0, "vbi in it": 0, "level3": 0, "master off": 0}
    for part, code, fn in (("level12", code12, level12), ("level3", code3, level3)):
        c = M.Core()
        c.map(0, 0x40000)
        c.map(0xDF0000, 0x10000)
        c.write(CODE, code)
        chips = Chips(c)
        fn(c, chips, code, rng, a, bad, n)
        if bad and a.expect_fail:
            break
    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    if a.expect_fail:
        if bad:
            print(bad[0])
        print(f"irq-entry: {'ok, the plant fails' if bad else 'FAIL nothing differs'} ({summary})")
        return 0 if bad else 1
    for b in bad[:10]:
        print("irq-entry:", b)
    if bad:
        print(f"irq-entry: FAIL {len(bad)} cases ({summary})")
        return 1
    print(f"irq-entry: ok ({summary})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
