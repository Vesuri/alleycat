#!/usr/bin/env python3
"""make test-route's table and verdicts (docs/runtime.md, "Route"): the game's route on the
a1200-030 setup, steered by tools/a500_steer.py, and per run its states, the quit, the speed and
the pacing.

usage: amiga_route_check.py --list
       amiga_route_check.py DIR [--plant state|dropped]

--list prints the table for tools/amiga_route.sh: one line a run, NAME GOALS MAXVBI, GOALS
tools/a500_steer.py's route. DIR holds tools/amiga_route.sh's runs, NAME/tape.txt each (the
driver's record with the program's report). Per run:

- the states, each `reached` (`room` any room state), then the quit with return code 0. A runtime
  stop (`stopped`) or a hang (`hung`, no stop from the stub) is the program's failure; a goal
  missed with neither is the driver's: the cat was steered somewhere it did not expect (O18), and
  its record says where;
- the speed: per row (alley, rooms, title, fishbowl) the waits, the share of them that spun
  (guest time ahead of real time: the pass had time to spare) and the cycles dropped (behind by
  more than a frame, O10), from the report's `pace` line. Any dropped cycle fails: the load is
  over 100%;
- the pacing (T16 point 7): the alley's, the rooms' and the fishbowl's passes an NTSC frame over
  the `rate` line's real time (29,868 guest cycles a frame, O6), printed beside the reference's
  on its random tapes (make budget, MEASURED by tools/budget.py: the rooms 16.0 on random-275's
  rooms 3 and 6 to 18.28 on random-121's room 1; the fishbowl 19.7, 15-23 a frame, on
  random-347's, the cat idle after its tape). The work differs by room and by what happens in
  it, so the figures are not a matched workload and carry no tolerance; the alley's is make
  test-input's.

--plant state asks the first run for a state it does not reach, --plant dropped adds a dropped
cycle to the first run's alley: each must fail.
"""
import re
import sys

FRAME = 29868           # guest cycles an NTSC frame (T16)

# NAME GOALS MAXVBI: tools/a500_steer.py's goals, in order, and its deadline in vertical blanks
ROUTE = [
    ("steer", ["room", "oops", "life-lost", "game-over", "title-again"], 9000),
]
ROOMS = ("room-0", "room-1", "room-3", "room-4", "room-5", "room-6", "love-screen")

ROWS = ("alley", "room", "title", "fishbowl")   # the report's rows (clock.cpp kPaceRows)


def field(text, name):
    m = re.search(r'(?:^|\s)%s=\$([0-9A-F]+)' % re.escape(name), text)
    if not m:
        raise SystemExit('amiga_route_check: no %s in %s' % (name, text.strip()))
    return int(m.group(1), 16)


def per_row(line, name):
    """A field's value per row: NAME=$a $b ... one a row."""
    m = re.search(r'(?:^|\s)%s=\$([0-9A-F]+)%s' % (name, r' \$([0-9A-F]+)' * (len(ROWS) - 1)),
                  line)
    if not m:
        raise SystemExit('amiga_route_check: no %s per row in %s' % (name, line.strip()))
    return [int(x, 16) for x in m.groups()]


def judge(d, name, goals, plant):
    """The verdict lines of one run, and whether it failed."""
    path = '%s/%s/tape.txt' % (d, name)
    try:
        rec = open(path).read().splitlines()
    except OSError:
        return ['FAIL %s: no record %s' % (name, path)], True
    reached = {ln.split()[1]: ln for ln in rec if ln.startswith('reached ')}
    room = next((s for s in reached if s in ROOMS), 'room')
    want = ['play'] + [room if g == 'room' else g for g in goals] + (
        ['room-won'] if plant == 'state' and name == ROUTE[0][0] else [])
    stopped = [ln for ln in rec if ln.startswith(('stopped ', 'hung '))]
    quit_ok = ('report AlleyCat: stop: quit: the left mouse button' in '\n'.join(rec) and
               any(re.match(r'end .*rc=0$', ln) for ln in rec))
    out, fail = [], False
    missed = [s for s in want if s not in reached]
    if stopped:
        out.append('FAIL %s: the program: %s' % (name, stopped[0]))
        fail = True
    elif missed or not quit_ok:
        why = 'misses %s' % ','.join(missed) if missed else 'no quit with rc 0'
        out.append('FAIL %s: the route %s, with no stop: the driver lost its way; its record '
                   'says where (%s)' % (name, why, path))
        fail = True
    else:
        out.append('ok   %s: %s, %s, and the quit' % (
            name, ', '.join('%s@%s' % (s, reached[s].split('vblank=')[1]) for s in want),
            'no stop'))
    pace = next((ln for ln in rec if ln.startswith('report AlleyCat: pace: ')), None)
    rate = next((ln for ln in rec if ln.startswith('report AlleyCat: rate: ')), None)
    if not pace or not rate:
        out.append('FAIL %s: no pace or rate line' % name)
        return out, True
    waits, spins, dropped = per_row(pace, 'waits'), per_row(pace, 'spins'), per_row(pace, 'dropped')
    if plant == 'dropped' and name == ROUTE[0][0]:
        dropped[0] += 1
    parts = re.split(r' (?=(?:%s) real=)' % '|'.join(ROWS), rate.split('rate: ', 1)[1])
    by = {p.split()[0]: p for p in parts}
    speed = []
    for k, row in enumerate(ROWS):
        if waits[k]:
            speed.append('%s %d waits, %.1f%% ahead, %d dropped' % (
                row, waits[k], 100.0 * spins[k] / waits[k], dropped[k]))
    if any(dropped):
        out.append('FAIL %s speed: %s: cycles dropped, the load is over 100%%' % (
            name, '; '.join(speed)))
        fail = True
    else:
        out.append('ok   %s speed: %s' % (name, '; '.join(speed)))
    pacing = []
    for row in ('alley', 'room', 'fishbowl'):
        real, passes = field(by[row], 'real'), field(by[row], 'passes')
        if real:
            pacing.append('%s %.2f passes a frame over %.0f frames' % (row, passes * FRAME / real,
                                                                        real / FRAME))
    out.append('     %s pacing: %s (the reference\'s rooms: 16.0-18.28, its alley 18.24-20.84, its '
               'fishbowl 19.7, 15-23)' % (name, '; '.join(pacing)))
    return out, fail


def main(argv):
    if argv[:1] == ['--list']:
        for name, goals, maxvbi in ROUTE:
            print(name, ','.join(goals), maxvbi)
        return 0
    if not argv or not ROUTE:
        print(__doc__ if not argv else 'amiga_route_check: the route table is empty')
        return 2
    plant = argv[argv.index('--plant') + 1] if '--plant' in argv else None
    fail = False
    for name, goals, maxvbi in ROUTE:
        lines, f = judge(argv[0], name, goals, plant)
        for ln in lines:
            print(ln)
        fail |= f
    return 1 if fail else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
