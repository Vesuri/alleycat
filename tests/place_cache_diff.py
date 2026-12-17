#!/usr/bin/env python3
"""placeDlis' cache (src/runtime/present.cpp) against the presenter built with PLACE_CACHE_OFF,
which times and places every DLI (make test-present, docs/runtime.md "The presenter").

present.cpp is built twice for the host with tests/present_shim.cpp: as it is (a plant changes
it), and with PLACE_CACHE_OFF. Both libraries take the same sequences: a random walk
(present_walk_lines: each scanline's instruction and fetch, and the DLIs' scanlines), then
frames of DLIs placed through presentPmBegin (present_pm_place), each changing one of the
cache's key parts or none:
- again: the same frame;
- walk: the same frame over a walk whose lines' instructions and fetches changed;
- x0, cycles: a DLI's first cycle, a step's cycles;
- value: a step a colour's write of another value, half of the time the last DLI's last step
  (the end of the steps the frame's cache compares);
- entry: DMACTL or HSCROL at the top, which the first DLI enters with;
- shift: a step more at the start, so every later DLI's steps move a slot;
- shrink: steps fewer at the start, so every later DLI's steps move into slots the one before
  it held;
- overlap: the frame without its last DLI, the one before it with that DLI's steps appended (so
  it fills that DLI's slots with the same steps), then the frame again;
- drop: the frame without its last DLI, its steps left in the frame's, then the frame again;
- order: the first DLI's steps moved after the others' (its slots after theirs), then that
  frame with a step a colour's write of another value; the sequence goes on from the frame
  before;
- slide: the same steps, a step more at the end, with every DLI's first slot one later (so
  each DLI's steps are the next DLI's window, and the slots get the frame's own steps), then
  the frame again;
- new: another frame.
A frame's DLIs have uniform steps (one step repeated) or random ones. The bands, or the stop's
text, must match after every frame, and the cached build must have kept some DLIs' bands,
placed others afresh, and left some frames' bands as the frame before's (present_placed).

--plant NAME: present.cpp with one deliberate error (PLANTS); the run must then fail
(--expect-fail).

usage: place_cache_diff.py [--seed S] [--scenarios N] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "place-cache: ok (...)" or "place-cache: FAIL ...".
"""
from __future__ import annotations

import argparse
import collections
import ctypes
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PRESENT = REPO / "src/runtime/present.cpp"
SHIM = REPO / "tests/present_shim.cpp"

LINES = 262                     # an NTSC frame's scanlines
FIRST, LAST = 8, 248            # the display's first scanline and the first past it
MAX_DLI, MAX_STEPS = 32, 1536   # kPresentMaxDli, kPresentDliSteps
RUN, INSN, WRITE, WSYNC, JUMP = 0, 1, 2, 3, 4
DMACTL, HSCROL = 0x40, 0x44
# the registers a DLI writes: HPOS and SIZE, the colours, PRIOR, GRACTL, DMACTL, CHACTL,
# HSCROL, VSCROL, PMBASE, CHBASE, and two the presenter does not read (HITCLR, NMIRES)
REGS = list(range(0x0D)) + list(range(0x12, 0x1C)) + [0x1D, 0x40, 0x41, 0x44, 0x45, 0x47, 0x49,
                                                     0x1E, 0x4F]
JUMP_REGS = [0x00, 0x04, 0x12, 0x16, 0x1A, 0x40, 0x44, 0x47, 0x49]
DMACTLS = [0x22, 0x26, 0x2A, 0x2E, 0x3E]          # the normal playfield width
HEIGHT = {2: 8, 3: 10, 4: 8, 5: 16, 6: 8, 7: 16, 8: 8, 9: 4, 10: 4, 11: 2, 12: 1, 13: 2, 14: 1,
          15: 1}

