#!/usr/bin/env python3
"""Write a seeded random-joystick input script for refrun (docs/reference-loop.md).

Usage: tools/atari800/random_tape.py SEED UNTIL > TAPE

The policy is open loop, so the seed alone fixes the tape: START 90 frames into the title
(as the boot tape), then from play+4 a joystick direction and the trigger (pressed one time in
three), each held 5-60 frames, until play+UNTIL, where both are released. Which screens a seed reaches is found by
running its tape; the tapes in reference/input/ name the seed and the length they were made
with, and make test-ref checks that each reaches its states.
"""
import random
import sys

DIRS = ['centre', 'up', 'down', 'left', 'right', 'upleft', 'upright', 'downleft', 'downright']


def tape(seed, until):
    rnd = random.Random(seed)
    lines = ['title+90 start down', 'title+94 start up']
    held = {'joy0': 'centre', 'trig0': 'up'}
    frame, n = 4, 0                  # frames after play
    while frame < until:
        if n <= 0:
            for control, value in (('joy0', rnd.choice(DIRS)),
                                   ('trig0', rnd.choice(['up', 'up', 'down']))):
                if held[control] != value:
                    held[control] = value
                    lines.append(f'play+{frame} {control} {value}')
            n = rnd.randint(5, 60)
        frame += 1
        n -= 1
    for control, value in (('joy0', 'centre'), ('trig0', 'up')):   # release at the end
        if held[control] != value:
            lines.append(f'play+{until} {control} {value}')
    return lines


def main(argv):
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 3
    seed, until = int(argv[1]), int(argv[2])
    print(f'# random_tape.py {seed} {until}')
    print('\n'.join(tape(seed, until)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
