#!/usr/bin/env python3
"""The CPU budget report (docs/source-inventory.md, "CPU budget").

usage: budget.py OUTDIR [--check]

Reads OUTDIR/<video>/<tape>/budget.txt, written by refrun --budget (tools/atari800/budget.c),
and prints per run and per screen: the machine, DMA and CPU cycles per frame, the CPU's
cycles by class, the busy share, the instructions per frame, the main-loop passes and the
instruction mix of the game phase.

Classes: busy (main code outside idle code), wait and delay (reference/budget.tsv), vbi, dli
and irq (game code in those interrupts), os-nmi, os-irq and os-main (OS ROM code), entry (the
7-cycle interrupt entries), halt (WSYNC). Work is every class but wait, delay and halt; the
busy share is work over the CPU's cycles (the frame's cycles left after ANTIC DMA).

--check fails (exit 1) on any self-check record (cycle-mismatch, frame-mismatch, idle-store,
unknown-opcode, records-dropped), on a run without game frames, when a frame without any
ANTIC DMA (DMACTL 0 throughout) has DMA other than the 9 refresh cycles of each line, or when
the profile (per screen, class and address of game code, the game phase; tools/feasibility.py
weighs it) does not add up to the game frames' instructions per screen and class
(prof-mismatch), or has more branches taken than run.
"""
import collections
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from survey import MNEMONIC, _mode  # noqa: E402

CLASSES = ['busy', 'wait', 'delay', 'vbi', 'dli', 'irq', 'os-nmi', 'os-irq', 'os-main', 'entry',
           'halt']
IDLE = {'wait', 'delay', 'halt'}
WORK = [c for c in CLASSES if c not in IDLE]
GAME = ['busy', 'wait', 'delay', 'vbi', 'dli', 'irq']   # the profile's classes: game code
LINE = 114     # machine cycles per scanline
REFRESH = 9    # ANTIC refresh cycles per scanline
CLOCK = {'ntsc': 1789773, 'pal': 1773447}
SELF_CHECKS = ('cycle-mismatch', 'frame-mismatch', 'idle-store', 'unknown-opcode',
               'records-dropped')


class Run:
    def __init__(self, video, tape, path):
        self.video, self.tape = video, tape
        self.passes = []
        self.frames = []
        self.mix = collections.defaultdict(lambda: [0, 0])   # (phase, class, op) -> n, cycles
        self.records = []
        self.display = []       # the display kinds of the granule counts
        self.prof = {}          # (screen, class, pc) -> [instructions, taken]
        for line in open(path):
            p = line.split()
            if not p or p[0] == '#':
                continue
            if p[0] == 'passdef':
                self.passes.append(p[1])
            elif p[0] == 'displaydef':
                self.display.append(p[1])
            elif p[0] == 'prof':
                self.prof[(screen_name(p[1]), p[2], int(p[3][1:], 16))] = [int(p[4]), int(p[5])]
            elif p[0] == 'frame':
                n = len(CLASSES)
                v = [int(x[1:], 16) if x.startswith('$') else int(x) for x in p[1:]]
                f = {'frame': v[0], 'phase': v[1], 'machine': v[2], 'cpu': v[3], 'carry': v[4],
                     'nmi': v[5], 'irq': v[6], 'dmactl': v[7]}
                f['cyc'] = dict(zip(CLASSES, v[8:8 + n]))
                f['insns'] = dict(zip(CLASSES, v[8 + n:8 + 2 * n]))
                f['passes'] = dict(zip(self.passes, v[8 + 2 * n:8 + 2 * n + len(self.passes)]))
                f['dirty'] = dict(zip(self.display, v[8 + 2 * n + len(self.passes):]))
                # cycles run past the frame's end belong to the next frame's machine time
                f['dma'] = f['machine'] - f['cpu'] + f['carry']
                f['work'] = sum(f['cyc'][c] for c in WORK)
                f['screen'] = screen(f)
                self.frames.append(f)
            elif p[0] == 'mix':
                m = self.mix[(int(p[1]), p[2], int(p[3][1:], 16))]
                m[0] += int(p[4])
                m[1] += int(p[5])
            elif p[0] in SELF_CHECKS:
                self.records.append(line.strip())
        self.game = [f for f in self.frames if f['phase'] == 1]


def screen_name(key):
    """alley_pass -> alley; waiting and other stay."""
    return key[:-len('_pass')] if key.endswith('_pass') else key


def screen(f):
    """The screen a frame belongs to: the first main loop of the budget table that ran in it
    (refrun --budget names its profile's screens by the same rule)."""
    for name, n in f['passes'].items():
        if n:
            return screen_name(name)
    if f['cyc']['wait'] and f['cyc']['busy'] < f['cyc']['wait']:
        return 'waiting'
    return 'other'


