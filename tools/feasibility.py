#!/usr/bin/env python3
"""The feasibility checkpoint (docs/design.md, "Feasibility"): the 68000 cycles the port needs
per second at the pass rate (O6: an NTSC frame's passes each 50 Hz frame), against the A500's.

usage: feasibility.py BUDGETDIR CYCLES [--clock CAPDIR] [--runtime SCREEN=PROFILE ...]

BUDGETDIR is `make budget`'s output (tools/budget.sh): per NTSC tape, the game phase's profile
(per screen, class and address of game code, the instructions run and the branches taken) and
its frames. CYCLES is build/gen/cycles.csv (`make gen`): per guest instruction, the static
68000 cycles of its lowering, not taken and taken, also rounded up to the Chip bus's 4-cycle
grid, and its runtime calls with the entries they call.

Per tape and screen (alley, room, title, and the frames without a main loop):
- translated main code: the busy class, sum of count x cost (taken branches at their taken
  cost). O6 runs an NTSC frame's passes each 50 Hz frame, so it is needed 50 times a second.
  Idle code (wait and delay) is left out: O6 replaces the delay loops by the runtime's wait,
  and a wait loop spins until an interrupt either way;
- translated interrupt code: the VBI, DLI and IRQ classes, per Atari frame. The Amiga runs the
  VBI and the DLIs of one frame per 50 Hz frame (O6);
- the runtime: the unit costs of RUNTIME (INFERRED: the runtime is not written yet) times
  MEASURED counts: runtime calls (count x the row's runtime calls), interrupts delivered,
  the OS ROM's instructions, display granules stored per kind;
- the load: the sum per second over the A500's 7,093,790 cycles (141,876 per 50 Hz frame;
  with at most four lores bitplanes the display DMA takes no 68000 cycles, AmigaXDev's
  amiga-hardware.md, "The Chip bus"). Under 100% the screen runs at the pass rate;
  over it, the passes run at 100 / load of it.
Every profiled address must have a cycles row of the game image, and taken counts only at
branches; otherwise exit 1.

--clock CAPDIR reports the guest clock (docs/translator-design.md T16, translator/clock.py),
whose leas the cycles rows already count (their `clock` column): per screen its share of the
A500, K (the screen's NTSC machine cycles per cycle the clock counts, main code of every
class, the image's instructions decoded from the map's captures in CAPDIR) as the runtime's
pacing takes it, and the static count's error against the busy cycles atari800 charged, with
and without the taken branches' cycle. The per-frame percentiles are INFERRED: each frame's
work instructions times its screen's mean cycles per instruction.

--runtime SCREEN=PROFILE (repeatable) weighs the screen with the runtime MEASURED on the A500
(tools/a500_profile.py, `make profile`) in place of the INFERRED items:
- per field, the profile's cycles on every surface but main code, the guest's VBI and the
  waits, less the bodies of main code's runtime calls; and the translated VBI and IRQ code by
  its static cost. The DLIs' translated code and the interrupts' runtime calls are in the
  profile's surfaces (the DLIs replayed or evaluated, the calls under the delivery);
- per pass, main code's static cycles and its runtime calls, each call (the reference's count
  per pass, by the entry its row names) at its entry's MEASURED cost a call from main code in
  the profile (tools/a500_profile.py main_calls, without the work under it that is the
  frame's: the delivery's service, the collision walk, the DLIs' evaluation), else at the
  INFERRED 60. In the alley, keep and PM entries can be on either side of a generated
  address check, so use the profile's calls per completed pass for them and the pacing entries.
The runtime's cycles a field are fixed, so main code gets what they and the interrupts leave:
the pass rate is the budget over the cycles a pass, at most 100%.
"""
import collections
import csv
import os
import statistics
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import budget  # noqa: E402
import a500_profile  # noqa: E402

AMIGA = 7093790              # PAL A500 68000 clock
AMIGA_HZ = 50
GUEST_HZ = AMIGA_HZ          # O6: an NTSC frame's passes (29,868 machine cycles) each 50 Hz frame
FRAME = AMIGA // AMIGA_HZ    # 141,876 cycles
MAIN = ('busy',)
INTR = ('vbi', 'dli', 'irq')
SCREENS = ('alley', 'room', 'title', 'fishbowl', 'waiting', 'other')
BRANCHES = {'BPL', 'BMI', 'BVC', 'BVS', 'BCC', 'BCS', 'BNE', 'BEQ'}

