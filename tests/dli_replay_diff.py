#!/usr/bin/env python3
"""entries.s's rt_dli_replay on the host 68000 core against the cache's contract (make
test-present, docs/translator-design.md T17 point 5, docs/runtime.md "The cache").

rt_dli_replay(e, c) replays a cached DLI, dlieval.cpp's CacheEntry e, into the collecting frame's
PresentInput c. It is cut from entries.s and assembled alone (tests/m68k_core.py's vasm
-m68000), with rt_chip_latch, an entry, a PresentInput and 64 KB of guest memory at fixed
addresses. Each case sets them at random: the entry's reads (their bytes found in memory, or one
not), its stores, steps, the registers its writes leave and its noted steps, near their limits
too; the input's steps and noted steps, near their ends too. The reference is the contract,
modelled here:

- every read finds its byte and the steps fit (the input's steps plus the entry's at most
  1,536): d0 1, the steps appended after the input's, each register and value into the latch
  and the input's registers, each noted step's index (from the first appended) into the noted
  list until it holds 64, then the overflow marked; the input's cycles the entry's; the stores
  made in order;
- else d0 0 and nothing changed;

and every register but d0, d1, a0 and a1 kept, the stack balanced, nothing else written.

--plant NAME: rt_dli_replay with one deliberate error; the run must then fail
(--expect-fail), and stops at the first case that does.

usage: dli_replay_diff.py [--cases N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "dli-replay: ok (...)" or "dli-replay: FAIL ...".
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

LATCH, ENTRY, PI, GUEST = 0x20000, 0x21000, 0x22000, 0x30000
CODE, STACK = 0x1000, 0x1F000
# the cells and tables rt_dli_run reads (tests/dli_run_diff.py): rt_guest and rt_present_cur hold
# GUEST and PI; the counters; dlieval.cpp's rt_dli_state and rt_dli_cache
P_GUEST, P_CUR, C_REPLAYED, C_EVALUATED, STATE, CACHE = 0x24000, 0x24004, 0x24008, 0x2400C, 0x24100, 0x25000
# present.cpp's PresentInput and dlieval.cpp's CacheEntry (their static_asserts hold the offsets)
SIZE = 0x1C6C + 2 * 64
O_REGS, O_STEP, O_NSTEPS, O_AT = 0x50, 0x160, 0x1960, 0x1962
O_NNOTED, O_NOTEDOVER, O_NOTED, NOTED, STEPS = 0x1C6A, 0x1C6B, 0x1C6C, 64, 1536
E_SIZE = 548
E_NREADS, E_NSTORES, E_NSTEPS, E_NWRITES, E_NNOTED, E_AT = 4, 5, 6, 7, 8, 10
E_RP, E_RV, E_SP, E_SV, E_STEP, E_WRITE, E_NOTED = 12, 140, 172, 204, 212, 404, 500
LOG, STORES, CSTEPS = 32, 8, 48

PLANTS = {
    "reads": ("\tdbne\td1,.read\n", "\tdbra\td1,.read\n"),
    "room": ("\tcmp.w\t#PI_STEPS,d0\n", "\tcmp.w\t#PI_STEPS+8,d0\n"),
    "copy": ("\tsubq.w\t#1,d1\n\tbmi.s\t.writes\n", "\tsubq.w\t#2,d1\n\tbmi.s\t.writes\n"),
    "latch": ("\tmove.b\td3,(a4,d0.w)\n", "\tnop\n\tnop\n"),
    "regs": ("\tmove.b\td3,(a2,d0.w)\n", "\tnop\n\tnop\n"),
    "noted-full": ("\tcmp.b\t#PI_NOTEDMAX,d0\n", "\tcmp.b\t#PI_NOTEDMAX+1,d0\n"),
    "noted-base": ("\tadd.w\td2,d3\n", "\tnop\n"),
    "at": ("\tmove.w\tCE_AT(a0),PI_AT(a1)\n", "\tnop\n\tnop\n\tnop\n"),
    "stores": ("\tmove.b\t(a3)+,(a4)\n", "\taddq.l\t#1,a3\n"),
    "keep-d2": ("\tbsr.s\tdli_replay\n\tmovem.l\t(a7)+,d2-d3/a2-a4\n",
                "\tbsr.s\tdli_replay\n\tmovem.l\t(a7)+,a2-a4\n\taddq.l\t#8,a7\n"),
}


def replay_text(plant: str | None) -> str:
    src = ENTRIES.read_text()
    a = src.index("CE_NREADS\tequ")
    b = src.index("; A DLI's indexed chip store (STA abs,X", a)
    text = src[a:b]
    if plant:
        old, new = PLANTS[plant]
        if text.count(old) != 1:
            raise SystemExit(f"dli-replay: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    return text


def program(plant: str | None, tmp: Path) -> tuple[bytes, int]:
    src = ENTRIES.read_text()
    pi = "".join(ln + "\n" for ln in src.splitlines()
                 if ln.startswith("PI_") and "\tequ\t" in ln)
    head = (f"rt_chip_latch\tequ\t${LATCH:x}\nrt_guest\tequ\t${P_GUEST:x}\n"
            f"rt_present_cur\tequ\t${P_CUR:x}\ng_dliReplayed\tequ\t${C_REPLAYED:x}\n"
            f"g_dliEvaluated\tequ\t${C_EVALUATED:x}\nrt_dli_state\tequ\t${STATE:x}\n"
            f"rt_dli_cache\tequ\t${CACHE:x}\n{pi}")
    text = (f"{head}\torg\t${CODE:x}\nstart:\tpea\t${PI:x}\n\tpea\t${ENTRY:x}\n"
            f"\tjsr\trt_dli_replay\n\taddq.l\t#8,a7\ndone:\tnop\n\tnop\n{replay_text(plant)}")
    code = M.assemble(text, tmp / "dli_replay.bin")
    return code, code.index(b"\x4e\x71\x4e\x71")


REGS = ("d1", "d2", "d3", "d4", "d5", "d6", "d7", "a0", "a1", "a2", "a3", "a4", "a5", "a6")
KEPT = ("d2", "d3", "d4", "d5", "d6", "d7", "a2", "a3", "a4", "a5", "a6")


def w16(b: bytearray, o: int, v: int) -> None:
    b[o:o + 2] = v.to_bytes(2, "big")


def r16(b, o: int) -> int:
    return int.from_bytes(b[o:o + 2], "big")


def make_entry(rng: random.Random, mem: bytearray, empty: bool, differ_p: float = 0.3) -> tuple:
    """A random CacheEntry over guest memory mem: its bytes, and whether one read differs."""
    e = bytearray(rng.getrandbits(8) for _ in range(E_SIZE))
    nr = 0 if empty else rng.choice((1, rng.randrange(LOG + 1), LOG))
    nst = 0 if empty else rng.choice((0, 0, 1, rng.randrange(STORES + 1)))
    ns = 0 if empty else rng.choice((1, rng.randrange(CSTEPS + 1), CSTEPS))
    nw = 0 if empty else rng.randrange(min(ns, 0x20) + 1)
    nn = 0 if empty else rng.randrange(ns + 1)
    e[E_NREADS], e[E_NSTORES], e[E_NSTEPS], e[E_NWRITES], e[E_NNOTED] = nr, nst, ns, nw, nn
    w16(e, E_AT, rng.getrandbits(16))
    reads = [rng.randrange(0x10000) for _ in range(nr)]
    differ = nr and rng.random() < differ_p
    bad_k = rng.randrange(nr) if differ else -1
    for k, g in enumerate(reads):
        e[E_RP + 4 * k:E_RP + 4 * k + 4] = (GUEST + g).to_bytes(4, "big")
        e[E_RV + k] = mem[g] if k != bad_k else mem[g] ^ (1 << rng.randrange(8))
    # a later read of a byte an earlier one compared: its byte, so only bad_k differs
    for k, g in enumerate(reads):
        if k != bad_k and reads.index(g) == bad_k:
            e[E_RV + k] = e[E_RV + bad_k]
    stores = [(rng.randrange(0x10000), rng.getrandbits(8)) for _ in range(nst)]
    for k, (g, v) in enumerate(stores):
        e[E_SP + 4 * k:E_SP + 4 * k + 4] = (GUEST + g).to_bytes(4, "big")
        e[E_SV + k] = v
    regs_w = rng.sample(range(0x50), nw)
    for k, r in enumerate(regs_w):
        e[E_WRITE + 2 * k], e[E_WRITE + 2 * k + 1] = r, rng.getrandbits(8)
    rel = sorted(rng.sample(range(ns), nn)) if nn else []
    for k, r in enumerate(rel):
        e[E_NOTED + k] = r
    return e, bool(differ)


def model(mem: bytearray, latch: bytearray, inp: bytearray, e: bytes) -> int:
    """The contract: entry e replayed into mem, latch and inp in place when every read finds its
    byte and the steps fit; d0."""
    nr, nst, ns, nw, nn = e[E_NREADS], e[E_NSTORES], e[E_NSTEPS], e[E_NWRITES], e[E_NNOTED]
    hit = all(mem[int.from_bytes(e[E_RP + 4 * k:E_RP + 4 * k + 4], "big") - GUEST] == e[E_RV + k]
              for k in range(nr))
    nsteps = r16(inp, O_NSTEPS)
    if not (hit and nsteps + ns <= STEPS):
        return 0
    inp[O_STEP + 4 * nsteps:O_STEP + 4 * (nsteps + ns)] = e[E_STEP:E_STEP + 4 * ns]
    w16(inp, O_NSTEPS, nsteps + ns)
    for k in range(nw):
        r, v = e[E_WRITE + 2 * k], e[E_WRITE + 2 * k + 1]
        latch[r] = v
        inp[O_REGS + r] = v
    nno = inp[O_NNOTED]
    for k in range(nn):
        if nno == NOTED:
            inp[O_NOTEDOVER] = 1
            break
        w16(inp, O_NOTED + 2 * nno, nsteps + e[E_NOTED + k])
        nno += 1
    inp[O_NNOTED] = nno
    inp[O_AT:O_AT + 2] = e[E_AT:E_AT + 2]
    for k in range(nst):
        mem[int.from_bytes(e[E_SP + 4 * k:E_SP + 4 * k + 4], "big") - GUEST] = e[E_SV + k]
    return 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=4000)
    ap.add_argument("--seed", type=int, default=29)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"dli-replay: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        code, done = program(a.plant, Path(td))
    c = M.Core()
    c.map(0, 0x40000)
    c.write(CODE, code)
    c.stubs[CODE + done] = lambda core: True

    bad: list[str] = []
    n = {"cases": 0, "replayed": 0, "a read differs": 0, "no room": 0, "noted full": 0,
         "stores": 0, "empty": 0}
    for case in range(a.cases):
        mem = bytearray(rng.getrandbits(8) for _ in range(0x10000))
        latch = bytearray(rng.getrandbits(8) for _ in range(0x50))
        inp = bytearray(rng.getrandbits(8) for _ in range(SIZE))
        nsteps = rng.choice((0, rng.randrange(STEPS), rng.randrange(STEPS - 60, STEPS + 1)))
        w16(inp, O_NSTEPS, nsteps)
        nnoted = rng.choice((0, rng.randrange(NOTED), rng.randrange(NOTED - 8, NOTED + 1)))
        inp[O_NNOTED] = nnoted
        inp[O_NOTEDOVER] = 0
        # the entry
        empty = rng.random() < 0.05
        e, differ = make_entry(rng, mem, empty)
        nr, nst, ns = e[E_NREADS], e[E_NSTORES], e[E_NSTEPS]
        nw, nn = e[E_NWRITES], e[E_NNOTED]

        # the contract
        w_mem, w_latch, w_inp = bytearray(mem), bytearray(latch), bytearray(inp)
        want_d0 = model(w_mem, w_latch, w_inp, e)
        hit = not differ
        fits = nsteps + ns <= STEPS

        # the core
        c.write(GUEST, bytes(mem))
        c.write(LATCH, bytes(latch))
        c.write(PI, bytes(inp))
        c.write(ENTRY, bytes(e))
        regs = {r: rng.getrandbits(32) for r in REGS}
        for r, v in regs.items():
            c.w(r, v)
        c.w("d0", rng.getrandbits(32))
        fault = c.run(CODE, 0xFFFFF0, sr=0x2000, sp=STACK)
        got = []
        if fault:
            got.append(f"fault {fault}")
        if c.r("d0") != want_d0:
            got.append(f"d0 {c.r('d0')}, want {want_d0}")
        for r in KEPT:
            if c.r(r) != regs[r]:
                got.append(f"{r} ${c.r(r):08X}, was ${regs[r]:08X}")
        if c.r("a7") != STACK:
            got.append(f"a7 ${c.r('a7'):X}")
        for name, at_, want in (("the input", PI, w_inp), ("the latch", LATCH, w_latch),
                                ("guest memory", GUEST, w_mem), ("the entry", ENTRY, e)):
            g = c.read(at_, len(want))
            if bytes(g) != bytes(want):
                diff = [o for o in range(len(want)) if g[o] != want[o]]
                got.append(f"{name} differs at {len(diff)} bytes, first ${diff[0]:X}")
        if got:
            n["bad"] = n.get("bad", 0) + 1
            if len(bad) < 8:
                bad.append(f"case {case}: reads {nr} stores {nst} steps {ns} writes {nw} noted "
                           f"{nn}, input steps {nsteps} noted {nnoted}: " + "; ".join(got))
            if a.expect_fail:   # a plant: its first failing case is the finding
                break
        n["cases"] += 1
        n["replayed"] += want_d0
        n["a read differs"] += int(not hit)
        n["no room"] += int(hit and not fits)
        n["noted full"] += int(want_d0 and w_inp[O_NOTEDOVER] == 1)
        n["stores"] += int(want_d0 and nst > 0)
        n["empty"] += int(empty)

    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    for b in bad:
        print(f"dli-replay: {b}")
    print(f"dli-replay: {summary}")
    nbad = n.get("bad", 0)
    if a.expect_fail:
        print(f"dli-replay: {'ok, the plant fails' if nbad else 'FAIL nothing differs'} "
              f"(at case {n['cases']})")
        return 0 if nbad else 1
    short = [k for k in ("replayed", "a read differs", "no room", "noted full", "stores", "empty")
             if n[k] < 20]
    if nbad or short:
        print(f"dli-replay: FAIL ({nbad} cases differ"
              f"{'; too few: ' + ', '.join(short) if short else ''})")
        return 1
    print(f"dli-replay: ok ({n['cases']} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