PLANTS = {
    "walk": ("c.walk != s_walk || c.first", "c.first"),
    "first": ("c.first != d.first || ", ""),
    "steps": ("if (*cached++ != *st++)", "if (*cached++ != *st++ && false)"),
    "x0": ("c.x0 != d.x0 ||", "(c.x0 != d.x0 && false) ||"),
    "entry": ("c.dmactl != dmactl || c.hscrol != hscrol)",
              "(c.dmactl != dmactl && false) || (c.hscrol != hscrol && false))"),
    "overlap": ("if (e.walk && e.first < d.first + d.n && d.first < e.first + e.n)", "if (false)"),
    "out-state": ("        dmactl = c.dmactlOut;\n        hscrol = c.hscrolOut;\n", ""),
    "merge": ("if (!nout || out[nout - 1].line <= b[0].line) {", "if (true) {"),
    "frame-walk": ("if (f.walk != s_walk || f.ndli", "if (f.ndli"),
    "frame-ndli": ("f.ndli != ndli || f.dmactl", "f.dmactl"),
    "frame-entry": ("f.dmactl != dmactl || f.hscrol != hscrol)",
                    "(f.dmactl != dmactl && false) || (f.hscrol != hscrol && false))"),
    "frame-first-n": ("if (*(const Long*)d != *(const Long*)e || d->x0", "if (d->x0"),
    "frame-first": ("*(const Long*)d != *(const Long*)e ||", "d->n != e->n ||"),
    "frame-x0": ("|| d->x0 != e->x0 ||", "||"),
    "frame-order": ("|| d->first < end)", ")"),
    "frame-steps": ("if (*now++ != *was++)", "if (*now++ != *was++ && false)"),
    "frame-span": ("(int16_t)(end - lo); --i >= 0;)", "(int16_t)(end - lo); --i > 0;)"),
    "refresh-range": ("f.grouped ? f.firstBand[pastChanged] : f.nout",
                      "f.grouped ? f.firstBand[pastChanged] - (f.firstBand[pastChanged] > first) : f.nout"),
}
# Both exact reuse and reuse of timing alone rely on these keys and the DMA state.
SITES = dict.fromkeys(("walk", "first", "x0", "entry"), 3)
SITES.update(dict.fromkeys(("out-state", "frame-walk", "frame-ndli", "frame-entry"), 2))


def build(src: Path, out: Path, *defines: str) -> None:
    cmd = ["clang++", "-std=c++17", "-O1", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
           "-include", "stdint.h", f"-I{REPO / 'src/runtime'}", *defines, str(src), str(SHIM),
           "-o", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"place-cache: FAIL building {out.name}:\n{r.stderr[:2000]}")


class Lib:
    def __init__(self, path: Path):
        self.lib = ctypes.CDLL(str(path), mode=os.RTLD_LOCAL)
        L = self.lib
        L.present_walk_lines.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                                         ctypes.c_int]
        L.present_pm_place.restype = ctypes.c_char_p
        L.present_pm_place.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int,
                                       ctypes.POINTER(ctypes.c_uint16), ctypes.c_int,
                                       ctypes.c_char_p, ctypes.c_int,
                                       ctypes.POINTER(ctypes.c_int)]
        L.present_placed.argtypes = [ctypes.POINTER(ctypes.c_uint32)]
        self.out = ctypes.create_string_buffer(3 * 640 * 2)

    def walk(self, w) -> None:
        ir, fetched, lines = w
        self.lib.present_walk_lines(bytes(ir), bytes(fetched), bytes(lines), len(lines))

    def place(self, f):
        top, steps, dlis = f
        flat = bytes(b for s in steps for b in s)
        arr = (ctypes.c_uint16 * max(1, 3 * len(dlis)))(*[v for d in dlis for v in d])
        n = ctypes.c_int(0)
        why = self.lib.present_pm_place(bytes(top), flat, len(steps), arr, len(dlis), self.out,
                                        len(self.out), ctypes.byref(n))
        if why:
            return why.decode(), b""
        return None, self.out.raw[:3 * n.value]

    def placed(self) -> tuple[int, int, int]:
        v = (ctypes.c_uint32 * 3)()
        self.lib.present_placed(v)
        return v[0], v[1], v[2]


def walk(rng: random.Random):
    """A display list's scanlines: each one's instruction and fetch, and the DLIs' scanlines."""
    ir, fetched, dli = [0] * LINES, [0] * LINES, []
    line = FIRST
    while line < LAST:
        if rng.random() < 0.2:
            ins, h = rng.randrange(8) << 4, 0
            h = (ins >> 4) + 1
        else:
            mode = rng.choice(sorted(HEIGHT))
            ins, h = mode | (0x40 if rng.random() < 0.3 else 0) | \
                (0x10 if rng.random() < 0.2 else 0), HEIGHT[mode]
        if rng.random() < 0.35:
            ins |= 0x80
        h = min(h, LAST - line)
        for k in range(line, line + h):
            ir[k] = ins
        fetched[line] = 1
        if ins & 0x80 and len(dli) < MAX_DLI:
            dli.append(line + h - 1)
        line += h
    return ir, fetched, dli