# The runtime's unit costs in 68000 cycles, INFERRED (docs/design.md, "Feasibility"): the
# runtime is items 16-22. (name, unit, cycles, reason)
RUNTIME = (
    ('call', 'runtime call', 60,
     'a chip-register or OS entry: its body and rts (the jsr is in the static cost)'),
    ('delivery', 'interrupt', 400,
     'exception 44, movem.l save and restore of 15 registers 260, rte 20, INTREQ and dispatch'),
    ('os', 'OS ROM instruction', None,
     'the OS VBI and keyboard services natively, at the mean cost of a translated instruction'),
    ('display', 'frame', 5000,
     'walk the display list, rebuild the changed copper moves'),
    ('screen', 'screen granule', 4500,
     '8 character cells of mode 4: 8 glyph rows each, a word table look-up to 2 planes'),
    ('charset', 'charset granule', 3200,
     'one glyph re-converted (8 rows) and an assumed 5 cells that show it redrawn'),
    ('pm', 'PM granule', 320,
     '8 player bytes to sprite words through the bit-doubling table'),
    ('fixed', 'frame', 4000,
     'collisions between HITCLR and the read 3,000, Paula and input 1,000'),
)


class CostError(Exception):
    pass


def load_cycles(path):
    """address -> the cost row: the game image's, else the boot image's (the mover's last
    pass runs in the frame of the game-entry split, which counts as the game phase)."""
    rows = {'game': {}, 'boot': {}}
    with open(path, newline='') as f:
        for r in csv.DictReader(f):
            a = int(r['address'][1:], 16)
            if 'entries' not in r:
                raise CostError('%s: no entries column (run make gen)' % path)
            v = (int(r['cycles']), int(r['taken']), int(r['cycles_bus']), int(r['taken_bus']),
                 int(r['runtime_calls']), r['instruction'], tuple(r['entries'].split()))
            img = rows[r['image']]
            # a depth-2 copy (T10) has a second row: count the dearer
            if a not in img or v[:4] > img[a][:4]:
                img[a] = v
    if not rows['game']:
        raise CostError('%s: no game rows' % path)
    out = dict(rows['boot'])
    out.update(rows['game'])
    return out, set(rows['game'])


class Tally:
    def __init__(self):
        self.n = collections.Counter()        # class -> guest instructions
        self.cyc = collections.Counter()      # class -> 68000 cycles
        self.bus = collections.Counter()
        self.calls = 0
        self.entries = collections.Counter()  # entry -> main code's calls of it
        self.sites = collections.Counter()    # (address, instruction) -> main code's cycles

    def add(self, cls, n, taken, pc, row):
        cyc, tk, cb, tb, rt, text, entries = row
        if taken and text.split()[0] not in BRANCHES:
            raise CostError('%s taken %d times' % (text, taken))
        self.n[cls] += n
        self.cyc[cls] += (n - taken) * cyc + taken * tk
        self.bus[cls] += (n - taken) * cb + taken * tb
        if cls in MAIN + INTR:
            self.calls += n * rt
        if cls in MAIN:
            self.sites[pc, text] += (n - taken) * cyc + taken * tk
            for e in entries:
                self.entries[e] += n


def tally(run, costs):
    rows, game = costs
    t = collections.defaultdict(Tally)
    missing = []
    for (scr, cls, pc), (n, taken) in sorted(run.prof.items()):
        row = rows.get(pc)
        if pc not in game:
            t['boot rows'].n[cls] += n
        if row is None or row[5] == 'stop':
            missing.append('%s %s $%04X (%d)' % (scr, cls, pc, n))
            continue
        t[scr].add(cls, n, taken, pc, row)
        t['game'].add(cls, n, taken, pc, row)
    if missing:
        raise CostError('%s: %d profiled addresses without a cycles row, e.g. %s' % (
            run.tape, len(missing), ', '.join(missing[:3])))
    return t


