#!/usr/bin/env python3
"""The sound model against atari800's POKEY (make test-sound, docs/runtime.md "The sound").

The model is src/runtime/sound.cpp built for the host (tests/sound_shim.cpp); the oracle is
atari800's mzpokeysnd itself (tests/pokey_oracle.c), from the canonical state: POKEY reset, the
nine registers written, STIMER at tick 0. For a register state and each audible channel:

- the window: the channel's divider as the engine counts it, with a high-pass filter the
  greatest common divisor of it and its clock's, times the fewest m that make it 63 ticks or
  more (Paula's fastest period is 124); the period round(window x 3546895 / 1789772.5);
- an exact shape (a pure tone, poly4, poly5, both, a loop of windows): every sample, from the
  shape's first window on, over three rounds of the loop, is round(127 x (2s - W) / W) with s
  the ticks of the window the engine's level is not 0; and the engine's own state (the
  channel's counter, its filter's clock's, the polys it reads and its flip-flops) is equal at
  the loop's first window and one loop later: the loop is the engine's, forever. The volume:
  AUDxVOL round(vol x 64 / 15), a pure tone's baked into its samples at AUDxVOL 64;
- a filtered noise channel (a window of the exact sequence): every sample of the window;
- noise (O12, statistical): the noise table, or the gated table of the divider mod 31 (the
  engine's gate holds the output where the table holds it, at every event of its round); the
  volume scaled by 1/sqrt(m); and the in-band power, the five octaves below Paula's rate / 3.5,
  within TOLERANCE dB of the engine's (the engine's level box-averaged, the table played at the
  period, each long enough that the band's width x time is BANDWIDTH_TIME; Welch's average of
  Hann segments). One number, not a spectrum: the tables are one realisation each, 8,192 and
  2,046 samples, whose single octaves hold too few degrees of freedom to match within a dB.

Modes:
  sweep: every AUDF of each distortion on each channel at 64 kHz, 15 kHz and (channels 1 and 3)
    1.79 MHz; filtered channels on each clock against a set of clock dividers. The model's stops
    are counted, not failed (states the game never makes).
  streams REC...: every distinct state of atari800's POKEY recorder streams (refrun --trace
    pokey); a stop fails.

The states are checked in parallel, in contiguous chunks (--jobs=N, at most 12 by default); a
plant (--expect-fail) stops each chunk at its first failing channel.

usage: sound_diff.py LIB ORACLE (sweep | streams REC...) [--expect-fail] [--jobs=N]
Last line "sound: ok (...)" or "sound: FAIL ...".
"""
import ctypes
import math
from fractions import Fraction
import os
import sys

import numpy as np

TOLERANCE = 1.5
BEAT_TOLERANCE = 3.0     # dB: the game's worst is 2.46 (docs/runtime.md, "The sound")
SILENT = 1e-9           # both powers below: silent alike (a level 1 square's is about 0.25)
BANDWIDTH_TIME = 4096    # the band's width x duration (Hz x s): its estimate's degrees of freedom
PAULA = 3546895.0
POKEY = 1789772.5
SHAPES = ["silent", "pure", "poly4", "poly5", "poly45", "loop", "beat", "noise", "gated"]
FIXED_START = {"pure": 1, "poly4": 1, "poly5": 32, "poly45": 32, "gated": 32}
BEAT = 128              # a rendered loop's windows at most (O13)
BEAT_TRIES = 256        # the multiples of the slower train a beat loop's search tries
BEAT_SPAN = 4           # ... within BEAT_SPAN x BEAT windows
LOOP = 2048
GATED = 66 * 31


def kind(audc):
    if audc & 0x80:
        return "pure" if audc & 0x20 else "p4" if audc & 0x40 else "p17"
    return "p5" if audc & 0x20 else "p4p5" if audc & 0x40 else "p17p5"


def volume(v):
    return int(math.floor(v * 64 / 15 + 0.5))


def inv_sqrt(m):
    return int(math.floor(256 / math.sqrt(m) + 0.5))