def load(outdir):
    runs = []
    for video in ('ntsc', 'pal'):
        d = os.path.join(outdir, video)
        if not os.path.isdir(d):
            continue
        for tape in sorted(os.listdir(d)):
            path = os.path.join(d, tape, 'budget.txt')
            if os.path.isfile(path):
                runs.append(Run(video, tape, path))
    return runs


def pct(a, b):
    return 100.0 * a / b if b else 0.0


def q(values, k):
    """The k-quantile (0..1) of a list, nearest rank."""
    s = sorted(values)
    return s[min(len(s) - 1, int(k * len(s)))] if s else 0


def summary(frames):
    """Per-frame figures over a list of frames."""
    share = [pct(f['work'], f['cpu']) for f in frames]
    ins = [sum(f['insns'].values()) for f in frames]
    wins = [sum(f['insns'][c] for c in WORK) for f in frames]
    return {
        'n': len(frames),
        'machine': statistics.mean(f['machine'] for f in frames),
        'dma': statistics.mean(f['dma'] for f in frames),
        'dma_max': max(f['dma'] for f in frames),
        'cpu': statistics.mean(f['cpu'] for f in frames),
        'cpu_min': min(f['cpu'] for f in frames),
        'work': statistics.mean(f['work'] for f in frames),
        'work_max': max(f['work'] for f in frames),
        'share': statistics.mean(share), 'share_med': q(share, 0.5), 'share_p95': q(share, 0.95),
        'share_max': max(share),
        'insns': statistics.mean(ins), 'insns_max': max(ins),
        'winsns': statistics.mean(wins), 'winsns_max': max(wins),
        'cyc': {c: statistics.mean(f['cyc'][c] for f in frames) for c in CLASSES},
    }


def report(runs):
    print('# CPU budget (tools/budget.py)')
    print()
    print('Per run, game frames (after game-entry). Cycles per frame are means; machine = DMA + CPU;')
    print('work = every class but wait, delay and halt; share = work / CPU, per frame.')
    print()
    print('%-5s %-11s %6s %7s %6s %6s %6s %6s | %5s %5s %5s %5s | %6s %6s %6s %6s' % (
        'video', 'tape', 'frames', 'machine', 'DMA', 'DMAmax', 'CPU', 'work', 'share', 'med',
        'p95', 'max', 'insns', 'max', 'work-i', 'max'))
    for r in runs:
        if not r.game:
            print('%-5s %-11s no game frames' % (r.video, r.tape))
            continue
        s = summary(r.game)
        print('%-5s %-11s %6d %7.0f %6.0f %6d %6.0f %6.0f | %5.1f %5.1f %5.1f %5.1f | %6.0f %6d %6.0f %6d' % (
            r.video, r.tape, s['n'], s['machine'], s['dma'], s['dma_max'], s['cpu'], s['work'],
            s['share'], s['share_med'], s['share_p95'], s['share_max'], s['insns'],
            s['insns_max'], s['winsns'], s['winsns_max']))

    for video in ('ntsc', 'pal'):
        frames = [f for r in runs if r.video == video for f in r.game]
        if not frames:
            continue
        print()
        print('## %s: per screen, all tapes' % video.upper())
        print()
        hz = CLOCK[video] / statistics.mean(f['machine'] for f in frames)
        print('Frame rate %.2f Hz. Cycles per frame by class (mean), share = work / CPU.' % hz)
        print()
        print('%-8s %6s %6s %6s ' % ('screen', 'frames', 'DMA', 'CPU') + ' '.join(
            '%6s' % c for c in CLASSES) + ' | %5s %5s %5s | %6s %6s | %s' % (
            'share', 'p95', 'max', 'w-ins', 'max', 'passes/frame'))
        by = collections.defaultdict(list)
        for f in frames:
            by[f['screen']].append(f)
        by['all'] = frames
        for name in ('alley', 'room', 'title', 'fishbowl', 'waiting', 'other', 'all'):
            fr = by.get(name)
            if not fr:
                continue
            s = summary(fr)
            passes = ''
            for pname in ('alley_pass', 'room_pass', 'title_pass', 'fishbowl_pass'):
                v = [f['passes'].get(pname, 0) for f in fr if f['passes'].get(pname, 0)]
                if v:
                    passes += ' %s %.1f (%d-%d)' % (pname.split('_')[0], statistics.mean(v),
                                                    min(v), max(v))
            print('%-8s %6d %6.0f %6.0f ' % (name, s['n'], s['dma'], s['cpu']) + ' '.join(
                '%6.0f' % s['cyc'][c] for c in CLASSES) + ' | %5.1f %5.1f %5.1f | %6.0f %6d |%s' % (
                s['share'], s['share_p95'], s['share_max'], s['winsns'], s['winsns_max'], passes))
        print()
        print('Main-loop passes per second: ' + ', '.join(
            '%s %.0f' % (name, statistics.mean(f['passes'][p] for f in by[name]) * hz)
            for name, p in (('alley', 'alley_pass'), ('room', 'room_pass'), ('title', 'title_pass'),
                            ('fishbowl', 'fishbowl_pass'))
            if by.get(name)))

    print()
    print('## Instruction mix, game phase, work classes, all NTSC runs')
    print()
    mix = collections.defaultdict(lambda: [0, 0])
    total = [0, 0]
    for r in runs:
        if r.video != 'ntsc':
            continue
        for (ph, cls, op), (n, c) in r.mix.items():
            if ph == 1 and cls in WORK:
                k = (MNEMONIC[op], _mode(op))
                mix[k][0] += n
                mix[k][1] += c
                total[0] += n
                total[1] += c
    print('%d instructions, %d cycles, %.2f cycles per instruction.' % (
        total[0], total[1], total[1] / total[0] if total[0] else 0))
    print()
    print('%-4s %-6s %7s %7s %5s' % ('op', 'mode', 'insn%', 'cycle%', 'cpi'))
    for (mn, mode), (n, c) in sorted(mix.items(), key=lambda kv: -kv[1][0])[:40]:
        print('%-4s %-6s %7.2f %7.2f %5.2f' % (mn, mode, pct(n, total[0]), pct(c, total[1]), c / n))
    groups = collections.defaultdict(int)
    for (mn, mode), (n, c) in mix.items():
        groups[group(mn)] += n
    print()
    print('By kind: ' + ', '.join('%s %.1f%%' % (g, pct(n, total[0]))
                                  for g, n in sorted(groups.items(), key=lambda kv: -kv[1])))
    modes = collections.defaultdict(int)
    for (mn, mode), (n, c) in mix.items():
        modes[mode] += n
    print('By addressing mode: ' + ', '.join('%s %.1f%%' % (m, pct(n, total[0]))
                                             for m, n in sorted(modes.items(), key=lambda kv: -kv[1])))