def figures(frames, t, bus):
    """The per-second figures of one screen (frames: its game frames, t: its Tally)."""
    nf = len(frames)
    cyc = t.bus if bus else t.cyc
    main = sum(cyc[c] for c in MAIN)
    intr = sum(cyc[c] for c in INTR)
    nmain = sum(t.n[c] for c in MAIN)
    nintr = sum(t.n[c] for c in INTR)
    cpi = (main + intr) / (nmain + nintr) if nmain + nintr else 0.0
    mean = lambda k: sum(f[k] for f in frames) / nf      # noqa: E731
    os_insns = sum(sum(f['insns'][c] for c in ('os-nmi', 'os-irq', 'os-main'))
                   for f in frames) / nf
    dirty = collections.Counter()
    for f in frames:
        dirty.update(f['dirty'])
    rt = {}
    unit = {k: c for k, _, c, _ in RUNTIME}
    unit['os'] = round(cpi)
    rt['call'] = t.calls / nf * unit['call']
    rt['delivery'] = (mean('nmi') + mean('irq')) * unit['delivery']
    rt['os'] = os_insns * unit['os']
    rt['display'] = unit['display']
    for k in ('screen', 'charset', 'pm'):
        rt[k] = dirty[k] / nf * unit[k]
    rt['fixed'] = unit['fixed']
    # per second: main an NTSC frame's each 50 Hz frame (O6), interrupts and the runtime per frame
    main_s = main / nf * GUEST_HZ
    intr_s = intr / nf * AMIGA_HZ
    rt_s = sum(rt.values()) * AMIGA_HZ
    passes = {}
    for f in frames:
        for k, v in f['passes'].items():
            passes[k] = passes.get(k, 0) + v
    p = max(passes.values()) if passes else 0
    per_frame = []
    for f in frames:            # INFERRED: the frame's work instructions at the mean cost
        w = sum(f['insns'][c] for c in MAIN) * (main / nmain if nmain else 0)
        per_frame.append((w * GUEST_HZ + intr_s + rt_s) / AMIGA)
    return {
        'frames': nf, 'insns': (nmain + nintr) / nf, 'cpi': cpi,
        'main': main / nf, 'intr': intr / nf, 'rt': rt, 'rt_frame': sum(rt.values()),
        'intr_by': {c: cyc[c] / nf for c in INTR},
        'calls_pass': {e: k / p for e, k in t.entries.items()} if p else {},
        'passes': p / nf * GUEST_HZ if p else 0.0, 'per_pass': main / p if p else 0.0,
        'translated': (main_s + intr_s) / AMIGA, 'load': (main_s + intr_s + rt_s) / AMIGA,
        'load_half': (main_s + intr_s + rt_s / 2) / AMIGA,
        'load_double': (main_s + intr_s + 2 * rt_s) / AMIGA,
        'p95': budget.q(per_frame, 0.95), 'max': max(per_frame),
        'pass_budget': ((AMIGA - intr_s - rt_s) / (p / nf * GUEST_HZ)) if p else 0.0,
        'dirty': {k: dirty[k] / nf for k in ('screen', 'charset', 'pm')},
    }


