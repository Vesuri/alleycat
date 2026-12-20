#!/usr/bin/env python3
"""entries.s's rt_dli_table on the host 68000 core against T17 point 1's table DLIs (make
test-present, docs/runtime.md "The tables").

rt_dli_table(line, cycle, max) appends the frame's next table DLIs from their counter values'
records, as dlieval.cpp's tableBatch calls it. It is cut from entries.s and assembled alone, with
dlieval.cpp's rt_dli_state, its records (rt_dli_rec), their cover (rt_dli_cover), the marks
(rt_dli_dirty), a PresentInput, the latch, rt_dirty and 64 KB of guest memory at fixed addresses,
and every register drawn. Each case draws the frame's DLIs (their lines in order, near the
access's line and cycle too), NMIEN, VDSLST and the handler the frame found with its label, the
top taken or not, the registers presentDliBegin compares equal or one differing, the input's
DLIs (near their limit too), its steps and collision indexes (near their room too), its
descriptors left from a last use (the same record at the same offsets, or one offset or the
identity shifted), `max`, the counter's address and value (past the rows too), the marks, and
each record: its steps, collision indexes, cycles and identities. The cover is built here from
the records' registers, as tableOf builds it from the table's. The reference is the contract,
modelled here: from rt_dli_state.next, while the next DLI is due (its line before the access's,
or the access's at or after cycle 32):

- with NMIEN's DLIs off, every due DLI passed;
- else nothing, unless the frame's handler has a label, the top is taken, VDSLST is the
  handler and the registers compared are the input's;
- then for each due DLI, counter value v from the counter's: it stops at the input's DLIs
  full or `max` appended (returning 0), at v marked or 32 or more (returning v + 1), at steps
  or collision indexes past their room with 18 jumps (0); else the DLI appended: its descriptor
  (first, n, x0 32, first index) and identities, its steps and collision indexes (each its
  index from the DLI's first step), unless its descriptor is left from a last use (below the
  kept DLIs) with the same first step, first index and record identity, where nothing of it is
  written;
- at its return, for the DLIs appended: the input's steps, indexes, DLIs, cycles (the last
  record's), the display shown, each step's write in order but WSYNC's into the latch and the
  input's registers, the counter v with its rt_dirty mark, g_dliTabled and g_dliEvaluated;

rt_dli_state.next past the DLIs passed or appended, every register but d0 and d1 kept,
nothing else written.

--plant NAME: rt_dli_table with one deliberate error; the run must then fail (--expect-fail),
and stops at the first case that does.

usage: dli_table_run_diff.py [--cases N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "dli-table-run: ok (...)" or "dli-table-run: FAIL ...".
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
CODE, STACK = 0x1000, 0x1F000
LATCH, PI = 0x20000, 0x22000
P_GUEST, P_CUR, C_TABLED, C_EVALUATED, DIRTY = 0x25000, 0x25004, 0x25008, 0x2500C, 0x25010
STATE, TABLE, REC, COVER, RTDIRTY, GUEST, MAP = (0x25100, 0x25200, 0x26000, 0x27000, 0x28000,
                                                 0x30000, 0x40000)
LABEL = 0x00FC0000          # the frame's handler label (never run: only tested for 0)

N_DLI, X0, ROWS, JUMPS = 32, 32, 32, 18
JUMP = list(range(0x12, 0x1E)) + [0x40, 0x41, 0x44, 0x45, 0x47, 0x49]
O_REGS, O_DLI, O_STEP, O_NSTEPS, O_AT, O_DLIS, O_TOPTAKEN, O_SHOWN = (
    0x50, 0xA0, 0x160, 0x1960, 0x1962, 0x1964, 0x1965, 0x1969)
O_NNOTED, O_NOTED, O_IDENTITY, O_KEPTDLIS = 0x1C6A, 0x1C6C, 0x2480, 0x2580
STEPS, NOTED, INPUT_SIZE, GUARD = 1536, 255, 0x2582, 64
R_SIZE, R_AT, R_ID, R_STEP, R_NOTED, WRITES = 96, 4, 8, 16, 80, 16
C_SIZE, C_MAX, WSYNC, NMIEN = 64, 15, 0x4A, 0x4E
KEPT = ("d2", "d3", "d4", "d5", "d6", "d7", "a2", "a3", "a4", "a5", "a6")

PLANTS = {
    "due": ("\tbcs.w\t.end\t\t\t; its line after the last due\n", "\tnop\n\tnop\n"),
    "nmien": ("\tbpl.w\t.pass\t\t\t; NMIEN: no DLI\n", "\tbmi.w\t.pass\t\t\t; NMIEN: no DLI\n"),
    "jump": ("\tmove.b\t$49(a0),d0\n\tcmp.b\tPI_REGS+$49(a1),d0\n",
             "\tmove.b\t$48(a0),d0\n\tcmp.b\tPI_REGS+$48(a1),d0\n"),
    "max": ("\tmove.l\tDT_ARGS+8(a7),d0\t; max\n", "\tmoveq\t#32,d0\t; max\n"),
    "window": ("\tmoveq\t#PI_MAXDLI,d5\n", "\tmove.b\t#PI_MAXDLI,d5\n"),
    "past-rows": ("\tbhs.s\t.fill1\t\t\t; past the rows: v itself\n", "\tnop\n"),
    "fill-bit": ("\tbtst\t#0,d2\n", "\tbtst\t#1,d2\n"),
    "fill-none": ("\tmoveq\t#32,d0\t\t\t; none marked: the first past the rows\n",
                  "\tmoveq\t#33,d0\n"),
    "window-first": ("\tbhs.s\t.ended\t\t\t; the window's end first: the input full or past `max`\n",
                     "\tnop\n"),
    "room-steps": ("\tcmp.w\t#PI_STEPS-TR_JUMPS,d0\n", "\tcmp.w\t#PI_STEPS,d0\n"),
    "room-noted": ("\tcmp.w\t#PI_NOTEDMAX-TR_JUMPS,d1\n", "\tcmp.w\t#PI_NOTEDMAX,d1\n"),
    "kept": ("\tmoveq\t#0,d0\t\t\t; none kept past the input's DLIs\n", "\tnop\n"),
    "retain-first": ("\tcmp.w\t(a4),d2\t\t\t; earlier appends end here\n", "\tcmp.w\td2,d2\n"),
    "retain-noted": ("\tcmp.b\t5(a4),d3\n", "\tcmp.b\td3,d3\n"),
    "retain-record": ("\tcmpa.l\t4(a3),a2\n", "\tcmpa.l\ta2,a2\n"),
    "x0": ("\tmove.b\t#PI_X0,4(a4)\n", "\tmove.b\t#PI_X0+1,4(a4)\n"),
    "identity": ("\tmove.l\tTR_ID(a6),(a3)\t\t; the timing's", "\tclr.l\t(a3)\t\t; the timing's"),
    "noted-base": ("\tadd.w\td2,d1\n\tmove.w\td1,(a0)+\n", "\tmove.w\td1,(a0)+\n"),
    "at": ("\tmove.w\tTR_AT-TR_SIZE(a6),PI_AT(a1)", "\tmove.w\tTR_AT(a6),PI_AT(a1)"),
    "counter": ("\tmove.b\td7,0(a2,d0.l)\n", "\tmove.b\td4,0(a2,d0.l)\n"),
    "dirty-mark": ("\tst\t0(a2,d0.w)\n", "\tsf\t0(a2,d0.w)\n"),
    "latch-row": ("\tbhi.s\t.done\t\t\t; before v0: not the batch's\n", "\tnop\n"),
    "shown": ("\tmove.b\t#1,PI_SHOWN(a1)\n", "\tnop\n"),
    "counted": ("\tadd.l\td0,g_dliTabled\n", "\tnop\n"),
}


def r16(b, o):
    return b[o] << 8 | b[o + 1]


def w16(b, o, v):
    b[o], b[o + 1] = (v >> 8) & 0xFF, v & 0xFF


def r32(b, o):
    return int.from_bytes(b[o:o + 4], "big")


def table_text(plant: str | None) -> str:
    src = ENTRIES.read_text()
    a = src.index(";; rt_dli_table(line, cycle, max)")
    b = src.index("; NMIEN: the VBI's and the DLIs' gates", a)
    text = src[a:b]
    if plant:
        old, new = PLANTS[plant]
        if text.count(old) != 1:
            raise SystemExit(f"dli-table-run: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    return text


def program(plant: str | None, tmp: Path) -> tuple[bytes, int]:
    src = ENTRIES.read_text()
    equ = "".join(ln + "\n" for ln in src.splitlines()
                  if (ln.startswith("PI_") or ln.startswith("DR_")) and "\tequ\t" in ln
                  and not ln.startswith("DR_TABLE"))
    head = (f"rt_chip_latch\tequ\t${LATCH:x}\nrt_guest\tequ\t${P_GUEST:x}\n"
            f"rt_present_cur\tequ\t${P_CUR:x}\ng_dliTabled\tequ\t${C_TABLED:x}\n"
            f"g_dliEvaluated\tequ\t${C_EVALUATED:x}\nrt_dli_dirty\tequ\t${DIRTY:x}\n"
            f"rt_dli_state\tequ\t${STATE:x}\nrt_dli_rec\tequ\t${REC:x}\n"
            f"rt_dli_cover\tequ\t${COVER:x}\nrt_dirty\tequ\t${RTDIRTY:x}\n{equ}")
    text = (f"{head}\torg\t${CODE:x}\nstart:\tmove.l\td4,-(a7)\n\tmove.l\td6,-(a7)\n"
            f"\tmove.l\td5,-(a7)\n\tjsr\trt_dli_table\n\tlea\t12(a7),a7\ndone:\tnop\n\tnop\n"
            f"{table_text(plant)}")
    code = M.assemble(text, tmp / "dli_table_run.bin")
    return code, code.index(b"\x4e\x71\x4e\x71")


def cover_of(recs: list) -> bytes:
    """Each counter value's cover: the registers the rows up to it write, but WSYNC, each at its
    last write's value byte in the records, the latest row first (tableOf's rule)."""
    out = bytearray(C_SIZE * ROWS)
    last: dict = {}
    for v, rec in enumerate(recs):
        for j, s in enumerate(rec["steps"]):
            reg = s[3] & 0x7F
            if reg != WSYNC:
                last[reg] = (v, R_SIZE * v + R_STEP + 4 * j + 2)
        entries = sorted(last.items(), key=lambda kv: -kv[1][0])
        assert len(entries) <= C_MAX
        c = C_SIZE * v
        w16(out, c, len(entries))
        for k, (reg, (row, off)) in enumerate(entries):
            e = c + 4 + 4 * k
            w16(out, e, off)
            out[e + 2], out[e + 3] = reg, row
    return bytes(out)


def rec_bytes(recs: list) -> bytes:
    out = bytearray()
    for rec in recs:
        b = bytearray(R_SIZE)
        b[0], b[1], b[2], b[3] = 1, len(rec["steps"]), len(rec["noted"]), rec["pad"]
        w16(b, R_AT, rec["at"])
        b[R_ID:R_ID + 8] = rec["timing"].to_bytes(4, "big") + rec["record"].to_bytes(4, "big")
        for j, s in enumerate(rec["steps"]):
            b[R_STEP + 4 * j:R_STEP + 4 * j + 4] = bytes(s)
        for j, i in enumerate(rec["noted"]):
            b[R_NOTED + j] = i
        out += b
    return bytes(out)


def due_fn(st, line, cycle):
    last = line if cycle >= X0 else line - 1
    last = min(last, 255)
    return lambda k: k < st[1] and last >= 0 and st[10 + k] <= last


def model(st, inp, latch, mem, rtdirty, recs, dirty, counter, line, cycle, mx):
    """The contract, in place; (DLIs appended, the value returned, why it stopped)."""
    due = due_fn(st, line, cycle)
    k = st[0]
    if not due(k):
        return 0, 0, "none due"
    if not latch[NMIEN] & 0x80:
        while due(k):
            k += 1
        st[0] = k
        return 0, 0, "NMIEN off"
    handler = r16(st, 2)
    if (not r32(st, 4) or not inp[O_TOPTAKEN] or mem[0x200] | mem[0x201] << 8 != handler
            or any(latch[r] != inp[O_REGS + r] for r in JUMP)):
        return 0, 0, "checks"
    v = v0 = mem[counter]
    ret, why, appended, last = 0, "end", 0, None
    while due(k):
        dlis = inp[O_DLIS]
        if dlis >= N_DLI or appended >= mx:
            why = "window"
            break
        if v >= ROWS or dirty >> v & 1:
            ret, why = v + 1, "fill"
            break
        rec = recs[v]
        nsteps, nnoted = r16(inp, O_NSTEPS), inp[O_NNOTED]
        n, nn = len(rec["steps"]), len(rec["noted"])
        if nsteps + n > STEPS - JUMPS or nnoted + nn > NOTED - JUMPS:
            why = "room"
            break
        d, ident = O_DLI + 6 * dlis, O_IDENTITY + 8 * dlis
        same = (dlis < inp[O_KEPTDLIS] and r16(inp, d) == nsteps and inp[d + 5] == nnoted
                and r32(inp, ident + 4) == rec["record"])
        if not same:
            w16(inp, d, nsteps)
            w16(inp, d + 2, n)
            inp[d + 4], inp[d + 5] = X0, nnoted
            inp[ident:ident + 8] = (rec["timing"].to_bytes(4, "big") +
                                    rec["record"].to_bytes(4, "big"))
            for j, s in enumerate(rec["steps"]):
                inp[O_STEP + 4 * (nsteps + j):O_STEP + 4 * (nsteps + j) + 4] = bytes(s)
            for j, i in enumerate(rec["noted"]):
                w16(inp, O_NOTED + 2 * (nnoted + j), nsteps + i)
        w16(inp, O_NSTEPS, nsteps + n)
        inp[O_NNOTED] = nnoted + nn
        inp[O_DLIS] = dlis + 1
        last = rec
        appended += 1
        v += 1
        k += 1
    if appended:
        inp[O_SHOWN] = 1
        w16(inp, O_AT, last["at"])
        for rec in recs[v0:v]:
            for s in rec["steps"]:
                reg = s[3] & 0x7F
                if reg != WSYNC:
                    latch[reg] = inp[O_REGS + reg] = s[2]
        mem[counter] = v
        rtdirty[counter >> 3] = 0xFF
    st[0] = k
    return appended, ret, why


def draw_rec(rng, regs):
    n = rng.choice((0, 1, 2, 3, 4, 4, 5, 6, rng.randrange(WRITES + 1)))
    steps = []
    for _ in range(n):
        end = rng.randrange(1, 0x7FFF)
        reg = rng.choice(regs)
        steps.append([0x80 | end >> 8, end & 0xFF, rng.getrandbits(8),
                      reg | (0x80 if rng.random() < 0.2 else 0)])
    noted = sorted(rng.sample(range(n), rng.randrange(n + 1))) if n else []
    return {"steps": steps, "noted": noted, "at": rng.getrandbits(15), "pad": rng.getrandbits(8),
            "timing": rng.getrandbits(32), "record": rng.randrange(1, 1 << 32)}


def keep_previous(inp, expected, appended_slots, case, rng):
    """Seed descriptors as left by this buffer's last use, from the expected run: the same
    record at the same offsets (its steps and indexes in place), or the first step, the first
    index or the record identity shifted. Returns the bytes in place, which must stay unwritten."""
    retained = set()
    for i, slot in enumerate(appended_slots):
        d, ident = O_DLI + 6 * slot, O_IDENTITY + 8 * slot
        kind = (case + i) % 4
        inp[d:d + 6] = expected[d:d + 6]
        inp[ident:ident + 8] = expected[ident:ident + 8]
        if kind == 1:
            w16(inp, d, (r16(expected, d) + 1) & 0xFFFF)
        elif kind == 2:
            inp[d + 5] = (expected[d + 5] + 1) & 0xFF
        elif kind == 3:
            inp[ident + 7] ^= 1
        if kind or slot >= inp[O_KEPTDLIS]:
            continue
        first, count, noted = r16(expected, d), r16(expected, d + 2), expected[d + 5]
        at = O_STEP + 4 * first
        inp[at:at + 4 * count] = expected[at:at + 4 * count]
        retained.update(range(PI + at, PI + at + 4 * count))
        # its indexes: up to the next DLI's first index, or the input's end
        nxt = O_DLI + 6 * (slot + 1)
        end = expected[nxt + 5] if slot + 1 in appended_slots else expected[O_NNOTED]
        nn = (end - noted) & 0xFF
        at = O_NOTED + 2 * noted
        inp[at:at + 2 * nn] = expected[at:at + 2 * nn]
        retained.update(range(PI + at, PI + at + 2 * nn))
    return retained


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=47)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    opt = ap.parse_args(argv)
    if opt.plant and opt.plant not in PLANTS:
        raise SystemExit(f"dli-table-run: FAIL unknown plant {opt.plant}")
    rng = random.Random(opt.seed)
    with tempfile.TemporaryDirectory(dir=opt.tmp) as td:
        code, done = program(opt.plant, Path(td))
    c = M.Core()
    c.map(0, MAP)
    c.write(CODE, code)
    c.stubs[CODE + done] = lambda core: True
    c.write(P_GUEST, GUEST.to_bytes(4, "big"))
    c.write(P_CUR, PI.to_bytes(4, "big"))
    c.watch = (PI + O_STEP, PI + INPUT_SIZE)

    bad: list[str] = []
    n = {"cases": 0, "DLIs appended": 0, "runs of 3 or more": 0, "none due": 0, "NMIEN off": 0,
         "checks": 0, "end": 0, "window": 0, "fill": 0, "room": 0, "past the rows": 0,
         "cases retaining bytes": 0}
    for case in range(opt.cases):
        mem = bytearray(rng.getrandbits(8) for _ in range(0x10000))
        latch = bytearray(rng.getrandbits(8) for _ in range(0x50))
        inp = bytearray(rng.getrandbits(8) for _ in range(INPUT_SIZE + GUARD))
        rtdirty = bytearray(rng.getrandbits(8) for _ in range(0x2000))
        inp[O_KEPTDLIS] = rng.choice((N_DLI, N_DLI, 0, rng.randrange(N_DLI)))
        w16(inp, O_NSTEPS, rng.choice((0, rng.randrange(STEPS // 2),
                                       rng.randrange(STEPS - JUMPS - 40, STEPS - JUMPS + 1))))
        inp[O_NNOTED] = rng.choice((0, rng.randrange(NOTED // 2),
                                    rng.randrange(NOTED - JUMPS - 20, NOTED - JUMPS + 1)))
        inp[O_TOPTAKEN] = int(rng.random() < 0.95)
        inp[O_DLIS] = rng.choice((0, 0, 0, rng.randrange(8), rng.randrange(N_DLI),
                                  rng.randrange(N_DLI - 4, N_DLI + 3)))
        nmien = rng.random() < 0.92
        latch[NMIEN] = (latch[NMIEN] | 0x80) if nmien else (latch[NMIEN] & 0x7F)
        for r in JUMP:
            inp[O_REGS + r] = latch[r]
        if rng.random() < 0.05:
            r = rng.choice(JUMP)
            inp[O_REGS + r] ^= 1 << rng.randrange(8)
        nd = rng.choice((0, rng.randrange(1, N_DLI + 1), 25, 25))
        lines = sorted(rng.randrange(8, 248) for _ in range(nd))
        st = bytearray(46)
        st[1] = nd
        st[0] = rng.choice((0, 0, 0, rng.randrange(nd + 1)))
        st[10:10 + nd] = bytes(lines)
        handler = rng.getrandbits(16)
        w16(st, 2, handler)
        st[4:8] = (LABEL if rng.random() < 0.97 else 0).to_bytes(4, "big")
        w16(st, 8, 14)
        st[42:46] = TABLE.to_bytes(4, "big")
        vd = handler if rng.random() < 0.97 else handler ^ 0x100
        mem[0x200], mem[0x201] = vd & 0xFF, vd >> 8
        if nd and rng.random() < 0.85:
            line = lines[rng.randrange(st[0], nd) if st[0] < nd else nd - 1] + rng.choice(
                (-1, 0, 0, 1, 40, 250))
        else:
            line = rng.randrange(0, 262)
        if case % 19 == 0:
            line = 256 + case % 6
        cycle = rng.choice((X0 - 1, X0, rng.randrange(114)))
        counter = rng.choice((0x02A8, rng.randrange(0x0480, 0x10000)))
        v0 = rng.choice((0, 0, rng.randrange(8), rng.randrange(ROWS),
                         rng.randrange(ROWS - 6, ROWS + 2), rng.randrange(256)))
        mem[counter] = v0
        r = rng.random()
        dirty = (0 if r < 0.5 else rng.getrandbits(32) & rng.getrandbits(32) if r < 0.8
                 else rng.getrandbits(32) & 0xFE000000 if r < 0.9 else 1 << rng.randrange(32))
        mx = rng.choice((N_DLI,) * 8 + (rng.randrange(1, 6), 0, -1))
        if rng.random() < 0.15 and mx > 0:  # a mark, or the rows' end, just at the window's end
            wend = v0 + min(N_DLI - inp[O_DLIS], mx)
            if v0 <= wend < ROWS and rng.random() < 0.6:
                dirty |= 1 << wend
            elif inp[O_DLIS] <= N_DLI and v0 < ROWS:
                inp[O_DLIS] = max(0, N_DLI - (ROWS - v0))
                mx = N_DLI
        # the table's registers: at most the cover's, WSYNC besides
        regs = rng.sample([r for r in range(0x50) if r not in (NMIEN, WSYNC)],
                          rng.randrange(1, C_MAX + 1)) + [WSYNC]
        recs = [draw_rec(rng, regs) for _ in range(ROWS)]
        table = bytearray(rng.getrandbits(8) for _ in range(16))
        w16(table, 0, counter)
        counters = [rng.getrandbits(31), rng.getrandbits(31)]

        # the expected run, then the descriptors a last use left, then the run expected from them
        w = [bytearray(x) for x in (st, inp, latch, mem, rtdirty)]
        first_dlis = inp[O_DLIS]
        got_n, _, _ = model(*w, recs, dirty, counter, line, cycle, mx)
        slots = list(range(first_dlis, first_dlis + got_n))
        retained = keep_previous(inp, w[1], slots, case, rng) if got_n else set()
        w_st, w_inp, w_latch, w_mem, w_rtdirty = (bytearray(x) for x in (st, inp, latch, mem, rtdirty))
        got_n, ret, why = model(w_st, w_inp, w_latch, w_mem, w_rtdirty, recs, dirty, counter,
                                line, cycle, mx)

        c.write(GUEST, bytes(mem))
        c.write(LATCH, bytes(latch))
        c.write(PI, bytes(inp))
        c.write(STATE, bytes(st))
        c.write(TABLE, bytes(table))
        recb, coverb = rec_bytes(recs), cover_of(recs)
        c.write(REC, recb)
        c.write(COVER, coverb)
        c.write(RTDIRTY, bytes(rtdirty))
        c.write(DIRTY, dirty.to_bytes(4, "big"))
        c.write(C_TABLED, counters[0].to_bytes(4, "big") + counters[1].to_bytes(4, "big"))
        regs = {r: rng.getrandbits(32) for r in KEPT + ("d0", "d1", "a0", "a1")}
        for r, val in regs.items():
            c.w(r, val)
        regs["d4"], regs["d5"], regs["d6"] = mx & 0xFFFFFFFF, line, cycle
        for r in ("d4", "d5", "d6"):
            c.w(r, regs[r])
        fault = c.run(CODE, 0xFFFFF0, sr=0x2000, sp=STACK)
        got = []
        if fault:
            got.append(f"fault {fault}")
        if c.written & retained:
            got.append("wrote steps or indexes already in place")
        if c.r("d0") != ret:
            got.append(f"returned {c.r('d0')}, not {ret}")
        for r in KEPT:
            if c.r(r) != regs[r]:
                got.append(f"{r} ${c.r(r):08X}, was ${regs[r]:08X}")
        if c.r("a7") != STACK:
            got.append(f"a7 ${c.r('a7'):X}")
        want_counters = ((counters[0] + got_n).to_bytes(4, "big") +
                         (counters[1] + got_n).to_bytes(4, "big"))
        for name, at_, want in (("the state", STATE, w_st), ("the input", PI, w_inp),
                                ("the latch", LATCH, w_latch), ("guest memory", GUEST, w_mem),
                                ("rt_dirty", RTDIRTY, w_rtdirty), ("the records", REC, recb),
                                ("the cover", COVER, coverb), ("the table", TABLE, table),
                                ("the marks", DIRTY, dirty.to_bytes(4, "big")),
                                ("the counters", C_TABLED, want_counters)):
            g = c.read(at_, len(want))
            if bytes(g) != bytes(want):
                diff = [o for o in range(len(want)) if g[o] != want[o]]
                got.append(f"{name} differs at {len(diff)} bytes, first ${diff[0]:X}")
        if got:
            n["bad"] = n.get("bad", 0) + 1
            if len(bad) < 8:
                bad.append(f"case {case}: {nd} DLIs from {st[0]}, line {line} cycle {cycle}, "
                           f"v0 {v0}, max {mx}, {got_n} appended, stopped: {why}: "
                           + "; ".join(got))
            if opt.expect_fail:
                break
        n["cases"] += 1
        n["DLIs appended"] += got_n
        n["runs of 3 or more"] += int(got_n >= 3)
        n["cases retaining bytes"] += bool(retained)
        n[why] += 1
        n["past the rows"] += int(why == "fill" and ret > ROWS)

    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    for b in bad:
        print(f"dli-table-run: {b}")
    print(f"dli-table-run: {summary}")
    nbad = n.get("bad", 0)
    if opt.expect_fail:
        print(f"dli-table-run: {'ok, the plant fails' if nbad else 'FAIL nothing differs'} "
              f"(at case {n['cases']})")
        return 0 if nbad else 1
    short = [k for k, v in n.items() if k != "bad" and v < 20]
    if nbad or short:
        print(f"dli-table-run: FAIL ({nbad} cases differ"
              f"{'; too few: ' + ', '.join(short) if short else ''})")
        return 1
    print(f"dli-table-run: ok ({n['cases']} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