def group(mn):
    if mn in ('LDA', 'LDX', 'LDY', 'STA', 'STX', 'STY', 'LAX'):
        return 'load/store'
    if mn in ('TAX', 'TAY', 'TXA', 'TYA', 'TSX', 'TXS'):
        return 'transfer'
    if mn in ('ADC', 'SBC', 'INC', 'DEC', 'INX', 'INY', 'DEX', 'DEY'):
        return 'arithmetic'
    if mn in ('AND', 'ORA', 'EOR', 'ASL', 'LSR', 'ROL', 'ROR', 'BIT'):
        return 'logic/shift'
    if mn in ('CMP', 'CPX', 'CPY'):
        return 'compare'
    if mn.startswith('B') and mn not in ('BIT', 'BRK'):
        return 'branch'
    if mn in ('JMP', 'JSR', 'RTS', 'RTI', 'BRK'):
        return 'jump/call'
    if mn in ('PHA', 'PLA', 'PHP', 'PLP'):
        return 'stack'
    return 'flags/other'


def check(runs):
    bad = 0
    dmaoff = 0
    for r in runs:
        for rec in r.records:
            print('budget.py: %s %s: %s' % (r.video, r.tape, rec))
            bad += 1
        if not r.game:
            print('budget.py: %s %s: no game frames' % (r.video, r.tape))
            bad += 1
        want = collections.Counter()
        for f in r.game:
            for c in GAME:
                want[(f['screen'], c)] += f['insns'][c]
        got = collections.Counter()
        for (scr, c, pc), (n, t) in r.prof.items():
            got[(scr, c)] += n
            if t > n:
                print('budget.py: %s %s: prof %s %s $%04X: %d taken of %d' % (
                    r.video, r.tape, scr, c, pc, t, n))
                bad += 1
        for k in sorted(set(want) | set(got)):
            if want[k] != got[k]:
                print('budget.py: %s %s: prof-mismatch %s %s: the profile has %d instructions, '
                      'the frames %d' % (r.video, r.tape, k[0], k[1], got[k], want[k]))
                bad += 1
        for f in r.frames:
            if f['dmactl'] == 0:
                dmaoff += 1
                want = REFRESH * f['machine'] // LINE
                if f['dma'] != want:
                    print('budget.py: %s %s frame %d: DMA %d with DMACTL 0, want %d' % (
                        r.video, r.tape, f['frame'], f['dma'], want))
                    bad += 1
    if not runs:
        print('budget.py: no runs')
        bad += 1
    if dmaoff == 0:
        print('budget.py: no frame without DMA to check the DMA accounting against')
        bad += 1
    if bad:
        print('budget.py: %d problems' % bad)
        return 1
    print('budget.py: check ok: %d runs, %d frames, no self-check record, %d frames without '
          'DMA have exactly the refresh cycles, the profiles add up to the frames' % (
              len(runs), sum(len(r.frames) for r in runs), dmaoff))
    return 0


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 3
    runs = load(sys.argv[1])
    if '--check' in sys.argv[2:]:
        return check(runs)
    report(runs)
    return 0


if __name__ == '__main__':
    sys.exit(main())