def report(runs, rows):
    print('# Feasibility checkpoint (tools/feasibility.py)')
    print()
    print('NTSC game frames of every tape. Main code at the pass rate (O6), interrupts and the')
    print('runtime per 50 Hz frame; load = 68000 cycles needed per second / %d. "bus": every' % AMIGA)
    print('68000 instruction rounded up to the Chip bus grid (an upper bound). Runtime INFERRED.')
    print()
    by = collections.defaultdict(lambda: ([], Tally()))
    boot = 0
    for r in runs:
        t = tally(r, rows)
        boot += sum(t['boot rows'].n.values())
        frames = collections.defaultdict(list)
        for f in r.game:
            frames[f['screen']].append(f)
        for scr in SCREENS:
            if frames[scr]:
                by[(r.tape, scr)] = (frames[scr], t[scr])
                acc = by[('all', scr)]
                acc[0].extend(frames[scr])
                for c in t[scr].n:
                    acc[1].n[c] += t[scr].n[c]
                    acc[1].cyc[c] += t[scr].cyc[c]
                    acc[1].bus[c] += t[scr].bus[c]
                acc[1].calls += t[scr].calls
                acc[1].entries.update(t[scr].entries)
                acc[1].sites.update(t[scr].sites)
    hdr = ('%-10s %-7s %6s %6s %5s %7s %6s %7s %6s %8s %8s %7s %6s %6s %6s %6s' % (
        'tape', 'screen', 'frames', 'insns', 'cpi', 'main/f', 'intr/f', 'rt/f', 'pass/s',
        'per-pass', 'budget', 'transl', 'load', 'p95', 'max', 'bus'))
    print(hdr)
    out = {}
    for tape in sorted({k[0] for k in by}, key=lambda x: (x == 'all', x)):
        for scr in SCREENS:
            if (tape, scr) not in by:
                continue
            frames, t = by[(tape, scr)]
            s = figures(frames, t, False)
            b = figures(frames, t, True)
            out[(tape, scr)] = (s, b)
            print('%-10s %-7s %6d %6.0f %5.1f %7.0f %6.0f %7.0f %6.0f %8.0f %8.0f %6.1f%% %5.1f%% '
                  '%5.1f%% %5.1f%% %5.1f%%' % (
                      tape, scr, s['frames'], s['insns'], s['cpi'], s['main'], s['intr'],
                      s['rt_frame'], s['passes'], s['per_pass'], s['pass_budget'],
                      100 * s['translated'], 100 * s['load'], 100 * s['p95'], 100 * s['max'],
                      100 * b['load']))
    print()
    print('Columns: insns = guest work instructions per frame (main and interrupts); cpi = 68000')
    print('cycles per guest instruction; main/f, intr/f, rt/f = 68000 cycles per Atari frame;')
    print('pass/s = passes a second (O6); per-pass = main cycles per pass; budget = main cycles a')
    print('pass may take at the pass rate; transl = translated code alone; bus = load on')
    print('the bus grid.')
    print()
    print('Sensitivity, all tapes: the load with the runtime at half and at double its estimate,')
    print('and the share of the pass rate the screen reaches (100 / load, at most 100%).')
    print()
    print('%-7s %7s %7s %7s %7s %10s' % ('screen', 'transl', 'half', 'load', 'double', 'pass rate'))
    for scr in SCREENS:
        if ('all', scr) in out:
            s = out[('all', scr)][0]
            print('%-7s %6.1f%% %6.1f%% %6.1f%% %6.1f%% %9.0f%%' % (
                scr, 100 * s['translated'], 100 * s['load_half'], 100 * s['load'],
                100 * s['load_double'], min(100.0, 100 / s['load'])))
    print()
    print('%d profiled instructions are costed from boot rows (the mover in the frame of the '
          'split).' % boot)
    if ('all', 'alley') in out:
        alley = out[('all', 'alley')][0]
        passes = alley['passes'] * alley['frames'] / GUEST_HZ
        print()
        print('## The alley’s hottest generated instructions')
        print('Reference frequencies at the pass rate, using the emitted main path (cycles per pass).')
        for (pc, op), cost in by[('all', 'alley')][1].sites.most_common(12):
            print(f'  ${pc:04X}  {cost / passes:6.1f}  {op}')
    print()
    print('## The runtime estimate per 50 Hz frame, all tapes (INFERRED unit costs)')
    print()
    print('%-8s %-18s %6s  %s' % ('item', 'unit', 'cycles', 'reason'))
    for k, unit, c, why in RUNTIME:
        print('%-8s %-18s %6s  %s' % (k, unit, c if c is not None else 'cpi', why))
    print()
    print('%-7s ' % 'screen' + ' '.join('%8s' % k for k, *_ in RUNTIME) + ' %8s | %s' % (
        'total', 'granules a frame: screen charset pm'))
    for scr in SCREENS:
        if ('all', scr) not in out:
            continue
        s = out[('all', scr)][0]
        print('%-7s ' % scr + ' '.join('%8.0f' % s['rt'][k] for k, *_ in RUNTIME) +
              ' %8.0f | %.1f %.1f %.1f' % (s['rt_frame'], s['dirty']['screen'],
                                          s['dirty']['charset'], s['dirty']['pm']))
    return out


