#!/usr/bin/env python3
"""The presenter's DLI timing model against atari800's DLIs (make test-present, docs/runtime.md
"The DLIs").

For every DLI in a reference run's `--trace dli` (tests/dli_trace.py):

1. exact: its steps from the NMI, each instruction at atari800's cycles, run through
   src/runtime/present.cpp's presentTimeDli (built for the host, tests/present_shim.cpp) from the
   scanline and cycle of the NMI's first instruction, with the frame's display-list lines and
   DMACTL and HSCROL as io.log's writes before it leave them: every instruction's scanline and
   first cycle must be atari800's;
2. the A500's: the handler's steps as the translated handler gives them (base cycles, runs
   between the writes, the nominal start kPresentDliX0), run the same way: the share of the
   writes that show on atari800's line (a write by an instruction starting before cycle 28
   shows on its line, else from the next), per handler. Reported; the A500's line is the
   accepted approximation (docs/design.md).

Frames whose display list uses VSCROL are left out and counted: atari800 times the lines after
a VSCROL region otherwise (antic.c's vscrol_off), which the model does not, and the presenter
stops on VSCROL (the love screen's, docs/open-work.md).

usage: dli_timing.py LIB REFDIR [--expect-fail]
Last line "dli: ok (...)" or "dli: FAIL ...".
"""
import collections
import ctypes
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dli_trace as T  # noqa: E402

DRAW = 28


def memory(refdir):
    states = [d for d in sorted(os.listdir(refdir))
              if os.path.isfile(os.path.join(refdir, d, "ram.bin"))]
    if not states:
        raise SystemExit(f"dli: FAIL no state dump in {refdir}")
    return open(os.path.join(refdir, states[-1], "ram.bin"), "rb").read()


class Model:
    def __init__(self, path):
        L = ctypes.CDLL(path)
        L.present_init()
        L.present_time_dli.restype = ctypes.c_char_p
        self.L = L

    def lines(self, ir, fetched):
        a = (ctypes.c_uint8 * 262)(*ir)
        f = (ctypes.c_uint8 * 262)(*fetched)
        d = (ctypes.c_uint8 * 1)()
        self.L.present_walk_lines(a, f, d, 0)

    def time(self, line, x0, steps, dmactl, hscrol):
        n = len(steps)
        buf = (ctypes.c_uint8 * (4 * max(1, n)))(*[b for s in steps for b in s])
        regs = (ctypes.c_uint8 * 2)(dmactl, hscrol)
        lines = (ctypes.c_uint16 * max(1, n))()
        cyc = (ctypes.c_uint8 * max(1, n))()
        why = self.L.present_time_dli(line, x0, buf, n, regs, lines, cyc)
        if why:
            raise SystemExit(f"dli: FAIL the model stopped: {why.decode()}")
        return list(zip(lines[:n], cyc[:n]))


def main():
    argv = sys.argv[1:]
    expect_fail = "--expect-fail" in argv
    pos = [a for a in argv if not a.startswith("--")]
    model = Model(pos[0])
    refdir = pos[1]
    name = os.path.basename(refdir.rstrip("/"))
    mem = memory(refdir)
    frames = T.load(refdir)
    wv, seq = T.writes(refdir)
    dmactl, hscrol, wi = 0x22, 0, 0
    insns = ndli = bad = vscrol = 0
    shown = collections.Counter()
    same = collections.Counter()
    first_bad = None
    for fr in sorted(frames):
        F = frames[fr]
        ir, fetched = F.lines()
        model.lines(ir, fetched)
        skip = any(f[1] & 0x20 and f[1] & 15 >= 2 for f in F.fetches)
        for ins in F.dlis:
            L, x0 = ins[0][2], ins[0][3]
            while wi < len(seq) and seq[wi][:3] < (fr, L, x0):
                a, v = seq[wi][4], seq[wi][5]
                if a == 0xD400:
                    dmactl = v
                elif a == 0xD404:
                    hscrol = v & 15
                wi += 1
            exact, a500, traced = T.steps(mem, ins, wv, fr)
            if skip:
                vscrol += 1
                for s in exact:
                    if s[0] == T.KIND_WRITE and s[1] == 0x40:
                        dmactl = s[2]
                    elif s[0] == T.KIND_WRITE and s[1] == 0x44:
                        hscrol = s[2] & 15
                continue
            got = model.time(L, x0, exact, dmactl, hscrol)
            ndli += 1
            for k, (g, t) in enumerate(zip(got, traced)):
                insns += 1
                if tuple(g) != tuple(t):
                    bad += 1
                    if first_bad is None:
                        first_bad = (f"frame {fr} DLI at line {L}: ${ins[k][1]:04X} at "
                                     f"{g[0]}:{g[1]}, atari800 {t[0]}:{t[1]}")
            # the A500's, against the exact placement of the same writes
            h = T.handler(mem, ins)
            if not ins[-1][0] == 0x40 or h is None:
                continue
            ga = model.time(L, T.X0_A500, a500, dmactl, hscrol)
            ew = [k for k, s in enumerate(exact) if s[0] == T.KIND_WRITE]
            aw = [k for k, s in enumerate(a500) if s[0] == T.KIND_WRITE]
            if len(ew) != len(aw):
                raise SystemExit(f"dli: FAIL frame {fr}: {len(ew)} exact writes, {len(aw)} A500")
            for ke, ka in zip(ew, aw):
                le = traced[ke][0] + (traced[ke][1] >= DRAW)
                la = ga[ka][0] + (ga[ka][1] >= DRAW)
                shown[h] += 1
                same[h] += le == la
            # the writes' DMACTL and HSCROL go on as the frame's
            for s in exact:
                if s[0] == T.KIND_WRITE and s[1] == 0x40:
                    dmactl = s[2]
                elif s[0] == T.KIND_WRITE and s[1] == 0x44:
                    hscrol = s[2] & 15
    tot, ok = sum(shown.values()), sum(same.values())
    per = ", ".join(f"${h:04X} {100 * same[h] / shown[h]:.2f}% of {shown[h]}"
                    for h in sorted(shown))
    print(f"dli: {name}: {ndli} DLIs, {insns} instructions, {bad} placed otherwise than atari800; "
          f"{vscrol} DLIs of frames with VSCROL left out")
    if tot:
        print(f"dli: {name}: the A500's writes on atari800's line: {100 * ok / tot:.2f}% of {tot} "
              f"({per})")
    if first_bad:
        print(f"dli: {name}: {first_bad}")
    if expect_fail:
        print(f"dli: {'ok, the plant differs' if bad else 'FAIL nothing differs'}")
        return 0 if bad else 1
    if bad or not insns:
        print(f"dli: FAIL ({bad} instructions differ of {insns})")
        return 1
    print(f"dli: ok ({ndli} DLIs, {insns} instructions)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
