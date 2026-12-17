#!/usr/bin/env python3
"""entries.s's rt_dli_run on the host 68000 core against dlieval.cpp's dliEvalTo (make
test-present, docs/runtime.md "The cache").

rt_dli_run(line, cycle) runs the frame's next DLIs that replay from the cache, as dliEvalTo's loop
would, and returns at the first it must leave to dliEvalTo. It is cut from entries.s with
rt_dli_replay's body (tests/dli_replay_diff.py, whose entries and replay model it uses) and
assembled alone, with dlieval.cpp's rt_dli_state, its 32 cache entries (their code written by
dlicode.cpp, now or later, as there), a PresentInput, the latch and 64 KB of guest memory at fixed
addresses. Each case draws the frame's DLIs (their lines in
order, near the access's line and cycle too), NMIEN, VDSLST and the handler the frame found, its
label and log bound, the top taken or not, the input's DLIs (near their limit too), the jump
registers equal or one differing, and each entry: its handler, its reads found or one not, its
steps fitting or not. The reference is dliEvalTo's path, modelled here: from rt_dli_state.next,
while the next DLI is due (its line before the access's, or the access's at or after cycle 32):

- NMIEN's DLIs off: passed;
- else it replays when VDSLST is the frame's handler with a label, the top is taken, the handler
  is cacheable (a bound), the input holds fewer than 32 DLIs, the entry is the handler's, the jump
  registers (present.cpp's kJumpRegs) are the input's, and the entry's reads find their bytes and
  its steps fit (the replay model): presentDliBegin's entry (the display shown, the DLI's first
  step, its x0 32, the input's cycles 0), the replay, the DLI's step count and the input's DLIs
  one more, g_dliReplayed and g_dliEvaluated counted;
- else it stops there, with presentDliBegin's entry made when only the replay missed;

then rt_dli_state.next at the DLI it stopped at, every register kept, nothing else written.

--plant NAME: rt_dli_run with one deliberate error; the run must then fail
(--expect-fail), and stops at the first case that does.

usage: dli_run_diff.py [--cases N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "dli-run: ok (...)" or "dli-run: FAIL ...".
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
import dli_replay_diff as R  # noqa: E402

N_DLI, X0, JUMP = 32, 32, (list(range(0x12, 0x1E)) + [0x40, 0x41, 0x44, 0x45, 0x47, 0x49])
O_DLI, O_TOPTAKEN, O_SHOWN, O_DLIS = 0xA0, 0x1965, 0x1969, 0x1964
O_IDENTITY, O_KEPTDLIS, INPUT_SIZE = 0x2480, 0x2580, 0x2582
LABEL = 0x00FC0000          # the frame's handler label (never run: only compared)

PLANTS = {
    "due": ("\tmoveq\t#PI_X0,d0\n\tcmp.l\td0,d7\n", "\tmoveq\t#PI_X0+1,d0\n\tcmp.l\td0,d7\n"),
    "nmien": ("\tbpl.w\t.next\t\t\t; NMIEN: no DLI\n", "\tbmi.w\t.next\t\t\t; NMIEN: no DLI\n"),
    "handler": ("\tcmp.w\td7,d0\n\tbne.w\t.out\n", "\tcmp.w\td7,d0\n\tnop\n\tnop\n"),
    "handler-order": ("\trol.w\t#8,d7\t", "\tnop\t"),
    "line-clamp": ("\tst\td6\n", "\tnop\n"),
    "shown": ("\tmove.b\td3,PI_DLIS(a1)\n\tmove.b\t#1,PI_SHOWN(a1)\n", "\tmove.b\td3,PI_DLIS(a1)\n"),
    "top": ("\ttst.b\tPI_TOPTAKEN(a1)\n\tbeq.w\t.out\n", "\ttst.b\tPI_TOPTAKEN(a1)\n\tnop\n\tnop\n"),
    "bound": ("\ttst.w\tDR_BOUND(a5)\n\tbeq.w\t.out\n", "\ttst.w\tDR_BOUND(a5)\n\tnop\n\tnop\n"),
    "full": ("\tcmp.b\t#PI_MAXDLI,d3\n", "\tcmp.b\t#PI_MAXDLI+1,d3\n"),
    "stale-dli": ("\taddq.l\t#6,a4\n", "\tnop\n"),
    "jump": ("\tmove.b\t$49(a0),d0\n\tcmp.b\tPI_REGS+$49(a1),d0\n",
             "\tmove.b\t$48(a0),d0\n\tcmp.b\tPI_REGS+$48(a1),d0\n"),
    "timing": ("\tmove.l\tCE_TIMING(a6),(a3)\n", "\tclr.l\t(a3)\n"),
    "record": ("\tmove.l\tCE_RECORD(a6),4(a3)\n", "\tclr.l\t4(a3)\n"),
    "first": ("\tmove.w\td2,(a4)\n", "\tmove.w\tPI_AT(a1),(a4)\n"),
    "count": ("\tmove.w\td0,2(a4)\n", "\taddq.w\t#1,d0\n\tmove.w\td0,2(a4)\n"),
    "entry": ("\tlea\tCE_SIZE(a6),a6\n", "\tlea\tCE_SIZE+4(a6),a6\n"),
    "dlis": ("\tmove.b\td3,PI_DLIS(a1)\n", "\tnop\n"),
    "counted": ("\tadd.l\td0,g_dliReplayed\n", "\tnop\n"),
    "retain-count": ("\tbhs.w\t.record\n", "\tnop\n\tnop\n"),
    "retain-first": ("\tcmp.w\t(a4),d2\t", "\tcmp.w\td2,d2\t"),
    "retain-noted": ("\tcmp.b\t5(a4),d0\n", "\tcmp.b\td0,d0\n"),
    "retain-record": ("\tcmp.l\t4(a3),d0\n", "\tcmp.l\td0,d0\n"),
    "retain-copy": ("\tst\td1\t\t\t; the same record", "\tbra.w\t.record\t\t; the same record"),
}


def run_text(plant: str | None) -> str:
    text = R.replay_text(None)
    if plant:
        old, new = PLANTS[plant]
        if text.count(old) != 1:
            raise SystemExit(f"dli-run: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    return text


def program(plant: str | None, tmp: Path) -> tuple[bytes, int]:
    src = R.ENTRIES.read_text()
    pi = "".join(ln + "\n" for ln in src.splitlines()
                 if ln.startswith("PI_") and "\tequ\t" in ln)
    head = (f"rt_chip_latch\tequ\t${R.LATCH:x}\nrt_guest\tequ\t${R.P_GUEST:x}\n"
            f"rt_present_cur\tequ\t${R.P_CUR:x}\ng_dliReplayed\tequ\t${R.C_REPLAYED:x}\n"
            f"g_dliEvaluated\tequ\t${R.C_EVALUATED:x}\nrt_dli_state\tequ\t${R.STATE:x}\n"
            f"rt_dli_cache\tequ\t${R.CACHE:x}\nrt_dli_encode\tequ\t${R.ENCODE:x}\n{pi}")
    text = (f"{head}\torg\t${R.CODE:x}\nstart:\tmove.l\td6,-(a7)\n\tmove.l\td5,-(a7)\n"
            f"\tjsr\trt_dli_run\n\taddq.l\t#8,a7\ndone:\tnop\n\tnop\n{R.LATER}{run_text(plant)}")
    code = M.assemble(text, tmp / "dli_run.bin")
    return code, code.index(b"\x4e\x71\x4e\x71")


def model(st: bytearray, cache: list, inp: bytearray, latch: bytearray, mem: bytearray,
          line: int, cycle: int, randoms: list) -> tuple[list, str]:
    """dliEvalTo's replay path, in place, RANDOM's bytes from `randoms` in order; (DLIs
    replayed as (cache index, descriptor index), the reason it stopped)."""
    k, n, replayed = st[0], st[1], []
    handler, label, bound = R.r16(st, 2), int.from_bytes(st[4:8], "big"), R.r16(st, 8)
    why = "end"
    while k < n:
        L = st[10 + k]
        if L > line or (L == line and cycle < X0):
            why = "not due"
            break
        if not latch[0x4E] & 0x80:
            k += 1
            continue
        if mem[0x200] | mem[0x201] << 8 != handler or not label:
            why = "handler"
            break
        dlis = inp[O_DLIS]
        if not inp[O_TOPTAKEN] or not bound or dlis >= N_DLI:
            why = "top, bound or full"
            break
        e, rec = cache[k]
        if int.from_bytes(e[0:4], "big") != label:
            why = "entry"
            break
        if any(latch[r] != inp[R.O_REGS + r] for r in JUMP):
            why = "jump"
            break
        inp[O_SHOWN] = 1
        d = O_DLI + 6 * dlis
        first = R.r16(inp, R.O_NSTEPS)
        R.w16(inp, d, first)
        R.w16(inp, d + 2, 0)
        inp[d + 4] = X0
        inp[d + 5] = inp[R.O_NNOTED]
        R.w16(inp, R.O_AT, 0)
        if not R.model(mem, latch, inp, rec, e, randoms):
            why = "miss"
            break
        R.w16(inp, d + 2, R.r16(inp, R.O_NSTEPS) - first)
        identity = O_IDENTITY + 8 * dlis
        inp[identity:identity + 8] = e[R.E_TIMING:R.E_TIMING + 8]
        inp[O_DLIS] = dlis + 1
        replayed.append((k, dlis))
        k += 1
    st[0] = k
    return replayed, why


def keep_previous(inp, expected, cache, replayed, miss, case):
    """Seed prior-buffer bytes. A shifted offset or a stale identity must force a copy."""
    retained = set()
    for k, slot in replayed:
        d = O_DLI + 6 * slot
        first, count = R.r16(expected, d), R.r16(expected, d + 2)
        noted = expected[d + 5]
        kind = (case + k) % 4
        inp[d:d + 6] = expected[d:d + 6]
        R.w16(inp, d, first + (kind == 1))
        inp[d + 5] = (noted + (kind == 2)) & 0xFF
        identity = O_IDENTITY + 8 * slot
        inp[identity:identity + 8] = expected[identity:identity + 8]
        if kind == 3:
            inp[identity + 7] ^= 1
        if kind or slot >= inp[O_KEPTDLIS]:
            continue
        span = [(R.O_STEP + 4 * first, 4 * count)]
        notes = len(cache[k][1]["noted"])
        if noted + notes <= R.NOTED:
            span.append((R.O_NOTED + 2 * noted, 2 * notes))
        for at, size in span:
            inp[at:at + size] = expected[at:at + size]
            retained.update(range(R.PI + at, R.PI + at + size))
    # A read can miss even with the old record in place. It must preserve both arrays.
    slot = expected[O_DLIS]
    if miss is None or slot >= inp[O_KEPTDLIS]:
        return retained, False
    entry, rec = cache[miss]
    d = O_DLI + 6 * slot
    first, noted = R.r16(expected, d), expected[d + 5]
    if first + len(rec["steps"]) > R.STEPS:
        return retained, False
    inp[d:d + 6] = expected[d:d + 6]
    R.w16(inp, d + 2, len(rec["steps"]))
    identity = O_IDENTITY + 8 * slot
    for at, data in (
        (identity, entry[R.E_TIMING:R.E_TIMING + 8]),
        (R.O_STEP + 4 * first, b"".join(v.to_bytes(4, "big") for v in rec["steps"])),
        (R.O_NOTED + 2 * noted,
         b"".join((first + v).to_bytes(2, "big") for v in rec["noted"][:R.NOTED - noted])),
    ):
        inp[at:at + len(data)] = expected[at:at + len(data)] = data
        retained.update(range(R.PI + at, R.PI + at + len(data)))
    return retained, True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=31)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"dli-run: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        code, done = program(a.plant, Path(td))
        enc = R.Encoder(None, Path(td))
    enc.target = R.CODE + done + 4
    c = M.Core()
    c.map(0, R.MAP)
    c.write(R.CODE, code)
    c.stubs[R.CODE + done] = lambda core: True
    enc.install(c)
    randoms: list = []
    enc.install_random(c, randoms)
    c.write(R.P_GUEST, R.GUEST.to_bytes(4, "big"))
    c.write(R.P_CUR, R.PI.to_bytes(4, "big"))
    c.watch = (R.PI + R.O_STEP, R.PI + R.SIZE)

    bad: list[str] = []
    n = {"cases": 0, "DLIs replayed": 0, "runs of 3 or more": 0, "not due": 0, "end": 0,
         "handler": 0, "top, bound or full": 0, "entry": 0, "jump": 0, "miss": 0, "NMIEN off": 0,
         "cases retaining bytes": 0, "misses with the record retained": 0}
    for case in range(a.cases):
        mem = bytearray(rng.getrandbits(8) for _ in range(0x10000))
        latch = bytearray(rng.getrandbits(8) for _ in range(0x50))
        inp = bytearray(rng.getrandbits(8) for _ in range(R.SIZE))
        inp.extend(b"\xA5" * (INPUT_SIZE - len(inp)))
        inp[O_KEPTDLIS] = N_DLI if case % 5 else 0
        R.w16(inp, R.O_NSTEPS, rng.choice((0, rng.randrange(R.STEPS // 2), rng.randrange(R.STEPS))))
        inp[R.O_NNOTED] = rng.choice((0, rng.randrange(R.NOTED)))
        inp[R.O_NOTEDOVER] = 0
        inp[O_TOPTAKEN] = int(rng.random() < 0.95)
        inp[O_DLIS] = rng.choice((0, 0, rng.randrange(N_DLI), rng.randrange(N_DLI - 4, N_DLI + 1)))
        nmien = rng.random() < 0.9
        latch[0x4E] = (latch[0x4E] | 0x80) if nmien else (latch[0x4E] & 0x7F)
        for r in JUMP:
            inp[R.O_REGS + r] = latch[r]
        if rng.random() < 0.1:
            r = rng.choice(JUMP)
            inp[R.O_REGS + r] ^= 1 << rng.randrange(8)
        # the frame's DLIs and the access
        nd = rng.choice((0, rng.randrange(1, N_DLI + 1), 25))
        lines = sorted(rng.randrange(8, 248) for _ in range(nd))
        st = bytearray(10 + N_DLI)
        st[1] = nd
        st[0] = rng.choice((0, 0, rng.randrange(nd + 1)))
        st[10:10 + nd] = bytes(lines)
        handler = rng.getrandbits(16)
        R.w16(st, 2, handler)
        label = LABEL if rng.random() < 0.95 else 0
        st[4:8] = label.to_bytes(4, "big")
        R.w16(st, 8, rng.choice((14, 9, 0)) if rng.random() < 0.1 else 14)
        v = handler if rng.random() < 0.95 else handler ^ 0x100
        mem[0x200], mem[0x201] = v & 0xFF, v >> 8
        if nd and rng.random() < 0.7:
            pick = lines[rng.randrange(nd)]
            line = pick + rng.choice((-1, 0, 0, 1))
        else:
            line = rng.randrange(0, 262)
        if case % 19 == 0:        # late PAL access still admits every DLI, even past line 255
            line = 256 + case % 6
        cycle = rng.choice((X0 - 1, X0, rng.randrange(114)))
        cache = []
        for k in range(N_DLI):
            # fewer steps, so that runs of DLIs fit
            e, rec, _ = R.make_entry(rng, mem, rng.random() < 0.05, enc,
                                     differ_p=0.03 if rng.random() < 0.8 else 0.3,
                                     max_steps=rng.choice((4, 8, 16)))
            lab = label if rng.random() < 0.97 else LABEL ^ 4
            e[0:4] = lab.to_bytes(4, "big")
            cache.append((e, rec))
        counters = [rng.getrandbits(31), rng.getrandbits(31)]

        w_st, w_inp, w_latch, w_mem = bytearray(st), bytearray(inp), bytearray(latch), bytearray(mem)
        w_cache = [(bytearray(e), rec) for e, rec in cache]
        values = [rng.getrandbits(8) for _ in range(R.STORES * N_DLI)]
        replayed, why = model(w_st, w_cache, w_inp, w_latch, w_mem, line, cycle, list(values))
        got_n = len(replayed)
        retained, kept_miss = keep_previous(inp, w_inp, cache, replayed,
                                            w_st[0] if why == "miss" else None, case)
        randoms[:] = values

        c.write(R.GUEST, bytes(mem))
        c.write(R.LATCH, bytes(latch))
        c.write(R.PI, bytes(inp))
        c.write(R.STATE, bytes(st))
        c.write(R.CACHE, b"".join(bytes(e) for e, _ in cache))
        c.write(R.C_REPLAYED, counters[0].to_bytes(4, "big") + counters[1].to_bytes(4, "big"))
        regs = {r: rng.getrandbits(32) for r in R.REGS}
        for r, v in regs.items():
            c.w(r, v)
        c.w("d5", line)
        c.w("d6", cycle)
        regs["d5"], regs["d6"] = line, cycle
        fault = c.run(R.CODE, 0xFFFFF0, sr=0x2000, sp=R.STACK)
        got = []
        if fault:
            got.append(f"fault {fault}")
        if c.written & retained:
            got.append("wrote steps or indexes already in place")
        for r in ("d2", "d3", "d4", "d5", "d6", "d7", "a2", "a3", "a4", "a5", "a6"):
            if c.r(r) != regs[r]:
                got.append(f"{r} ${c.r(r):08X}, was ${regs[r]:08X}")
        if c.r("a7") != R.STACK:
            got.append(f"a7 ${c.r('a7'):X}")
        want_counters = ((counters[0] + got_n).to_bytes(4, "big") +
                         (counters[1] + got_n).to_bytes(4, "big"))
        for name, at_, want in (("the state", R.STATE, w_st), ("the input", R.PI, w_inp),
                                ("the latch", R.LATCH, w_latch), ("guest memory", R.GUEST, w_mem),
                                ("the cache", R.CACHE, b"".join(e for e, _ in w_cache)),
                                ("the counters", R.C_REPLAYED, want_counters)):
            g = c.read(at_, len(want))
            if bytes(g) != bytes(want):
                diff = [o for o in range(len(want)) if g[o] != want[o]]
                got.append(f"{name} differs at {len(diff)} bytes, first ${diff[0]:X}")
        if got:
            n["bad"] = n.get("bad", 0) + 1
            if len(bad) < 8:
                bad.append(f"case {case}: {nd} DLIs from {st[0]}, line {line} cycle {cycle}, "
                           f"{got_n} replayed, stopped: {why}: " + "; ".join(got))
            if a.expect_fail:   # a plant: its first failing case is the finding
                break
        n["cases"] += 1
        n["DLIs replayed"] += got_n
        n["runs of 3 or more"] += int(got_n >= 3)
        n["cases retaining bytes"] += bool(retained)
        n["misses with the record retained"] += kept_miss
        n[why] += 1
        n["NMIEN off"] += int(not nmien and nd > 0)

    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    for b in bad:
        print(f"dli-run: {b}")
    print(f"dli-run: {summary}")
    nbad = n.get("bad", 0)
    if a.expect_fail:
        print(f"dli-run: {'ok, the plant fails' if nbad else 'FAIL nothing differs'} (at case {n['cases']})")
        return 0 if nbad else 1
    short = [k for k, v in n.items() if k != "bad" and v < 20]
    if nbad or short:
        print(f"dli-run: FAIL ({nbad} cases differ{'; too few: ' + ', '.join(short) if short else ''})")
        return 1
    print(f"dli-run: ok ({n['cases']} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
