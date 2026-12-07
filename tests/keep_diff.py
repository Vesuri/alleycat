#!/usr/bin/env python3
"""The keeps (src/runtime/keep.cpp, built for the host with tests/keep_shim.cpp) against every
memory read atari800's DLIs make on a run (make test-present, docs/translator-design.md T17
point 4, docs/runtime.md "The keeps").

A run's `--trace dli` (tests/dli_trace.py records) gives each DLI's reads with the bytes it read
at its scanline, the stores into bytes some DLI has read (main code's or an interrupt's, with
their scanline and cycle and the bytes before and after) and the VBIs. The runtime's frame, from
one VBI to the next, is replayed on the library as the A500 runs it:

- main code's stores go through keepStore (before they land) where rt_keep_map has the byte
  (entries.s's rt_keep's filter), then into memory; an interrupt's
  (the VBI's, the deferred VBI's, the keyboard's) land at once, as the runtime runs those at the
  VBI;
- the DLIs are evaluated, in order, at the frame's end (the VBI) or earlier: at a main-code
  store, with probability --early, every pending DLI at or before the store's scanline is
  evaluated (a collision access, which evaluates them on the A500). As dlieval.cpp's evalTo
  does, a DLI's evaluation is keepSwapTo its scanline, then the DLIs after it that start before
  the first kept store after its start (keepAfter, rt_dli_run's due rule) with no swap of their
  own; each DLI's reads in order against the library's memory, its own stores (INC $02A8 and
  the like) made then, as the band generator makes them; keepSwapOut after them;
- keepFrame at each VBI, with the scanlines of the DLIs the trace has up to the next (the
  A500's come from the display list the copper starts then).

Each read must find the byte atari800's DLI read, and be in the read set (keepReads: the
translator's keep_read_ranges, from build/gen/program.s; the indexed tables bounded by the most
DLIs a frame has, emit.DLI_INDEX_MAX). A byte's first read in the run is not compared (memory's
byte is known only from it). The control: the same reads against memory with no keeps (every
keepSwapTo skipped) must differ on a run where, by the trace alone, main code changes a byte
in the frame after a DLI read it (the title's runs have none). A scripted case first holds what no tape has: a DLI's own store into a byte main code
stores after it (scripted()).

--plant NAME: keep.cpp with one deliberate error; the run must then fail (--expect-fail), and
stops at its first finding.

usage: keep_diff.py REFDIR [--early P] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "keep: ok (...)" or "keep: FAIL ...".
"""
from __future__ import annotations

import argparse
import ctypes
import os
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import dli_trace as T  # noqa: E402

KEEP = REPO / "src/runtime/keep.cpp"
KEEP_MAX = 4                # the list built short: a full list, and its evaluation, at every run
PLANTS = {
    "order": ("uint16_t pk = keepPos(line, kPresentDliX0);\n    // the first kept byte", "uint16_t pk = keepPos(line + 16, kPresentDliX0);\n    // the first kept byte"),
    "first": ("    if (keepReads(addr)) {", "    bool again = false;\n    for (uint16_t i = 0; i < s_nkept; i++)\n        again = again || s_kept[i].addr == addr;\n    if (keepReads(addr) && !again) {"),
    "latest": ("    for (uint16_t i = s_back; i > f; i--) {", "    for (uint16_t i = f + 1; i <= s_back; i++) {"),
    "handler": ("        k.old = guestRead(k.addr);                  // a handler's store since is the byte kept\n", ""),
    "frame": ("    s_nkept = s_back = 0;\n", "    s_back = s_nkept;\n"),
    "clamp": ("    if (p < s_last) {\n        p = s_last;\n        posLine(p, line, cycle);\n    }\n", ""),
    "restore": ("            mark(keep_screen_ranges[j], s_doneLo, s_doneHi);", "            (void)j;"),
    "after": ("    posLine(s_kept[f].pos, storeLine, storeCycle);", "    posLine(s_kept[f + 1 < s_nkept ? f + 1 : f].pos, storeLine, storeCycle);"),
    "interval": ("        if (j <= s_next) {", "        if (j <= s_next + 1) {"),
    "evaluated": ("        if (j <= s_next) {", "        if (j == 0) {"),
    "drop": ("    if (next == s_ndli)\n        f = s_nkept;", "    if (next >= 0)\n        f = s_nkept;"),
    "since": ("s_kept[i - 1].pos > s_dli[j - 1]; i--)", "s_kept[i - 1].pos > 0; i--)"),
    "position": ("        p = s_last;\n        posLine(p, line, cycle);\n", "        p = s_last;\n"),
}


