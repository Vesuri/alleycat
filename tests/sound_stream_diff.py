#!/usr/bin/env python3
"""Volume-only streams (O16) against atari800's POKEY (make test-sound, docs/runtime.md "The
sound").

The model is src/runtime/sound.cpp built for the host (tests/sound_shim.cpp); the oracle is
atari800's mzpokeysnd (tests/pokey_oracle.c), from the canonical state with every register 0.
A run is a sequence of frames on one timeline of machine ticks: each frame's main-code AUDC
writes into or out of volume-only (the ones entries.s's AUDCLATCH records) go to the model
(soundWrite) at the frame's guest time, the timeline plus the frame's offset, which jumps as an
unpaced VBI's does; the frame's end and the next frame's start go to clock.cpp's g_vbiFold and
g_guest; the deferred VBI's writes, at the frame's end, go to the latch, and set g_soundVo where
they move bit 4 (the AUDC entries' handler path); then soundUpdate. The oracle takes
every write at its tick. For each channel volume-only in the frame (written, or volume-only at
its start):

- the voice: the stream shape, windows of 63 ticks at Paula period 125 (soundPeriod(63)),
  AUDxVOL 64, its start the guest time of its first window: the span's start, or the end less
  one NTSC frame (29,868 ticks), or past 512 writes in the frame the newest one dropped;
  floor(span / 63) windows rounded down to even, two at the fewest;
- every sample: round(127 x (2 x sum - 945) / 945), sum the engine's level summed over the
  window's 63 ticks (a write at tick T sets the level of ticks T on); past the frame's end, the
  level at its end;
- a frame without writes on a stream rendered constant keeps its voice (no change), the
  samples the constant level;
- a volume-only value left in the latch by the VBI is a loud stop.

Other modes than volume-only are written only with volume 0 (level 0 in both: the model counts
any other mode's level 0 in a stream, O16).

Runs: the eel shock ($8CD2, the fishbowl: 24 rounds of 256 AUDC1 writes of $1F or $10, at the
loop's 6502 cycles), paced and unpaced; random frames (sparse, dense, past 512 writes, at window
edges, short, past an NTSC frame, offsets anywhere in 32 bits); and the stop.

usage: sound_stream_diff.py LIB ORACLE [--seed S] [--frames N] [--expect-fail]
Last line "sound-stream: ok (...)" or "sound-stream: FAIL ...".
"""
from __future__ import annotations

import argparse
import ctypes
import random
import sys

W = 63
FULL = 15 * W
NTSC = 29868
LOG = 512
PERIOD = 125
MASK = 0xFFFFFFFF


