#!/usr/bin/env python3
"""How often a DLI repeats (docs/translator-design.md T17 point 5): on each reference directory
with the DLI traces (tests/dli_trace.py, as `make test-present` uses them), each DLI's A500 steps
by the timing model against those of the previous frame's DLI at the same index. Prints the DLIs
compared and those whose steps are equal.

usage: tools/dli_repeat.py REFDIR...   (e.g. tmp/present/ref-random-121 tmp/present/ref-keys)
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
import dli_trace as T  # noqa: E402
from dli_timing import memory  # noqa: E402


def repeats(refdir: str) -> tuple[int, int]:
    mem = memory(refdir)
    frames = T.load(refdir)
    wv, _ = T.writes(refdir)
    prev = None
    same = total = 0
    for fr in sorted(frames):
        cur = []
        for ins in frames[fr].dlis:
            try:
                _, a500, _ = T.steps(mem, ins, wv, fr)
            except SystemExit:          # a DLI the timing model leaves out: never equal
                a500 = None
            cur.append(a500)
        if prev is not None:
            for k, s in enumerate(cur):
                total += 1
                if k < len(prev) and s is not None and s == prev[k]:
                    same += 1
        prev = cur
    return total, same


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    for refdir in argv:
        total, same = repeats(refdir)
        print(f"dli-repeat: {refdir}: {total} DLIs, {same} repeat the previous frame's "
              f"({100 * same / max(1, total):.1f}%)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