def ranges(program: Path, name: str) -> list[tuple[int, int]]:
    text = program.read_text()
    m = re.search(rf"^{name}:\n((?:\tdc\.w\t\$[0-9a-f]+,\$[0-9a-f]+\n)*)", text, re.M)
    if not m:
        raise SystemExit(f"keep: FAIL no {name} in {program} (make gen)")
    return [tuple(int(x, 16) for x in re.findall(r"\$([0-9a-f]+)", ln))
            for ln in m.group(1).splitlines()]


def library(plant: str | None, tmp: Path) -> ctypes.CDLL:
    src = KEEP.read_text()
    if plant:
        old, new = PLANTS[plant]
        if src.count(old) != 1:
            raise SystemExit(f"keep: FAIL the plant's text occurs {src.count(old)} times")
        src = src.replace(old, new)
    tmp.mkdir(parents=True, exist_ok=True)
    path = tmp / "keep.cpp"
    path.write_text(src)
    lib = tmp / "libkeep.dylib"
    subprocess.run(["clang++", "-std=c++17", "-O1", "-Wall", "-Wextra", "-Werror", "-shared",
                    f"-DKEEP_MAX={KEEP_MAX}",
                    "-fPIC", "-include", "stdint.h", f"-I{REPO / 'src/runtime'}", str(path),
                    str(REPO / "tests/keep_shim.cpp"), "-o", str(lib)], check=True)
    k = ctypes.CDLL(str(lib))
    for f in ("keep_init", "keep_store", "keep_store_at", "keep_swap_to", "keep_swap_out",
              "keep_frame", "keep_evaluated"):
        getattr(k, f).restype = ctypes.c_char_p
    k.keep_guest.restype = ctypes.POINTER(ctypes.c_uint8)
    k.keep_stat.restype = ctypes.c_uint32
    k.keep_map_bytes.restype = ctypes.POINTER(ctypes.c_uint8)
    return k


def frame_dlis(refdir: Path) -> list[list[int]]:
    """The scanlines of each frame's DLIs: before the first VBI, then after each."""
    out, cur = [[]], False
    for r in T.records(refdir):
        if r[0] == "vbi":
            out.append([])
        elif r[0] == "insn":
            if not cur:
                out[-1].append(r[3])
                cur = True
            if r[1] == 0x40:
                cur = False
    return out


def lines_arg(lines: list[int]):
    return (ctypes.c_uint8 * max(len(lines), 1))(*lines), len(lines)