def clock_report(runs, out, capdir, cycles):
    """The guest clock (T16, translator/clock.py) per screen: its share of the A500 (the leas
    cycles.csv counts, already in the load above), the counted cycles against the busy cycles
    atari800 charged, and K, the NTSC machine cycles per counted cycle."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from translator import clock, image
    from translator.decode import decode
    mem = image.load(capdir)['game'].mem
    lea = {}
    with open(cycles, newline='') as f:
        for r in csv.DictReader(f):
            if r['image'] == 'game':
                a = int(r['address'][1:], 16)
                lea[a] = max(lea.get(a, 0), int(r['clock']))
    share = collections.Counter()
    counted, taken, charged = collections.Counter(), collections.Counter(), collections.Counter()
    for r in runs:
        for (scr, cls, pc), (k, tk) in r.prof.items():
            if cls in INTR:
                continue
            i = decode(mem, pc)
            counted[scr] += k * clock.base(i.mnem, i.mode)
            if cls in MAIN:
                share[scr] += k * lea.get(pc, 0)
                taken[scr] += tk
        for f in r.game:
            charged[f['screen']] += sum(f['cyc'][c] for c in MAIN)
    busy = collections.Counter()
    for r in runs:
        for (scr, cls, pc), (k, tk) in r.prof.items():
            if cls in MAIN:
                i = decode(mem, pc)
                busy[scr] += k * clock.base(i.mnem, i.mode)
    print()
    print('## The guest clock (--clock, T16)')
    print()
    print('Its share: the leas run per second at the pass rate, over the A500 (in the load')
    print('above). K: the screen\'s NTSC machine cycles (frames x 29,868) per cycle the clock')
    print('counts, main code of every class (busy, wait, delay: the pacing rows count the delay')
    print('loops\' cycles). The static count against the busy cycles atari800 charged (base: NMOS')
    print('timing without page crossings or taken branches; +taken: with the taken branches\'')
    print('cycle):')
    print()
    print('%-7s %8s %8s %10s %12s %12s %8s %8s' % (
        'screen', 'clock', 'K', 'K x 65536', 'charged', 'base', 'error', '+taken'))
    for scr in SCREENS:
        if ('all', scr) not in out or not counted[scr]:
            continue
        s, _b = out[('all', scr)]
        c = share[scr] / s['frames'] * GUEST_HZ / AMIGA
        k = s['frames'] * 29868 / counted[scr]
        b, t = busy[scr], busy[scr] + taken[scr]
        ch = charged[scr]
        print('%-7s %7.1f%% %8.4f %10d %12d %12d %7.2f%% %7.2f%%' % (
            scr, 100 * c, k, round(k * 65536), ch, b, 100 * (b - ch) / ch if ch else 0,
            100 * (t - ch) / ch if ch else 0))


def measured(out, prof):
    """The screens of PROF (screen -> A500 profile) weighed with the measured runtime."""
    print()
    print('## The measured runtime (--runtime: the A500 profiles named)')
    print()
    print('The runtime per 50 Hz frame MEASURED on the A500 (every surface but main code, the')
    print("guest's VBI and the waits, less main code's runtime calls) with the VBI and IRQ code's")
    print("static cycles; a pass with main code's runtime calls at their entries' MEASURED cost a")
    print('call from main code, else INFERRED (60); all tapes.')
    print('Alley pacing, keep and PM entry frequencies come from the profile; other frequencies')
    print('come from the reference and generated main paths.')
    print()
    print('%-7s %-14s %8s %8s %8s %8s %7s %8s %8s %10s' % (
        'screen', 'profile', 'runtime', 'vbi+irq', 'rt/f', 'calls/p', 'load', 'per-pass',
        'budget', 'pass rate'))
    res = {}
    for scr, path in prof:
        if ('all', scr) not in out:
            raise CostError('--runtime %s: no %s frames in the budget' % (scr, scr))
        s = out[('all', scr)][0]
        m, surf = a500_profile.runtime_per_field(Path(path))
        if m.get('setup', 'a500') != 'a500':
            raise CostError('--runtime %s: profile was captured on %s instead of a500' % (scr, m['setup']))
        try:
            _, ent, body = a500_profile.main_calls(Path(path), alley_pacing=scr == "alley")
        except ValueError as e:
            raise CostError('--runtime %s: %s' % (scr, e))
        rt = sum(c for k, c in surf.items() if k not in a500_profile.NOT_RUNTIME)
        rt -= sum(body.values())
        intr = s['intr_by']['vbi'] + s['intr_by']['irq']
        cost = {}
        for e, k in s['calls_pass'].items():
            n, c = ent.get(e, (0, 0))
            cost[e] = (k, c / n if n else unit_call(), bool(n))
        if scr == 'alley':
            passed = a500_profile.completed_alley_passes(Path(path))
            if not passed or not ent.get('rt_hle_pace_alley', (0, 0))[0]:
                raise CostError('--runtime alley: no completed passes or native delay calls in the profile')
            for entry in (*a500_profile.ALLEY_PACING, 'rt_keep', 'rt_pm_store'):
                n, c = ent.get(entry, (0, 0))
                cost[entry] = (n / passed, c / n if n else 0, bool(n))
        calls_p = sum(k * c for k, c, _ in cost.values())
        per_pass = s['per_pass'] + calls_p
        main_s = per_pass * s['passes']
        intr_s = intr * AMIGA_HZ
        rt_s = rt * AMIGA_HZ
        load = (main_s + intr_s + rt_s) / AMIGA
        bud = (AMIGA - intr_s - rt_s) / s['passes'] if s['passes'] else 0.0
        rate = max(0.0, min(1.0, bud / per_pass)) if per_pass else 1.0
        res[scr] = dict(load=load, budget=bud, rate=rate, rt=rt, calls_pass=calls_p)
        print('%-7s %-14s %8.0f %8.0f %8.0f %8.0f %6.1f%% %8.0f %8.0f %9.0f%%' % (
            scr, '%s+%s' % (m['state'], m['after']), rt, intr, rt + intr, calls_p, 100 * load,
            per_pass, bud, 100 * rate))
        left = dict(surf)
        for k, c in body.items():
            left[k] = left.get(k, 0) - c
        print('%-7s   by surface: %s' % ('', ', '.join(
            '%s %.0f' % (k, c) for k, c in sorted(left.items(), key=lambda x: -x[1])
            if k not in a500_profile.NOT_RUNTIME and c >= 1)))
        print('%-7s   main code\'s calls a pass: %s' % ('', ', '.join(
            '%s %.2f x %.0f%s' % (e, k, c, '' if seen else ' (INFERRED)')
            for e, (k, c, seen) in sorted(cost.items(), key=lambda x: -x[1][0] * x[1][1])
            if k * c >= 0.5) or 'none'))
    return res


def unit_call():
    return next(c for k, _, c, _ in RUNTIME if k == 'call')


def reference_budget(reference, per_pass, base, prices, frame=FRAME):
    """Charge one full service per reference source field, including missed deadlines."""
    rows = []
    for ref in reference:
        kind = ref["kind"]
        fixed = base + prices[kind]
        rows.append(dict(reference=ref["number"], kind=kind, passes=ref["passes"],
                         fixed=round(fixed), main=round(ref["passes"] * per_pass),
                         spare=round(frame - fixed - ref["passes"] * per_pass)))
    return rows


def alley_budget(profile, refdir, cycles, ledger, steady):
    from alley_scanout import reference_frames
    m, red, _ = a500_profile.load(profile)
    if m["setup"] != "a500" or not red.picture_work:
        raise CostError("the budget needs an A500 profile with completed presenter work")
    n = len(red.fields)
    reference = reference_frames(refdir, m["scene"], n)
    if any("kind" not in ref for ref in reference):
        raise CostError("the budget needs a continuous atari800 capture")
    run = budget.Run("ntsc", m["scene"], refdir / "budget.txt")
    frames = [f for f in run.game if f["screen"] == "alley"]
    static = figures(frames, tally(run, load_cycles(cycles))["alley"], False)
    measured, active, _ = a500_profile.load(steady)
    if measured["syms"] != m["syms"] or measured["setup"] != m["setup"]:
        raise CostError("startup and steady prices need the same A500 build")
    _, entries, _ = a500_profile.main_calls(steady, alley_pacing=True)
    passes = a500_profile.completed_alley_passes(steady)
    if not passes:
        raise CostError("no completed alley passes in the profile")
    frequencies = dict(static["calls_pass"])
    for name in (*a500_profile.ALLEY_PACING, "rt_keep", "rt_pm_store"):
        frequencies[name] = entries.get(name, (0, 0))[0] / passes
    native = 0
    for name, freq in frequencies.items():
        count, cost = entries.get(name, (0, 0))
        native += freq * (cost / count if count else unit_call())
    per_pass = static["per_pass"] + native

    cadence = a500_profile.alley_fields(active)
    # Pool regular and nested service, counting each once. Main-thread beam work
    # is split at its executing field, and normalized by served VBIs.
    services = sum(row["vbi"] for row in cadence)
    totals = collections.Counter()
    for row in active.field_work:
        totals.update(row)
    if not services or not totals["interrupt"]:
        raise CostError("no measured VBI service")
    fixed = sum(totals[k] for k in ("interrupt", "nested", "shared")) / services
    samples = collections.defaultdict(list)
    for picture in active.picture_work:
        kind = "unchanged" if picture["kind"] == "unchanged" else "changed"
        samples[kind].append(picture)
    for picture in red.picture_work:
        if picture["kind"] == "changed":
            break
        if picture["kind"] == "startup":
            samples["startup"].append(picture)
    kinds = {"unchanged", "changed", "startup"}
    if missing := sorted(k for k in kinds if not samples[k]):
        raise CostError("missing complete picture samples: " + ", ".join(missing))
    prices = {k: statistics.mean(p["cycles"] for p in pictures) for k, pictures in samples.items()}
    prices["startup"] = sum(p["cycles"] for p in samples["startup"])
    result = reference_budget(reference, per_pass, fixed, prices)
    with ledger.open("w", newline="") as out:
        writer = csv.DictWriter(out, result[0])
        writer.writeheader()
        writer.writerows(result)
    print(f"{m['scene']} with steady prices from {measured['scene']}: {per_pass:,.0f} cycles/pass "
          f"({static['per_pass']:,.0f} generated, {native:,.0f} native), {fixed:,.0f} shared cycles/served VBI")
    for kind in sorted(kinds):
        pictures = samples[kind]
        price_kind = "total" if kind == "startup" else "mean"
        print(f"  {kind}: {len(pictures)} samples, {prices[kind]:,.0f} picture cycles {price_kind}, "
              f"{max(p['cycles'] for p in pictures):,} maximum, "
              f"{max(p['emission'] for p in pictures):,} max Copper emission, "
              f"{max(p['conversion'] for p in pictures):,} max conversion, "
              f"{sum(r['kind'] == kind for r in result)} reference fields")
    for scope, trace in (("startup", red), ("steady", active)):
        peak_nested = max(row.get("nested", 0) for row in trace.field_work)
        worst_field, work = max(enumerate(trace.field_work, 1), key=lambda item: sum(item[1].values()))
        frame_cycles = trace.fields[worst_field - 1]["total"]
        print(f"  {scope}: {peak_nested:,} peak nested IRQ cycles/field, "
              f"field {worst_field} used {sum(work.values()):,} fixed cycles, "
              f"{max(0, frame_cycles - sum(work.values())):,} left for main")
    worst = min(result, key=lambda r: r["spare"])
    print(f"  projected: {sum(row['spare'] < 0 for row in result)}/{n} fields over budget, "
          f"worst reference frame {worst['reference']} "
          f"requires {FRAME - worst['spare']:,} cycles")
    return result


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    prof = []
    while '--runtime' in argv:
        i = argv.index('--runtime')
        scr, _, path = argv[i + 1].partition('=')
        if scr not in SCREENS or not path:
            print('feasibility: --runtime takes SCREEN=PROFILE, SCREEN one of %s' % ', '.join(SCREENS))
            return 2
        prof.append((scr, path))
        del argv[i:i + 2]
    capdir = None
    if '--clock' in argv:
        i = argv.index('--clock')
        capdir = argv[i + 1]
        del argv[i:i + 2]
    runs = [r for r in budget.load(argv[0]) if r.video == 'ntsc']
    if not runs:
        print('feasibility: no NTSC runs in %s; run make budget' % argv[0])
        return 1
    for r in runs:
        if not r.prof or not r.display:
            print('feasibility: %s has no profile or display granules; run make budget' % r.tape)
            return 1
    try:
        rows = load_cycles(argv[1])
        out = report(runs, rows)
        if capdir:
            clock_report(runs, out, capdir, argv[1])
        if prof:
            measured(out, prof)
    except CostError as e:
        print('feasibility: FAIL %s' % e)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