def sample(s, w):
    n = 2 * s - w
    q = (abs(n) * 127 + w // 2) // w
    return -q if n < 0 else q


class Run:
    def __init__(self, lib, orc, ck):
        self.L, self.O, self.ck = lib, orc, ck
        lib.sound_init()
        orc.oracle_reset((ctypes.c_ubyte * 9)(*([0] * 9)))
        self.regs = [0] * 9         # the latch
        self.start = [0] * 4        # each channel's AUDC at the frame's start (the last update's)
        self.pos = 0                # the oracle's tick
        self.t = 0                  # the frame's start on the timeline
        self.off = 0                # the frame's guest-time offset
        self.prev = [None] * 4      # the last voice and samples per channel

    def advance(self, to):
        """the oracle to tick `to`; the level sums over the ticks"""
        out = (ctypes.c_uint * 4)()
        if to > self.pos:
            self.O.oracle_vsums(to - self.pos, out)
            self.pos = to
        return list(out)

    def owrite(self, ch, audc):
        self.O.oracle_write(2 * ch + 1, audc)

    def frame(self, length, writes, vbi=(), next_off=None, label=""):
        """writes: (tick in the frame, channel, AUDC), in order; vbi: (channel, AUDC) at the end"""
        ck = self.ck
        F, E = self.t, self.t + length
        off = self.off
        noff = self.off if next_off is None else next_off
        for dt, ch, audc in writes:
            self.L.sound_write((F + dt + off) & MASK, ch, audc)
            self.regs[2 * ch + 1] = audc
        for ch, audc in vbi:        # the AUDC entries' handler path: g_soundVo where bit 4 moves
            if (audc | self.regs[2 * ch + 1]) & 0x10:
                self.L.sound_handler_vo()
            self.regs[2 * ch + 1] = audc
        self.L.sound_frame((E + off) & MASK, (E + noff) & MASK)
        changed = ctypes.c_ubyte()
        why = self.L.sound_update((ctypes.c_ubyte * 9)(*self.regs), ctypes.byref(changed))
        why = why.decode() if why else None
        # the expectation
        wrote = {ch for _, ch, _ in writes}
        streams = [c for c in range(4) if c in wrote or self.start[c] & 0x10]
        last = list(self.start)
        for _, ch, audc in writes:
            last[ch] = audc
        stop_want = any((self.regs[2 * c + 1] & 0x10) and self.regs[2 * c + 1] != last[c]
                        for c in range(4))
        if stop_want or why:
            if stop_want and why and "volume-only written by" in why:
                ck.count("stops")
            else:
                want = "the interrupt handler stop" if stop_want else "no stop"
                ck.fail(f"{label}: the model {why!r}, want {want}")
            return "stopped"
        a = F
        if len(writes) > LOG:
            a = F + writes[len(writes) - LOG - 1][0]
            ck.count("frames past 512 writes")
        span = E - a
        if span > NTSC:
            a, span = E - NTSC, NTSC
            ck.count("frames past an NTSC frame")
        n = max(2, (max(span, 0) // W) & ~1)
        if span < 2 * W:
            ck.count("short frames")
        # the oracle: the writes before the first window, then the windows
        sums = {c: [] for c in streams}
        k = 0
        while k < len(writes) and F + writes[k][0] <= a:
            self.advance(F + writes[k][0])
            self.owrite(writes[k][1], writes[k][2])
            k += 1
        self.advance(a)
        held = None
        for i in range(n):
            ws, we = a + i * W, a + (i + 1) * W
            acc = [0] * 4
            cur = ws
            while k < len(writes) and F + writes[k][0] < we:
                t = F + writes[k][0]
                if (t - a) % W == 0:
                    ck.count("writes at a window's edge")
                s = self.advance(t)
                acc = [x + y for x, y in zip(acc, s)]
                self.owrite(writes[k][1], writes[k][2])
                cur = t
                k += 1
            if we <= E:
                s = self.advance(we)
                acc = [x + y for x, y in zip(acc, s)]
            else:
                s = self.advance(E)
                acc = [x + y for x, y in zip(acc, s)]
                if held is None:
                    held = [self.O.oracle_level(c) for c in range(4)]
                acc = [x + h * (we - max(cur, E, ws)) for x, h in zip(acc, held)]
            for c in streams:
                sums[c].append(acc[c])
        while k < len(writes):
            self.advance(F + writes[k][0])
            self.owrite(writes[k][1], writes[k][2])
            k += 1
        self.advance(E)
        for ch, audc in vbi:
            self.owrite(ch, audc)
        # the model against it
        for c in streams:
            out = (ctypes.c_uint32 * 9)()
            self.L.sound_voice(c, out)
            v = list(out)
            want = [sample(s, FULL) for s in sums[c]]
            prev = self.prev[c]
            if c not in wrote and prev is not None and prev[2] and set(want) == {prev[1][0]}:
                ck.count("constant frames kept")
                if changed.value & (1 << c):
                    ck.fail(f"{label} channel {c + 1}: a constant stream changed")
                words = v[4]
                got = (ctypes.c_int8 * (2 * words))()
                self.L.sound_samples(c, got)
                if set(got) != {want[0]}:
                    ck.fail(f"{label} channel {c + 1}: the kept samples {sorted(set(got))}, "
                            f"want {want[0]}")
                continue
            ck.count("streams")
            wantv = [9, 1, W, (a + off) & MASK, n // 2, PERIOD, 64]
            if v[:7] != wantv:
                ck.fail(f"{label} channel {c + 1}: the voice {v[:7]}, want {wantv}")
                continue
            got = (ctypes.c_int8 * n)()
            self.L.sound_samples(c, got)
            got = list(got)
            if got != want:
                i = next(j for j in range(n) if got[j] != want[j])
                ck.fail(f"{label} channel {c + 1}: sample {i} of {n} {got[i]}, want {want[i]} "
                        f"(window at {a + i * W}, the frame {F}-{E})")
                continue
            ck.count("samples", n)
            inside = any(ch == c and a < F + dt < a + n * W for dt, ch, _ in writes)
            self.prev[c] = (v, got, not inside)
        for c in range(4):
            if c not in streams:
                self.prev[c] = None
        self.start = [self.regs[2 * c + 1] for c in range(4)]
        self.t, self.off = E, noff
        ck.count("frames")
        return None


class Check:
    def __init__(self, expect_fail):
        self.counts = {}
        self.fails = []
        self.expect_fail = expect_fail

    def count(self, k, n=1):
        self.counts[k] = self.counts.get(k, 0) + n

    def fail(self, text):
        self.fails.append(text)
        if self.expect_fail:
            raise StopIteration

    def done(self):
        return self.expect_fail and self.fails


def shock(run, rng, paced):
    """the eel shock's AUDC1 writes at the loop's 6502 cycles ($8D16-$8D52): 95 a sample when X
    is $1F (BCC taken), 96 when $10; the round's end 34 more"""
    times, t = [], 0
    d65, d66 = 0, 0
    for _ in range(24):
        for _ in range(256):
            d66 = (d66 + 1) & 0xFF
            hi = (d66 & 0x3F) < d65
            t += 21 + (0 if hi else 1)
            times.append((t, 0x1F if hi else 0x10))
            t += 74
        d65 = (d65 + 12) & 0x1F
        t += 34
    # frames: paced NTSC frames, or the 68000's own speed with the VBI at real time
    i, label = 0, "shock " + ("paced" if paced else "unpaced")
    pre = rng.randrange(0, NTSC)
    run.frame(pre, [], label=label)
    base = run.t
    while i < len(times):
        length = NTSC if paced else rng.randrange(8000, 90000)
        ws = []
        while i < len(times) and times[i][0] + base - run.t < length:
            ws.append((times[i][0] + base - run.t, 0, times[i][1]))
            i += 1
        if run.frame(length, ws, next_off=None if paced else rng.getrandbits(32),
                     label=label) == "stopped":
            return
        if run.ck.done():
            return
    for _ in range(4):          # the level left, constant
        run.frame(NTSC, [], label=label)
    run.frame(NTSC, [], vbi=[(0, 0xA0)], label=label)      # the VBI's sound takes AUDC1 back
    run.frame(NTSC, [], label=label)


def random_run(run, rng, frames):
    cur = [0] * 4
    for f in range(frames):
        kind = rng.random()
        length = (NTSC if kind < 0.4 else rng.randrange(0, 2 * W + 2) if kind < 0.5 else
                  rng.randrange(NTSC + 1, 4 * NTSC) if kind < 0.6 else rng.randrange(2000, NTSC))
        density = rng.choice((0, 0, 3, 30, 300, 1500))
        chans = rng.sample(range(4), rng.randrange(1, 5))
        ticks = sorted(rng.randrange(length) for _ in range(min(density, length)))
        if ticks and rng.random() < 0.5:          # some at the windows' edges
            ticks = sorted(set(ticks) | {max(0, length - NTSC) + W * rng.randrange(6),
                                         0, max(0, length - 1)} & set(range(length)))
        ws = []
        for t in ticks:
            ch = rng.choice(chans)
            if cur[ch] & 0x10:
                audc = rng.choice((0x10 | rng.randrange(16), 0x10 | rng.randrange(16), 0x00, 0xA0))
            else:
                audc = 0x10 | rng.randrange(16)
            ws.append((t, ch, audc))
            cur[ch] = audc
        vbi = []
        if rng.random() < 0.1:
            ch = rng.randrange(4)
            vbi = [(ch, 0xA0)]
            cur[ch] = 0xA0
        off = rng.getrandbits(32) if rng.random() < 0.3 else None
        if run.frame(length, ws, vbi=vbi, next_off=off, label=f"random frame {f}") == "stopped":
            return
        if run.ck.done():
            return


def stop_run(run):
    run.frame(NTSC, [(100, 1, 0x1F)], label="stop")
    run.frame(NTSC, [], vbi=[(2, 0x15)], label="stop")     # the VBI's volume-only: a stop


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("lib")
    ap.add_argument("oracle")
    ap.add_argument("--seed", type=int, default=16)
    ap.add_argument("--frames", type=int, default=400)
    ap.add_argument("--expect-fail", action="store_true")
    a = ap.parse_args(argv)
    lib = ctypes.CDLL(a.lib)
    lib.sound_update.restype = ctypes.c_char_p
    lib.sound_write.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_int]
    lib.sound_frame.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    lib.sound_handler_vo.argtypes = []
    orc = ctypes.CDLL(a.oracle)
    rng = random.Random(a.seed)
    ck = Check(a.expect_fail)
    try:
        shock(Run(lib, orc, ck), rng, True)
        shock(Run(lib, orc, ck), rng, False)
        random_run(Run(lib, orc, ck), rng, a.frames)
        stop_run(Run(lib, orc, ck))
    except StopIteration:
        pass
    summary = ", ".join(f"{v} {k}" for k, v in sorted(ck.counts.items()))
    for f in ck.fails[:8]:
        print(f"sound-stream: {f}")
    if a.expect_fail:
        print(f"sound-stream: {'ok, the plant fails' if ck.fails else 'FAIL nothing differs'} "
              f"({summary})")
        return 0 if ck.fails else 1
    need = ("frames past 512 writes", "frames past an NTSC frame", "short frames",
            "writes at a window's edge", "constant frames kept", "stops", "streams")
    short = [k for k in need if ck.counts.get(k, 0) < 1]
    if ck.fails or short:
        print(f"sound-stream: FAIL {len(ck.fails)} differ{'; none of: ' + ', '.join(short) if short else ''}"
              f" ({summary})")
        return 1
    print(f"sound-stream: ok ({summary})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
