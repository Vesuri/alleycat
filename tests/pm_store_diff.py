#!/usr/bin/env python3
"""rt_pm_store (src/runtime/entries.s) on the host 68000 core against collide.cpp's rule
(make test-collide, docs/runtime.md "Collisions").

The entry is cut from entries.s and assembled alone (tests/m68k_core.py's vasm -m68000), with its
data at fixed addresses and a stub for rt_collide_store that records its arguments. Each case
sets a state at random: d6 (in and around $A300-$A7FF), a5 against rt_coll_next, rt_coll_row,
the handler flags, the kept bytes and their list, the kept rows, guest memory; then calls the
entry once. Against the model:

- outside $A300-$A7FF nothing changes; inside, the page's bit (3 + page - $A3) is set in
  rt_coll_dirty, and the row is marked and recorded as pending for the presenter;
- in a handler, or with a5 at or past rt_coll_next, rt_collide_store is called once with a5 and
  the address, and the entry changes nothing itself;
- else a row after rt_coll_row changes nothing; a byte kept already changes nothing; any other
  is kept as collideKeep keeps it: its flag, the byte memory holds, its index on the list, the
  row into the kept rows and the count;
- every register and the CCR are kept, INTENA ends enabled ($C000 last) whenever the entry
  masked it, and the stack is balanced.

--plant NAME: the entry with one deliberate error; the run must then fail
(--expect-fail), and stops at the first case that does.

usage: pm_store_diff.py [--cases N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "pm-store: ok (...)" or "pm-store: FAIL ...".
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

# the data, at fixed addresses
VALID, SHADOW, LIST = 0x20000, 0x20800, 0x21000
N, ROW, NEXT, KLO, KHI = 0x22000, 0x22002, 0x22004, 0x22008, 0x2200A
INVBI, INDLI, STATS, GUESTP, INTENA, DIRTY = 0x2200C, 0x2200D, 0x22010, 0x22020, 0x22030, 0x22032
MAINA4 = 0x22034
PMPENDING, PMPAGES, PMROWS = 0x22038, 0x2203A, 0x22040
PMROW_BYTES = 5 * 32
GUEST = 0x40000
CODE, STACK = 0x1000, 0x1F000

PLANTS = {
    "row-ge": ("\tbgt.w\t.done\t\t\t; not fetched yet in this frame", "\tbge.w\t.done"),
    "kept-again": ("\tbne.s\t.kept\t\t\t; kept already", "\tnop"),
    "next-skip": ("\tcmpa.l\trt_coll_next,a5\n\tbcc.w\t.c\n", "\tcmpa.l\trt_coll_next,a5\n\tnop\n\tnop\n"),
    "handler": ("\ttst.b\tg_inDli\n\tbne.w\t.c\n", "\tnop\n"),
    "ccr": ("\tmove.w\t(a7)+,ccr\n\trts", "\taddq.l\t#2,a7\n\trts"),
    "klo": ("\tmove.w\td1,rt_coll_klo\n", "\tnop\n"),
    "khi": ("\tble.s\t.hi\n", "\tbra.s\t.hi\n"),
    "list": ("\taddq.w\t#1,rt_coll_n\n", "\tnop\n"),
    "count": ("\taddq.l\t#1,g_collideStats+8", "\tnop"),
    "unmask": (".done:\tmove.w\t#$c000,rt_intena", ".done:\tnop"),
    "dirty": ("\tbset\td0,rt_coll_dirty", "\tnop"),
    "pm-dirty": ("\tbset\td6,0(a0,d0.w)", "\tnop"),
    "pm-pages": ("\tbset\td0,rt_pm_pages", "\tnop"),
    "pm-pending": ("\tmove.w\td0,rt_pm_pending", "\tnop"),
}


def entry_text(plant: str | None) -> str:
    src = ENTRIES.read_text()
    a = src.index("rt_pm_store:\n")
    end = ".out:\tmove.w\t(a7)+,ccr\n\trts\n"
    text = src[a:src.index(end, a) + len(end)]
    if plant:
        old, new = PLANTS[plant]
        if text.count(old) != 1:
            raise SystemExit(f"pm-store: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    return text


def program(plant: str | None, tmp: Path) -> tuple[bytes, dict]:
    head = "\n".join(f"{n}\tequ\t${v:x}" for n, v in (
        ("rt_coll_valid", VALID), ("rt_coll_shadow", SHADOW), ("rt_coll_list", LIST),
        ("rt_coll_n", N), ("rt_coll_row", ROW), ("rt_coll_next", NEXT), ("rt_coll_klo", KLO),
        ("rt_coll_khi", KHI), ("g_inVbi", INVBI), ("g_inDli", INDLI),
        ("g_collideStats", STATS), ("rt_guest", GUESTP), ("rt_intena", INTENA),
        ("rt_coll_dirty", DIRTY), ("rt_main_a4", MAINA4),
        ("rt_pm_rows", PMROWS), ("rt_pm_pages", PMPAGES), ("rt_pm_pending", PMPENDING)))
    src = (f"{head}\n\torg\t${CODE:x}\nstart:\tjsr\trt_pm_store\ndone:\tnop\n"
           f"{entry_text(plant)}rt_collide_store:\n\trts\n")
    code = M.assemble(src, tmp / "pm_store.bin")
    # the labels: start at CODE; done the nop after the call (vasm may shorten the jsr);
    # rt_collide_store the last rts
    done = code.index(b"\x4e\x71")
    if done not in (4, 6):
        raise SystemExit(f"pm-store: FAIL the call's return at {done}")
    return code, {"start": CODE, "done": CODE + done, "collide": CODE + len(code) - 2}


def w16(c, a, v):
    c.write(a, (v & 0xFFFF).to_bytes(2, "big"))


def w32(c, a, v):
    c.write(a, (v & 0xFFFFFFFF).to_bytes(4, "big"))


def r16(c, a, signed=False):
    return int.from_bytes(c.read(a, 2), "big", signed=signed)


def r32(c, a):
    return int.from_bytes(c.read(a, 4), "big")


REGS = ("d0", "d1", "d2", "d3", "d4", "d5", "d6", "d7", "a0", "a1", "a2", "a3", "a4", "a5", "a6")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=4000)
    ap.add_argument("--seed", type=int, default=19)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"pm-store: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        code, lab = program(a.plant, Path(td))
    c = M.Core()
    c.map(0, 0x40000)
    c.map(GUEST, 0x10000)
    c.write(CODE, code)
    calls: list[tuple[int, int]] = []
    intena: list[int] = []

    def collide(core):
        sp = core.r("a7")
        calls.append((r32(core, sp + 4), r32(core, sp + 8)))
        return False
    c.stubs[lab["collide"]] = collide
    c.stubs[lab["done"]] = lambda core: True
    c.watch = (INTENA, INTENA + 2)
    bad: list[str] = []
    n = {"cases": 0, "kept": 0, "C calls": 0, "already kept": 0, "not fetched": 0, "outside": 0}

    for case in range(a.cases):
        # the state
        guest = bytearray(rng.getrandbits(8) for _ in range(0x500))
        valid = bytearray(0x500)
        shadow = bytearray(rng.getrandbits(8) for _ in range(0x500))
        lst = []
        for _ in range(rng.choice((0, 0, 3, 40))):
            i = rng.randrange(0x500)
            if not valid[i]:
                valid[i] = 1
                lst.append(i)
        listmem = [rng.getrandbits(16) for _ in range(0x500)]
        for k, i in enumerate(lst):
            listmem[k] = i
        row = rng.choice((-1, rng.randrange(256), rng.randrange(256), 255))
        klo, khi = rng.choice(((256, 0), (rng.randrange(256), rng.randrange(256) + 1)))
        late = rng.getrandbits(32)
        dirty = rng.getrandbits(8)
        vbi = rng.random() < 0.05
        dli = rng.random() < 0.05
        a5 = rng.getrandbits(32) if rng.random() < 0.2 else rng.randrange(0x10000)
        nxt = rng.choice((0, a5, a5 + 1, a5 + rng.randrange(1, 0x1000),
                          max(0, a5 - rng.randrange(1, 100)))) & 0xFFFFFFFF
        pick = rng.random()
        if pick < 0.1:
            addr = rng.choice((0xA2FF, 0xA800, rng.randrange(0x10000)))
        elif pick < 0.4 and lst:
            addr = 0xA300 + rng.choice(lst)
        elif pick < 0.7 and row >= 0:
            addr = 0xA300 + 0x100 * rng.randrange(5) + max(0, min(255, row + rng.randrange(-3, 4)))
        else:
            addr = rng.randrange(0xA300, 0xA800)
        d6 = (rng.getrandbits(16) << 16) | addr
        regs = {r: rng.getrandbits(32) for r in REGS}
        regs["d6"] = d6
        regs["a5"] = a5
        ccr = rng.getrandbits(5)

        mem = bytearray(0x10000)
        mem[0xA300:0xA800] = guest
        c.write(GUEST, bytes(mem))
        c.write(VALID, bytes(valid))
        c.write(SHADOW, bytes(shadow))
        c.write(LIST, b"".join(v.to_bytes(2, "big") for v in listmem))
        w16(c, N, len(lst))
        w16(c, ROW, row)
        w32(c, NEXT, nxt)
        w16(c, KLO, klo)
        w16(c, KHI, khi)
        c.write(INVBI, bytes([0xFF if vbi else 0, 0xFF if dli else 0]))
        w32(c, STATS + 8, late)
        c.write(DIRTY, bytes([dirty]))
        pmrows = bytearray(rng.getrandbits(8) for _ in range(PMROW_BYTES))
        pages = rng.getrandbits(8)
        pending = rng.choice((-1, rng.randrange(0x500)))
        c.write(PMROWS, bytes(pmrows))
        c.write(PMPAGES, bytes([pages]))
        w16(c, PMPENDING, pending)
        w32(c, GUESTP, GUEST)
        w16(c, INTENA, 0x1234)
        for r, v in regs.items():
            c.w(r, v)
        calls.clear()
        fault = c.run(lab["start"], 0xFFFFF0, sr=0x2000 | ccr, sp=STACK)

        # the model
        w_valid, w_shadow, w_list, w_n = bytearray(valid), bytearray(shadow), list(listmem), len(lst)
        w_klo, w_khi, w_late, w_calls = klo, khi, late, []
        masked = 0xA300 <= addr < 0xA800
        w_dirty = dirty | (1 << ((addr >> 8) & 7)) if masked else dirty
        if masked:
            pending = addr - 0xA300
            pmrows[pending >> 3] |= 1 << (pending & 7)
            pages |= 1 << ((addr >> 8) & 7)
        if not masked:
            n["outside"] += 1
        elif vbi or dli or a5 >= nxt:
            w_calls = [(a5, addr)]
            n["C calls"] += 1
        elif (addr & 0xFF) > row:
            n["not fetched"] += 1
        elif valid[addr - 0xA300]:
            n["already kept"] += 1
        else:
            i = addr - 0xA300
            w_valid[i] = 0xFF
            w_shadow[i] = guest[i]
            w_list[w_n] = i
            w_n += 1
            r = addr & 0xFF
            if r < klo:
                w_klo = r
            if r + 1 > khi:
                w_khi = r + 1
            w_late = (late + 1) & 0xFFFFFFFF
            n["kept"] += 1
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
        if calls != w_calls:
            got.append(f"rt_collide_store {calls}, want {w_calls}")
        if r16(c, INTENA) != (0xC000 if masked else 0x1234):
            got.append(f"INTENA last ${r16(c, INTENA):04X}")
        if bytes(c.read(VALID, 0x500)) != bytes(w_valid):
            got.append("rt_coll_valid")
        if bytes(c.read(SHADOW, 0x500)) != bytes(w_shadow):
            got.append("rt_coll_shadow")
        if r16(c, N) != w_n:
            got.append(f"rt_coll_n {r16(c, N)}, want {w_n}")
        if [r16(c, LIST + 2 * k) for k in range(w_n)] != w_list[:w_n]:
            got.append("rt_coll_list")
        if (r16(c, KLO, True), r16(c, KHI, True)) != (w_klo, w_khi):
            got.append(f"kept rows [{r16(c, KLO, True)}, {r16(c, KHI, True)}), "
                       f"want [{w_klo}, {w_khi})")
        if r32(c, STATS + 8) != w_late:
            got.append("the count")
        if c.read(DIRTY, 1)[0] != w_dirty:
            got.append(f"rt_coll_dirty ${c.read(DIRTY, 1)[0]:02X}, want ${w_dirty:02X}")
        if c.read(PMROWS, PMROW_BYTES) != bytes(pmrows):
            got.append("rt_pm_rows")
        if c.read(PMPAGES, 1) != bytes([pages]):
            got.append("rt_pm_pages")
        if r16(c, PMPENDING, True) != pending:
            got.append(f"rt_pm_pending {r16(c, PMPENDING, True)}, want {pending}")
        if bytes(c.read(GUEST + 0xA300, 0x500)) != bytes(guest):
            got.append("guest memory changed")
        if got and len(bad) < 8:
            bad.append(f"case {case}: d6 ${d6:08X} a5 ${a5:X} next ${nxt:X} row {row} "
                       f"vbi {vbi} dli {dli}: " + "; ".join(got))
        if got:
            n["bad"] = n.get("bad", 0) + 1
            if a.expect_fail:   # a plant: its first failing case is the finding
                break

    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    for b in bad:
        print(f"pm-store: {b}")
    print(f"pm-store: {summary}")
    nbad = n.get("bad", 0)
    if a.expect_fail:
        print(f"pm-store: {'ok, the plant fails' if nbad else 'FAIL nothing differs'} "
              f"(at case {n['cases']})")
        return 0 if nbad else 1
    short = [k for k in ("kept", "C calls", "already kept", "not fetched", "outside") if n[k] < 20]
    if nbad or short:
        print(f"pm-store: FAIL ({nbad} cases differ{'; too few: ' + ', '.join(short) if short else ''})")
        return 1
    print(f"pm-store: ok ({n['cases']} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