def sample(s, w):
    n = 2 * s - w
    q = (abs(n) * 127 + w // 2) // w
    return -q if n < 0 else q


class Oracle:
    def __init__(self, path):
        L = ctypes.CDLL(path)
        self.L = L

    def reset(self, regs):
        self.L.oracle_reset((ctypes.c_ubyte * 9)(*regs))

    def windows(self, ch, w, n):
        out = (ctypes.c_uint * n)()
        self.L.oracle_windows(ch, w, n, out)
        return np.frombuffer(out, dtype=np.uint32).astype(np.int64)

    def grid(self, ch, t, n, count):
        out = (ctypes.c_uint * count)()
        self.L.oracle_grid(ch, t, n, count, out)
        return np.frombuffer(out, dtype=np.uint32).astype(np.int64)

    def gates(self, ch, d, n):
        out = (ctypes.c_ubyte * n)()
        self.L.oracle_gates(ch, d, n, out)
        return np.frombuffer(out, dtype=np.uint8)

    def divstart(self, ch):
        return self.L.oracle_divstart(ch)

    def state(self):
        out = (ctypes.c_int * 20)()
        self.L.oracle_state(out)
        return list(out)

    def levels(self, ch, step, n):
        out = (ctypes.c_ubyte * n)()
        self.L.oracle_levels(ch, step, n, out)
        return np.frombuffer(out, dtype=np.uint8).astype(np.float64)


class Model:
    def __init__(self, path):
        L = ctypes.CDLL(path)
        L.sound_update.restype = ctypes.c_char_p
        L.sound_init()
        self.L = L

    def update(self, regs):
        changed = ctypes.c_ubyte()
        why = self.L.sound_update((ctypes.c_ubyte * 9)(*regs), ctypes.byref(changed))
        return why.decode() if why else None

    def voice(self, c):
        out = (ctypes.c_uint32 * 9)()
        self.L.sound_voice(c, out)
        v = dict(zip(["shape", "m", "window", "start", "words", "period", "volume", "chip", "ticks"],
                     out))
        v["shape"] = SHAPES[v["shape"]]
        return v

    def samples(self, c, words):
        out = (ctypes.c_int8 * (2 * words))()
        self.L.sound_samples(c, out)
        return np.frombuffer(out, dtype=np.int8).astype(np.int64)


def relevant(state, c, k, hp):
    """the engine's state that channel c's output depends on (pokey_oracle.c's oracle_state)"""
    t = {0: (8, 9, 10), 1: (11, 12, 13), 2: (14, 15, None), 3: (16, 17, None)}[c]
    if hp and k == "pure":      # the parity of the own events since the clock's last
        return [state[c], state[c + 2], state[t[1]] ^ state[t[2]]]
    r = [state[c], state[t[1]]]
    if hp:
        r += [state[c + 2], state[t[2]]]
    if k in ("p4", "p4p5"):
        r.append(state[4])
    if k in ("p5", "p4p5", "p17p5"):
        r += [state[5], state[t[0]]]
    return r


def band_db(x, rate, top):
    """the power of x sampled at `rate` (mean removed) from top / 32 to top, the five
    octaves below it: Welch's average of Hann segments with 16 bins at least in the band"""
    seg = 1 << max(6, math.ceil(math.log2(16 * rate / top)))
    x = x - x.mean()
    win = np.hanning(seg)
    spec = np.zeros(seg // 2 + 1)
    for i in range(len(x) // seg):
        spec += np.abs(np.fft.rfft(x[i * seg:(i + 1) * seg] * win)) ** 2
    f = np.fft.rfftfreq(seg, 1 / rate)
    sel = (f >= top / 32) & (f < top)
    return spec[sel].sum() / len(x)


class Checker:
    def __init__(self, model, oracle):
        self.model = model
        self.oracle = oracle
        self.counts = {}
        self.failures = []
        self.stops = {}
        self.worst_db = 0.0
        self.worst_beat_db = 0.0
        self.worst_splice = 0.0
        self.beat_dbs = []
        self.beat_enforced = True       # the streams': the sweep counts them (beat_over)
        self.beat_over = 0

    def fail(self, regs, c, text):
        if len(self.failures) < 12:
            self.failures.append(f"state {bytes(regs).hex()} channel {c + 1}: {text}")
        else:
            self.failures.append(None)

    def check(self, regs, stops_fail):
        why = self.model.update(regs)
        if why:
            self.stops[why] = self.stops.get(why, 0) + 1
            if stops_fail:
                self.fail(regs, -1, f"the model stopped: {why}")
            return
        ctl = regs[8]
        for c in range(4):
            audc = regs[2 * c + 1]
            vol = audc & 15
            v = self.model.voice(c)
            if not vol:
                if v["volume"] != 0:
                    self.fail(regs, c, f"volume {v['volume']} at AUDC volume 0")
                continue
            self.channel(regs, c, kind(audc), vol, v)

    def channel(self, regs, c, k, vol, v):
        ctl = regs[8]
        hp = (c == 0 and ctl & 4) or (c == 1 and ctl & 2)
        o = self.oracle
        o.reset(regs)
        d = o.divstart(c)
        g = math.gcd(d, o.divstart(c + 2)) if hp else d
        w = g * max(1, -(-63 // g))
        m = w // g
        shape = v["shape"]
        self.counts[shape] = self.counts.get(shape, 0) + 1
        if (v["window"], v["m"]) != (w, m):
            return self.fail(regs, c, f"{shape}: window {v['window']} (m {v['m']}), want {w} (m {m})")
        if shape != "beat" and v["period"] != int(math.floor(w * PAULA / POKEY + 0.5)):
            return self.fail(regs, c, f"{shape}: period {v['period']} for {w} ticks")
        want_shape = {"p17": "noise", "p17p5": "gated"}.get(k) if not hp else None
        exact = None
        if want_shape is None:
            if hp or m > 1:
                exact = None if k in ("p17", "p17p5") else exact_ticks(k, d, o.divstart(c + 2), w, hp)
                want_shape = "loop" if exact and exact // w <= BEAT else "beat"
            else:
                want_shape = {"pure": "pure", "p4": "poly4", "p5": "poly5", "p4p5": "poly45"}[k]
        if shape != want_shape:
            return self.fail(regs, c, f"shape {shape}, want {want_shape}")
        if shape in FIXED_START and v["start"] != FIXED_START[shape]:
            return self.fail(regs, c, f"{shape}: start {v['start']}, want {FIXED_START[shape]}")
        if shape == "loop" and hp and k == "pure" and v["start"] != 0:
            return self.fail(regs, c, f"loop: start {v['start']}, want 0 (no settling)")
        s = self.model.samples(c, v["words"])
        n = len(s)
        if shape in ("noise", "gated"):
            return self.statistical(regs, c, k, vol, v, s, d, w, m)
        if shape == "beat":
            return self.beat(regs, c, k, vol, v, s, d, o.divstart(c + 2), w)
        # the volume
        if shape == "pure":
            amp = 127 if volume(vol) >= 64 else 2 * volume(vol)
            if v["volume"] != 64 or set(np.abs(s)) != {amp}:
                return self.fail(regs, c, f"pure: AUDxVOL {v['volume']}, samples {list(s)}, "
                                          f"want 64 and +-{amp}")
            s = np.sign(s) * 127
        elif v["volume"] != volume(vol):
            return self.fail(regs, c, f"{shape}: AUDxVOL {v['volume']}, want {volume(vol)}")
        start = v["start"]
        rounds = 3
        o.reset(regs)
        sums = o.windows(c, w, start + rounds * n)
        want = np.array([sample(int(x), w) for x in sums[start:]])
        got = np.tile(s, rounds)
        bad = np.nonzero(want != got)[0]
        if len(bad):
            i = int(bad[0])
            return self.fail(regs, c, f"{shape}: sample {i} of {n} (window {start + i}) is "
                                      f"{got[i]}, atari800's {want[i]} (W {w})")
        if True:
            o.reset(regs)
            o.windows(c, w, start)
            a = relevant(o.state(), c, k, hp)
            o.windows(c, w, n)
            b = relevant(o.state(), c, k, hp)
            if a != b:
                return self.fail(regs, c, f"{shape}: the engine's state after {n} windows from "
                                          f"window {start} is not the same: {a} {b}")

    def statistical(self, regs, c, k, vol, v, s, d, w, m):
        o = self.oracle
        want_vol = (volume(vol) * inv_sqrt(m) + 128) >> 8 if v["shape"] == "noise" else volume(vol)
        if v["volume"] != want_vol:
            return self.fail(regs, c, f"{v['shape']}: AUDxVOL {v['volume']}, want {want_vol}")
        if v["shape"] == "gated":
            if v["chip"] != 0x60000 + (d % 31) * GATED:
                return self.fail(regs, c, f"gated: table at ${v['chip']:X}, want stride {d % 31}")
            o.reset(regs)
            gates = o.gates(c, d, v["start"] + len(s))
            # event e obeys the gate event e - 1 latched, gates[e - 2]: sample i is event
            # start + i (sample 0 follows the table's last, a splice the loop makes, not an event)
            for i in range(1, len(s)):
                if not gates[v["start"] + i - 2] and s[i] != s[i - 1]:
                    return self.fail(regs, c, f"gated: sample {i} changes where atari800's gate "
                                              f"holds")
        # the in-band power: the engine's level averaged over windows of `step` ticks (a box
        # filter, no aliasing) against the table played at the period, in the five octaves below
        # Paula's rate / 3.5, for long enough that the band's width x time is BANDWIDTH_TIME
        # from the 32nd event, as the tables: not the start, whose level is 0 to the first event
        diff, top = self.power(regs, c, v, s, 32 * d, w, vol)
        if diff is None:
            return
        self.worst_db = max(self.worst_db, abs(diff))
        if abs(diff) > TOLERANCE:
            return self.fail(regs, c, f"{v['shape']}: the power of {top / 32:.0f}-{top:.0f} Hz "
                                      f"at {diff:+.2f} dB of atari800's (W {w}, m {m})")

    def power(self, regs, c, v, s, skip, w, vol):
        """the in-band power of the samples s played at the voice's period against the engine's
        level from tick `skip` on, in dB, and the band's top; None for both silent"""
        o = self.oracle
        step = max(1, w // 8)
        top = PAULA / v["period"] / 3.5
        n = int(max(1.0, BANDWIDTH_TIME / top) * POKEY / step)
        o.reset(regs)
        while skip > 0:
            o.windows(c, min(skip, 1 << 24), 1)
            skip -= 1 << 24
        x = o.windows(c, step, n) / step * vol
        rate = POKEY / step
        t = np.arange(n) / rate
        idx = (t * PAULA / v["period"]).astype(np.int64) % len(s)
        y = s[idx] / 127.0 * v["volume"] / 64.0 * 7.5
        px, py = band_db(x, rate, top), band_db(y, rate, top)
        if px < SILENT and py < SILENT:
            return None, top
        return 10 * math.log10((py + 1e-30) / (px + 1e-30)), top

    def beat(self, regs, c, k, vol, v, s, d, dc, w):
        """a beat loop (O13): its ticks and windows the search's, its period, every window of the
        head exact, how far atari800's level after the loop's ticks is from its start (the
        splice), and the in-band power"""
        o = self.oracle
        t, n, slip, t0 = beat_ticks(d, dc, w, 0 if k == "pure" else 1 if k in ("p17", "p17p5") else
                                     (15 // math.gcd(15, d % 15) if k in ("p4", "p4p5") else 1) *
                                     (31 // math.gcd(31, d % 31) if k in ("p5", "p4p5") else 1))
        if (v["ticks"], 2 * v["words"], v["start"]) != (t, n, t0):
            return self.fail(regs, c, f"beat: {v['ticks']} ticks in {2 * v['words']} windows from "
                                      f"{v['start']}, want {t} in {n} from {t0} (W {w}, d {d}, "
                                      f"clock {dc})")
        exact = t * PAULA / POKEY / n
        if abs(v["period"] - exact) > 0.5 + 1e-9:
            return self.fail(regs, c, f"beat: period {v['period']}, want {exact:.3f}")
        if v["volume"] != volume(vol):
            return self.fail(regs, c, f"beat: AUDxVOL {v['volume']}, want {volume(vol)}")
        o.reset(regs)
        o.windows(c, t0, 1)
        lv = o.windows(c, 1, 2 * t)
        cum = np.concatenate(([0], np.cumsum(lv[:t])))
        edges = [i * t // n for i in range(n + 1)]
        want = np.array([sample(int(cum[edges[i + 1]] - cum[edges[i]]), edges[i + 1] - edges[i])
                         for i in range(n)])
        bad = np.nonzero(want != s)[0]
        if len(bad):
            i = int(bad[0])
            return self.fail(regs, c, f"beat: window {i} of {n} is {s[i]}, atari800's {want[i]} "
                                      f"(T {t})")
        # the splice: the ticks where atari800's level after T differs from the loop's start
        self.worst_splice = max(self.worst_splice, float(np.mean(lv[:t] != lv[t:])))
        # the in-band power against atari800's level on the loop's own grid, continued past it:
        # both sampled alike, only the splice differs
        top = PAULA / v["period"] / 3.5
        count = int(max(1.0, BANDWIDTH_TIME / top) * PAULA / v["period"])
        count -= count % n
        o.reset(regs)
        o.windows(c, t0, 1)
        sums = o.grid(c, t, n, count)
        widths = np.array([(i + 1) * t // n - i * t // n for i in range(n)])
        ws = np.tile(widths, count // n)
        x = np.round(127 * (2 * sums - ws) / ws)
        y = np.tile(s, count // n).astype(np.float64)
        rate = PAULA / v["period"]
        px, py = band_db(x, rate, top), band_db(y, rate, top)
        if px < SILENT and py < SILENT:
            return
        diff = 10 * math.log10((py + 1e-30) / (px + 1e-30))
        self.worst_beat_db = max(self.worst_beat_db, abs(diff))
        self.beat_dbs.append(diff)
        if abs(diff) > BEAT_TOLERANCE and not self.beat_enforced:
            self.beat_over += 1
            return
        if abs(diff) > BEAT_TOLERANCE:
            return self.fail(regs, c, f"beat: the power of {top / 32:.0f}-{top:.0f} Hz at "
                                      f"{diff:+.2f} dB of atari800's (T {t}, N {n}, W {w}, slip "
                                      f"{slip})")


def exact_ticks(k, d, dc, w, hp):
    """the ticks after which channel's windows repeat exactly (O13's loops)"""
    if hp and k == "pure":
        p = math.lcm(d, dc)
    else:
        q4 = 15 // math.gcd(15, d % 15) if k in ("p4", "p4p5") else 1
        q5 = 31 // math.gcd(31, d % 31) if k in ("p5", "p4p5", "p17p5") else 1
        p = d * q4 * q5
        if hp:
            p = math.lcm(p, dc)
    return math.lcm(p, w)


def beat_ticks(d, dc, w, round_):
    """a beat loop's ticks, windows, slip and start (O13). A tone's: of the multiples of the slower
    train from 2 W on, within BEAT_SPAN x BEAT windows of W and BEAT_TRIES tries, the one whose
    distance to a multiple of the faster is least, then whose windows are narrowest, the first on
    a tie; its windows as many as fit at W or wider, even, BEAT at most; its start, of the slower
    train's first BEAT_TRIES events, the first whose distance past the faster's last is nearest
    half the faster's divider. Noise's and the poly distortions' (round_ their poly round in
    events, 1 for noise): the round's ticks, within BEAT to BEAT_SPAN x BEAT windows of W, from the
    32nd event."""
    if round_:
        t = min(max(BEAT * w, round_ * d), BEAT_SPAN * BEAT * w)
        return t, min(BEAT, t // w) & ~1, 0, 32 * d
    slow, fast = max(d, dc), min(d, dc)
    t = slow
    while t < 2 * w:
        t += slow
    best = None
    for _ in range(BEAT_TRIES):
        if t > BEAT_SPAN * BEAT * w:
            break
        e = t % fast
        sl = min(e, fast - e)
        n = min(BEAT, t // w) & ~1
        if best is None or (sl, Fraction(t, n)) < (best[2], Fraction(best[0], best[1])):
            best = (t, n, sl)
            if sl == 0 and t == n * w:
                break
        t += slow
    # the start: the first nearest, stopping within half the grid (the nearest a phase comes)
    g2 = math.gcd(slow, fast) // 2
    t0, dist = None, None
    for j in range(1, BEAT_TRIES + 1):
        e = abs((j * slow) % fast - fast // 2)
        if dist is None or e < dist:
            t0, dist = j * slow, e
            if e <= g2:
                break
    return best + (t0,)


def sweep_states():
    """every AUDF of each distortion on each channel and clock; filtered channels"""
    for audc in (0xA0, 0xC0, 0x20, 0x40, 0x80, 0x00):
        for c in range(4):
            for ctl in (0x00, 0x01, 0x40 if c == 0 else 0x20 if c == 2 else None):
                if ctl is None:
                    continue
                for f in range(256):
                    regs = [0] * 9
                    regs[8] = ctl
                    regs[2 * c] = f
                    regs[2 * c + 1] = audc | 0x0A
                    yield regs
    for audc in (0xA0, 0xC0, 0x20, 0x40):
        for c in (0, 1):
            for ctl in (0x00, 0x01, 0x40, 0x41, 0x60, 0x20):
                if c == 1 and ctl & 0x40:
                    continue
                ctl |= 4 if c == 0 else 2
                for f in range(0, 256, 3):
                    for fc in (0, 1, 2, 7, 12, 31, 100, 255):
                        regs = [0] * 9
                        regs[8] = ctl
                        regs[2 * c] = f
                        regs[2 * c + 1] = audc | 0x08
                        regs[2 * (c + 2)] = fc
                        yield regs


def stream_states(paths):
    seen = set()
    order = []
    for p in paths:
        raw = open(p, "rb").read()
        for i in range(0, len(raw) - 8, 9):
            st = raw[i:i + 9]
            if st not in seen:
                seen.add(st)
                order.append(list(st))
    return order


def run_chunk(job):
    """one worker: the states of a chunk on a fresh model and oracle; the checker's tallies"""
    model_path, oracle_path, mode, states, expect_fail = job
    ch = Checker(Model(model_path), Oracle(oracle_path))
    stops_fail = mode != "sweep"
    ch.beat_enforced = mode != "sweep"
    for regs in states:
        ch.check(regs, stops_fail)
        if len(ch.failures) > 12 or (expect_fail and ch.failures):
            break
    return (ch.counts, ch.stops, ch.failures, ch.worst_db, ch.worst_beat_db, ch.worst_splice,
            ch.beat_dbs, ch.beat_over)


def main():
    argv = sys.argv[1:]
    expect_fail = "--expect-fail" in argv
    jobs = int(next((a.split("=", 1)[1] for a in argv if a.startswith("--jobs=")),
                    min(12, os.cpu_count() or 1)))
    pos = [a for a in argv if not a.startswith("--")]
    mode = pos[2]
    states = list(sweep_states()) if mode == "sweep" else stream_states(pos[3:])
    # the states in contiguous chunks, one per worker; each state is checked from the registers
    # alone, so a chunk's model starts fresh
    k = max(1, min(jobs, len(states)))
    chunks = [states[i * len(states) // k:(i + 1) * len(states) // k] for i in range(k)]
    work = [(pos[0], pos[1], mode, c, expect_fail) for c in chunks]
    if k == 1:
        parts = [run_chunk(work[0])]
    else:
        import multiprocessing
        with multiprocessing.get_context("spawn").Pool(k) as pool:
            parts = pool.map(run_chunk, work)
    ch = Checker(None, None)
    for counts, stops, failures, wdb, wbdb, wsp, bdbs, bover in parts:
        for key, v in counts.items():
            ch.counts[key] = ch.counts.get(key, 0) + v
        for key, v in stops.items():
            ch.stops[key] = ch.stops.get(key, 0) + v
        ch.failures += failures
        ch.worst_db = max(ch.worst_db, wdb)
        ch.worst_beat_db = max(ch.worst_beat_db, wbdb)
        ch.worst_splice = max(ch.worst_splice, wsp)
        ch.beat_dbs += bdbs
        ch.beat_over += bover
    counts = ", ".join(f"{k} {n}" for k, n in sorted(ch.counts.items()))
    stops = "; ".join(f"{n} {w}" for w, n in sorted(ch.stops.items()))
    print(f"sound: {mode}: {len(states)} states; channels {counts}; noise power within "
          f"{ch.worst_db:.2f} dB; beat loops' power within {ch.worst_beat_db:.2f} dB, their "
          f"splices at most {100 * ch.worst_splice:.1f}% of the ticks"
          f"{'; stops: ' + stops if stops else ''}")
    if ch.beat_dbs:
        b = np.abs(np.array(ch.beat_dbs))
        print(f"sound: beat loops' power: {len(b)}, median {np.median(b):.2f} dB, 90% "
              f"{np.percentile(b, 90):.2f}, 99% {np.percentile(b, 99):.2f}, max {b.max():.2f}"
              f"{f'; {ch.beat_over} beyond {BEAT_TOLERANCE} dB (counted)' if ch.beat_over else ''}")
    for f in ch.failures:
        if f:
            print(f"sound: {f}")
    if expect_fail:
        print(f"sound: {'ok, the plant differs' if ch.failures else 'FAIL nothing differs'}")
        return 0 if ch.failures else 1
    if ch.failures:
        print(f"sound: FAIL ({len(ch.failures)} channels differ)")
        return 1
    print(f"sound: ok ({mode}, {len(states)} states)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