class Run:
    def __init__(self, lib, keeps: bool, early: float, seed: int, dlis: list[list[int]]):
        self.k, self.keeps, self.early = lib, keeps, early
        self.dlis, self.vbis = dlis, 0
        self.done = 0               # the frame's DLIs evaluated
        self.stopped = None         # a loud stop's text: a finding
        self.call("keep_frame", *lines_arg(dlis[0]))
        self.rng = random.Random(seed)
        self.mem = lib.keep_guest()
        self.known = bytearray(0x10000)
        self.pending = []           # DLIs not yet evaluated: (line, [events])
        self.cur = None             # the DLI being read from the trace
        self.dli_read: set[int] = set()     # the bytes the frame's DLIs have read so far
        self.map0 = bytes(lib.keep_map_bytes()[:0x2000])   # rt_keep_map as keepInit leaves it
        self.n = {"DLIs": 0, "reads": 0, "first reads": 0, "differ": 0, "outside": 0,
                  "later stores": 0, "map differs": 0, "swaps": 0,
                  "early": 0, "main stores": 0, "full": 0}
        self.bad: list[str] = []
        self.frame = 0

    def call(self, what, *a):
        r = getattr(self.k, what)(*a)
        if r:
            self.stop(what, a, r)

    def stop(self, what, a, r):
        """A loud stop (or a list still full) is a finding: a difference, and the run ends."""
        if not self.stopped:
            self.stopped = f"frame {self.frame}: {what}{a}: {r.decode()}"
            self.bad.insert(0, self.stopped)
            self.n["differ"] += 1

    def evaluate(self, upto):
        """The pending DLIs at or before scanline upto (None: all)."""
        bound = None        # rt_dli_run's limit after the last swap (dlieval.cpp's evalTo)
        first = self.done
        while self.pending and (upto is None or self.pending[0][0] <= upto):
            line, events = self.pending.pop(0)
            if self.keeps and not (bound and (line < bound[0] or
                                              (line == bound[0] and T.X0_A500 <= bound[1]))):
                # memory as of this DLI's start; the DLIs after it that start before the first
                # kept store after it read the same memory, unswapped, as rt_dli_run replays them
                self.call("keep_swap_to", line)
                sl, sc = ctypes.c_int(), ctypes.c_int()
                bound = ((sl.value, sc.value - 1) if self.k.keep_after(line, ctypes.byref(sl),
                                                                       ctypes.byref(sc))
                         else (1 << 20, 0))
                self.n["swaps"] += 1
            for e in events:
                if e[0] == "read":
                    a, v = e[1], e[2]
                    self.n["reads"] += 1
                    if not self.k.keep_reads(a):
                        self.n["outside"] += 1
                        if len(self.bad) < 6:
                            self.bad.append(f"frame {self.frame} line {line}: ${a:04X} read, "
                                            f"outside the read set")
                    if e[3]:
                        self.n["first reads"] += 1
                        continue
                    if self.mem[a] != v:
                        self.n["differ"] += 1
                        if len(self.bad) < 6:
                            self.bad.append(f"frame {self.frame} line {line}: ${a:04X} "
                                            f"${self.mem[a]:02X}, atari800 read ${v:02X}")
                else:
                    self.mem[e[1]] = e[2]
            self.n["DLIs"] += 1
            self.done += 1
        if self.keeps:
            self.call("keep_swap_out")
            if self.done != first:                      # dliEvalTo's, after an evaluation
                self.call("keep_evaluated", self.done)

    def feed(self, r):
        kind = r[0]
        if kind == "frame":
            self.frame = r[1]
        elif kind == "vbi":
            self.evaluate(None)
            self.vbis += 1
            self.done = 0
            self.call("keep_frame", *lines_arg(self.dlis[self.vbis]))
            self.dli_read.clear()
            if self.keeps and bytes(self.k.keep_map_bytes()[:0x2000]) != self.map0:
                self.n["map differs"] += 1
                self.n["differ"] += 1
                if len(self.bad) < 6:
                    self.bad.append(f"frame {self.frame}: rt_keep_map after keepFrame is not "
                                    f"keepInit's")
        elif kind == "insn":
            if self.cur is None:
                self.cur = (r[3], [])
            if r[1] == 0x40:
                self.pending.append(self.cur)
                self.cur = None
        elif kind == "read" and self.cur is not None:
            a, v = r[1], r[2]
            first = not self.known[a]
            if first:               # its byte known from here: memory's as of now
                self.known[a] = 1
                self.mem[a] = v
            self.cur[1].append(("read", a, v, first))
            self.dli_read.add(a)
        elif kind == "store":
            _, intr, a, line, cycle, old, new = r
            if self.cur is not None:            # the DLI's own: at its evaluation
                self.cur[1].append(("store", a, new))
                return
            if not intr:
                self.n["main stores"] += 1
                if old != new and a in self.dli_read:   # after a DLI's read, in its frame
                    self.n["later stores"] += 1
                if self.early and self.rng.random() < self.early and self.pending:
                    self.n["early"] += 1
                    self.evaluate(line - 1 if cycle < 32 else line)
                if self.keeps and self.k.keep_map(a):      # rt_keep's filter
                    pl, pc = ctypes.c_int(), ctypes.c_int()
                    r = self.k.keep_store_at(a, line, cycle, ctypes.byref(pl), ctypes.byref(pc))
                    if r == b"full":
                        # rt_keep_store's: the DLIs before the store's position (keepStore's),
                        # then the store again, which must find room (else the runtime's loud stop)
                        self.n["full"] += 1
                        self.evaluate(pl.value - 1 if pc.value < 32 else pl.value)
                        r = self.k.keep_store(a, line, cycle)
                    if r:
                        self.stop("keep_store", (a, line, cycle), r)

            self.mem[a] = new
            self.known[a] = 1