def step(rng: random.Random):
    k = rng.random()
    if k < 0.25:
        return (RUN, 0, 0, rng.randint(2, 60))
    if k < 0.5:
        return (INSN, 0, 0, rng.randint(2, 7))
    if k < 0.8:
        reg = rng.choice(REGS)
        # now and then a narrow playfield, which the timing model stops on
        value = rng.choice(DMACTLS + [0x21]) if reg == DMACTL else rng.randrange(256)
        return (WRITE, reg, value, 4)
    if k < 0.9:
        return (WSYNC, 0, 0, 4)
    reg = rng.choice(JUMP_REGS)
    value = rng.choice(DMACTLS) if reg == DMACTL else rng.randrange(256)
    return (JUMP, reg, value, 0)


def frame(rng: random.Random, w):
    """A frame's top and its DLIs (first, n, x0) at the walk's lines, uniform or random."""
    top = [rng.randrange(256) for _ in range(0x50)]
    top[DMACTL] = rng.choice(DMACTLS)
    top[HSCROL] = rng.randrange(16)
    ndli = len(w[2]) if rng.random() < 0.8 else rng.randint(0, len(w[2]))
    uniform = rng.random() < 0.4
    one = (WRITE, rng.choice(REGS[:0x0D] + [0x12, 0x16]), rng.randrange(256), 4)
    steps, dlis = [], []
    for _ in range(ndli):
        n = rng.randint(1, 12 if uniform else 20)
        if len(steps) + n > MAX_STEPS:
            break
        dlis.append([len(steps), n, rng.randint(24, 40)])
        steps += [one] * n if uniform else [step(rng) for _ in range(n)]
    return top, steps, dlis


def copy(f):
    top, steps, dlis = f
    return list(top), list(steps), [list(d) for d in dlis]


def mutate(rng: random.Random, op: str, f, w):
    """The frames op places, and the walk it sets first (or None)."""
    top, steps, dlis = copy(f)
    if op == "again":
        return [f], None
    if op == "walk":
        ir, fetched, lines = list(w[0]), list(w[1]), w[2]
        for _ in range(rng.randint(1, 30)):
            k = rng.randrange(FIRST, LAST)
            mode = rng.choice([0] + sorted(HEIGHT))
            ir[k] = (ir[k] & 0x80) | mode | (0x40 if rng.random() < 0.3 else 0) | \
                (0x10 if mode and rng.random() < 0.2 else 0)
            fetched[k] = rng.randrange(2)
        return [f], (ir, fetched, lines)
    if op == "x0" and dlis:
        d = rng.choice(dlis)
        d[2] = rng.randint(24, 40)
    elif op == "cycles" and steps:
        i = rng.randrange(len(steps))
        k, r, v, c = steps[i]
        steps[i] = (k, r, v, rng.randint(2, 60) if k == RUN else c + 1)
    elif op == "value" and dlis:
        last = dlis[-1][0] + dlis[-1][1] - 1
        i = last if rng.random() < 0.5 else rng.randrange(last + 1)
        reg = rng.choice([0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1A])
        old = steps[i][2] if steps[i][0] == WRITE and steps[i][1] == reg else -1
        steps[i] = (WRITE, reg, rng.choice([v for v in range(256) if v != old]), 4)
    elif op == "entry":
        if rng.random() < 0.5:
            top[DMACTL] = rng.choice(DMACTLS)
        else:
            top[HSCROL] = rng.randrange(16)
    elif op == "shift" and dlis and len(steps) < MAX_STEPS:
        steps.insert(0, steps[0])
        dlis[0][1] += 1
        for d in dlis[1:]:
            d[0] += 1
    elif op == "shrink" and dlis and dlis[0][1] > 1:
        m = rng.randint(1, dlis[0][1] - 1)
        del steps[:m]
        dlis[0][1] -= m
        for d in dlis[1:]:
            d[0] -= m
    elif op == "overlap" and len(dlis) >= 2:
        last = dlis.pop()
        dlis[-1][1] += last[1]          # its steps follow the one before's: the same slots
        return [(top, steps, dlis), f], None
    elif op == "drop" and dlis:
        dlis.pop()                      # its steps stay, no DLI's
        return [(top, steps, dlis), f], None
    elif op == "order" and len(dlis) >= 2:
        f0, n0 = dlis[0][0], dlis[0][1]
        moved = steps[f0:f0 + n0]
        del steps[f0:f0 + n0]
        for d in dlis[1:]:
            d[0] -= n0
        dlis[0][0] = len(steps)
        steps += moved
        other = list(steps)
        i = rng.randrange(len(other))
        reg = rng.choice([0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1A])
        old = other[i][2] if other[i][0] == WRITE and other[i][1] == reg else -1
        other[i] = (WRITE, reg, rng.choice([v for v in range(256) if v != old]), 4)
        return [(top, steps, dlis), (top, other, [list(d) for d in dlis])], None
    elif op == "slide" and dlis and len(steps) < MAX_STEPS:
        steps.append(steps[-1] if rng.random() < 0.5 else step(rng))
        for d in dlis:
            d[0] += 1
        return [(top, steps, dlis), f], None
    return [(top, steps, dlis)], None


