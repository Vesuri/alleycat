#!/usr/bin/env python3
"""make test-input's pacing check (T16 point 7, docs/runtime.md "Pacing"): the alley's passes and
`$66BA` calls an NTSC frame on the target against the reference's, on the same tape.

usage: amiga_input_check.py BUDGET TAPE [--plant]

BUDGET is the reference's budget.txt of the tape (refrun --budget, tools/budget.py's format), TAPE
the record of tools/a500_tape.py on the target with the program's report. The reference's figures
are over its alley frames (a frame whose first main loop is the alley's): the passes of `$55E3`
and the runs of `$66BA`'s first instruction, a frame each. The target's are from the report's
`rate` line, over the stretches of consecutive alley waits: the passes and the `$66BA` calls over
the real time's NTSC frames (29,868 guest cycles each, O6: one a 50 Hz frame). The load must be
under 100% there (the `pace` line drops no alley cycles), else the rates measure the target's
speed, not the pacing.

Tolerances: the passes within 5% (a pass's work is the same, its guest time the translated
code's static cost, T16), the `$66BA` calls within 15% (the delay loop calls it where VCOUNT reads
`$41`, and the target's VCOUNT phase against the frame is not the reference's, T16 point 4.
MEASURED on the keys tape's 204 alley frames: -9.9%, in both of two runs).
--plant scales the target's passes by 1.1, which must fail.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import budget  # noqa: E402

FRAME = 29868          # guest cycles an NTSC frame (T16)
PASS_TOL = 0.05
CALL_TOL = 0.15


def field(line, name):
    m = re.search(r'(?:^|\s)%s=\$([0-9A-F]+)' % re.escape(name), line)
    if not m:
        raise SystemExit('amiga_input_check: no %s in %s' % (name, line.strip()))
    return int(m.group(1), 16)


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    plant = '--plant' in argv[2:]
    ref = budget.Run('ntsc', 'ref', argv[0])
    alley = [f for f in ref.game if f['screen'] == 'alley']
    if not alley:
        print('FAIL pacing: the reference has no alley frames')
        return 1
    ref_passes = sum(f['passes']['alley_pass'] for f in alley) / len(alley)
    ref_calls = sum(v[0] for (s, _, pc), v in ref.prof.items()
                    if pc == 0x66BA and s == 'alley') / len(alley)

    rate = pace = None
    for ln in open(argv[1]):
        if ln.startswith('report AlleyCat: rate: '):
            rate = ln
        elif ln.startswith('report AlleyCat: pace: '):
            pace = ln
    if not rate or not pace:
        print('FAIL pacing: no rate or pace line in %s' % argv[1])
        return 1
    # rate: alley real=... guest=... passes=... room ... title ... $41=...
    alley_part = rate.split(' room ')[0]
    real = field(alley_part, 'real')
    passes = field(alley_part, 'passes')
    calls = field(rate, '$41')
    dropped = int(re.search(r'dropped=\$([0-9A-F]+)', pace).group(1), 16)
    frames = real / FRAME
    if frames < 100:
        print('FAIL pacing: %.0f alley frames on the target, fewer than 100' % frames)
        return 1
    passes_f = passes / frames * (1.1 if plant else 1)
    calls_f = calls / frames
    fail = 0

    def judge(what, got, want, tol):
        nonlocal fail
        d = got / want - 1
        ok = abs(d) <= tol
        fail |= not ok
        print('%s pacing: the alley\'s %s %.2f a frame against the reference\'s %.2f (%+.1f%%, '
              'tolerance %.0f%%)' % ('ok  ' if ok else 'FAIL', what, got, want, 100 * d, 100 * tol))

    if dropped:
        print('FAIL pacing: the alley dropped %d cycles: the load is over 100%%' % dropped)
        fail = 1
    else:
        print('ok   pacing: the alley drops no cycles over %.0f frames (%d on the reference)'
              % (frames, len(alley)))
    judge('passes', passes_f, ref_passes, PASS_TOL)
    judge('$66BA calls', calls_f, ref_calls, CALL_TOL)
    return 1 if fail else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