def scripted(lib, screen) -> list[str]:
    """A DLI's own store into a byte main code stores after it, which no tape has: main code
    stores $11 into a read-set byte A at line 100 over $00; the DLI of line 50 (evaluated after)
    stores $22 into A; the DLI of line 60 must read $22, that of line 120 $11, and memory after
    the evaluation $11; a later evaluation's DLI of line 70 must read $22. Then keepFrame, and a
    store at line 10 before a DLI at line 20: memory's byte. Then a full list, its DLI evaluated and
    the kept bytes dropped. Then a full list whose next store's clock is behind the frame's last
    keep: the store at the last keep's position, the DLIs before it evaluated, then room. Then a
    screen byte done for the frame and back at keepFrame."""
    out = []
    a = next(x for x in range(0x10000) if lib.keep_reads(x))
    m = lib.keep_guest()
    m[a] = 0
    lib.keep_frame(*lines_arg([50, 60, 70, 120]))
    lib.keep_store(a, 100, 0)
    m[a] = 0x11
    lib.keep_swap_to(50)
    if m[a] != 0:
        out.append(f"the DLI of line 50 found ${m[a]:02X} at ${a:04X}, not $00")
    m[a] = 0x22
    lib.keep_swap_to(60)
    if m[a] != 0x22:
        out.append(f"the DLI of line 60 found ${m[a]:02X}, not the DLI of line 50's $22")
    lib.keep_swap_to(120)                   # past the store: memory's again
    if m[a] != 0x11:
        out.append(f"the DLI of line 120 found ${m[a]:02X}, not main code's $11")
    lib.keep_swap_out()
    if m[a] != 0x11:
        out.append(f"memory ${m[a]:02X} after the DLIs, not main code's $11")
    lib.keep_swap_to(70)                    # a later evaluation, before the store
    if m[a] != 0x22:
        out.append(f"a later DLI of line 70 found ${m[a]:02X}, not the DLI of line 50's $22")
    lib.keep_swap_out()
    lib.keep_frame(*lines_arg([20]))
    lib.keep_store(a, 10, 0)
    m[a] = 0x33
    lib.keep_swap_to(20)
    if m[a] != 0x33:
        out.append(f"the DLI of line 20 found ${m[a]:02X}, not the store of line 10's $33")
    lib.keep_swap_out()
    # a full list: KEEP_MAX read-set bytes stored after the DLI of line 50, and the next store
    # finds no room; the DLI of line 50 evaluated (dliEvalTo), the list holds nothing its DLI of
    # line 120 needs, the store needs no keep, and one after line 120 is kept again
    rs = [x for x in range(0x10000) if lib.keep_reads(x)][:KEEP_MAX + 2]
    lib.keep_frame(*lines_arg([50, 120]))
    for i, b in enumerate(rs[:KEEP_MAX]):
        lib.keep_store(b, 60 + i, 0)
    if lib.keep_store(rs[KEEP_MAX], 90, 0) != b"full":
        out.append(f"{KEEP_MAX} bytes kept, yet the list is not full")
    lib.keep_swap_to(50)
    lib.keep_swap_out()
    lib.keep_evaluated(1)
    kept = lib.keep_stat(1)
    if lib.keep_store(rs[KEEP_MAX], 90, 0) is not None or lib.keep_stat(1) != kept:
        out.append("a store after only evaluated DLIs is kept, or finds the list full")
    m[rs[0]] = 0x44
    if lib.keep_store(rs[0], 130, 0) is not None or lib.keep_stat(1) != kept + 1:
        out.append("a store after the DLI of line 120 is not kept after the drop")
    m[rs[0]] = 0x55
    lib.keep_swap_to(120)
    if m[rs[0]] != 0x44:
        out.append(f"the DLI of line 120 found ${m[rs[0]]:02X}, not $44 from before its store")
    lib.keep_swap_out()
    # an evaluation that leaves a store kept after the next DLI's start (an evaluation ends at
    # the access, after every kept store, so no tape has one): only those before it dropped
    lib.keep_frame(*lines_arg([50, 120]))
    m[rs[1]] = 0x66
    lib.keep_store(rs[1], 130, 0)
    m[rs[1]] = 0x77
    lib.keep_swap_to(50)
    lib.keep_swap_out()
    lib.keep_evaluated(1)
    lib.keep_swap_to(120)
    if m[rs[1]] != 0x66:
        out.append(f"the DLI of line 120 found ${m[rs[1]]:02X}, not $66: its kept byte dropped")
    lib.keep_swap_out()
    # a full list whose next store's clock is behind the frame's last keep (the guest clock in
    # the next frame before the VBI, seed 109's title on the target): the store is at the last
    # keep's position, after the DLI of line 120, which is evaluated there; then it needs no keep
    lib.keep_frame(*lines_arg([50, 120]))
    for i, b in enumerate(rs[:KEEP_MAX]):
        lib.keep_store(b, 130 + i, 0)
    pl, pc = ctypes.c_int(), ctypes.c_int()
    r = lib.keep_store_at(rs[KEEP_MAX], 60, 0, ctypes.byref(pl), ctypes.byref(pc))
    if r != b"full" or (pl.value, pc.value) != (130 + KEEP_MAX - 1, 0):
        out.append(f"a full list's store behind the last keep: {r}, at line {pl.value} cycle "
                   f"{pc.value}, not full at the last keep's line {130 + KEEP_MAX - 1}")
    n = sum(1 for x in (50, 120) if x <= (pl.value - 1 if pc.value < 32 else pl.value))
    for x in (50, 120)[:n]:
        lib.keep_swap_to(x)
    lib.keep_swap_out()
    lib.keep_evaluated(n)
    if lib.keep_store(rs[KEEP_MAX], 60, 0) is not None:
        out.append("a full list's store behind the last keep finds the list full after the DLIs "
                   "before its position")
    lib.keep_frame(*lines_arg([]))
    # a screen byte done (the shim's presentScreenStore marks it): rt_keep skips it for the
    # rest of the frame, and keepFrame brings its bit back
    for f, l in screen[:1]:
        b = (f + l) // 2
        if not lib.keep_map(b):
            out.append(f"screen byte ${b:04X} is not in rt_keep_map")
        lib.keep_store(b, 100, 0)
        if lib.keep_map(b):
            out.append(f"screen byte ${b:04X} done, yet still in rt_keep_map")
        lib.keep_frame(*lines_arg([]))
        if not lib.keep_map(b):
            out.append(f"screen byte ${b:04X}: keepFrame does not bring its bit back")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("refdir", type=Path)
    ap.add_argument("--early", type=float, default=0.1)
    ap.add_argument("--seed", type=int, default=28)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    ap.add_argument("--program", type=Path, default=REPO / "build/gen/program.s")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"keep: FAIL unknown plant {a.plant}")
    if not (a.refdir / "trace-dli.bin").exists():
        raise SystemExit(f"keep: FAIL no {a.refdir}/trace-dli.bin")
    reads, screen = ranges(a.program, "keep_read_ranges"), ranges(a.program, "keep_screen_ranges")
    dlis = frame_dlis(a.refdir)
    results = {}
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        for keeps in ((True,) if a.plant else (True, False)):
            lib = library(a.plant, Path(td) / ("on" if keeps else "off"))
            flat = [x for r in reads for x in r]
            fs = [x for r in screen for x in r]
            lib.keep_ranges((ctypes.c_uint16 * len(flat))(*flat), len(reads),
                            (ctypes.c_uint16 * len(fs))(*fs), len(screen))
            r = lib.keep_init()
            if r:
                raise SystemExit(f"keep: FAIL keepInit: {r.decode()}")
            if keeps:
                wrong = scripted(lib, screen)
                if wrong:
                    print(f"keep: the scripted case: {wrong[0]}")
                    if a.expect_fail:
                        print("keep: ok, the plant fails")
                        return 0
                    print(f"keep: FAIL the scripted case: {'; '.join(wrong)}")
                    return 1
            run = Run(lib, keeps, a.early, a.seed, dlis)
            for rec in T.records(a.refdir):
                run.feed(rec)
                if run.stopped or (a.expect_fail and run.n["differ"]):
                    break
            run.evaluate(None)
            run.n["kept"] = lib.keep_stat(1)
            run.n["put back"] = lib.keep_stat(2)
            results[keeps] = run
    on = results[True]
    summary = ", ".join(f"{v} {k}" for k, v in on.n.items())
    print(f"keep: {a.refdir.name}: {summary}")
    if a.expect_fail:
        print(f"keep: {'ok, the plant fails' if on.n['differ'] else 'FAIL nothing differs'}"
              + (f": {on.bad[0]}" if on.bad else ""))
        return 0 if on.n["differ"] else 1
    off = results[False]
    print(f"keep: {a.refdir.name}: the control, no keeps: {off.n['differ']} of "
          f"{off.n['reads'] - off.n['first reads']} reads differ")
    for b in on.bad:
        print(f"keep: {b}")
    fail = []
    if on.n["differ"] or on.n["outside"]:
        fail.append(f"{on.n['differ']} reads differ, {on.n['outside']} outside the read set")
    if not on.n["DLIs"]:
        fail.append("no DLI")
    if on.n["later stores"] and not off.n["differ"]:
        fail.append("the control: main code changes bytes after a DLI read them in its frame, "
                    "yet no read differs without the keeps")
    if fail:
        print(f"keep: FAIL {'; '.join(fail)}")
        return 1
    print(f"keep: ok ({on.n['DLIs']} DLIs, {on.n['reads']} reads, {on.n['kept']} bytes kept; "
          f"without the keeps {off.n['differ']} differ)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