OPS = ["again", "walk", "x0", "cycles", "value", "entry", "shift", "shrink", "overlap", "drop", "order", "slide",
       "new"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=29)
    ap.add_argument("--scenarios", type=int, default=300)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"place-cache: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        td = Path(td)
        src = PRESENT
        if a.plant:
            old, new = PLANTS[a.plant]
            s = PRESENT.read_text()
            expected = SITES.get(a.plant, 1)
            if s.count(old) != expected:
                raise SystemExit(f"place-cache: FAIL the plant's text occurs {s.count(old)} times")
            src = td / "present.cpp"
            src.write_text(s.replace(old, new))
        build(src, td / "cached.dylib")
        build(PRESENT, td / "uncached.dylib", "-DPLACE_CACHE_OFF")
        cached, ref = Lib(td / "cached.dylib"), Lib(td / "uncached.dylib")

        n = collections.Counter()
        bad: list[str] = []
        for sc in range(a.scenarios):
            w = walk(rng)
            cached.walk(w)
            ref.walk(w)
            f = frame(rng, w)
            seq = [("first", [f], None)]
            for _ in range(12):
                op = rng.choice(OPS)
                if op == "new":
                    f = frame(rng, w)
                    seq.append((op, [f], None))
                    continue
                frames, nw = mutate(rng, op, f, w)
                seq.append((op, frames, nw))
                if nw:
                    w = nw
                if op not in ("again", "overlap", "walk", "order"):   # order: the others' DLI 0 leads
                    f = frames[-1]
            # the walks a sequence sets are part of it: replay it on both, in order
            for op, frames, nw in seq:
                if nw:
                    cached.walk(nw)
                    ref.walk(nw)
                for fr in frames:
                    n[op] += 1
                    got, want = cached.place(fr), ref.place(fr)
                    if got[0]:
                        n["stops"] += 1
                    if got != want:
                        if a.expect_fail:
                            print(f"place-cache: ok, the plant {a.plant} fails (scenario {sc} {op})")
                            return 0
                        n["bad"] += 1
                        if len(bad) < 6:
                            bad.append(f"scenario {sc} {op}: cached {got[0] or len(got[1]) // 3} "
                                       f"bands, uncached {want[0] or len(want[1]) // 3}")
        placed, kept, frames = cached.placed()
        rplaced, rkept, rframes = ref.placed()
    summary = (f"{sum(v for k, v in n.items() if k not in ('bad', 'stops'))} frames over "
               f"{a.scenarios} walks ({', '.join(f'{n[o]} {o}' for o in ['first'] + OPS)}), "
               f"{n['stops']} stops; the cache kept {kept} DLIs' bands and placed {placed}, "
               f"left {frames} frames' bands, uncached {rplaced}")
    for b in bad:
        print(f"place-cache: {b}")
    ok = not n["bad"] and kept > 0 and placed > 0 and frames > 0 and rkept == 0 and rframes == 0
    if not (kept > 0 and placed > 0 and frames > 0) and not a.expect_fail:
        print("place-cache: the cached build did not keep, place and leave frames' bands")
    if a.expect_fail:
        print(f"place-cache: FAIL the plant {a.plant} passed ({summary})")
        return 1
    print(f"place-cache: {'ok' if ok else 'FAIL'} ({summary})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
