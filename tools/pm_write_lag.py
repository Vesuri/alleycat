#!/usr/bin/env python3
"""How late the guest time of an HPOS or SIZE write is on the A500 (docs/runtime.md, "The
presenter"; src/runtime/clock.cpp, rt_present_pm).

Usage: tools/pm_write_lag.py [CAPDIR]   (default tmp/map/image, make map)

rt_present_pm places main code's write at a5's guest time, which is its block's end (a5 counts
each block's 6502 cycles at its leader, translator/clock.py). This prints, for every main-code
store whose absolute operand is HPOSP0-SIZEM ($D000-$D00C, indexed included), the cycles its
block still counts after it (Clock.remaining), the largest of them, and that times the largest
pacing K of clock.cpp in machine cycles, against a scanline's 114.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from translator import emit, image  # noqa: E402
from translator.gen import cpu  # noqa: E402

LINE = 114


def main(argv):
    cap = Path(argv[1]) if len(argv) > 1 else ROOT / "tmp/map/image"
    prog = emit.Program(image.load(cap), entry_p=cpu(cap / image.STATES["game"])["P"])
    ks = re.findall(r"kK\w+ = (\d+)", (ROOT / "src/runtime/clock.cpp").read_text())
    kmax = max(int(k) for k in ks) / 65536
    worst = 0
    for n in image.IMAGES:
        c, ins = prog.clock[n], prog.cfgs[n].insns
        rows = sorted((left, a) for a, left in c.remaining.items()
                      if ins[a].mnem in ("STA", "STX", "STY") and ins[a].mode in ("abs", "abx", "aby")
                      and 0xD000 <= ins[a].operand <= 0xD00C)
        print(f"{n}: {len(rows)} HPOS and SIZE stores in main code"
              + (f", the most cycles after one {rows[-1][0]} (${rows[-1][1]:04X})" if rows else ""))
        if rows:
            worst = max(worst, rows[-1][0])
    lag = worst * kmax
    print(f"pm_write_lag: at most {worst} counted cycles, {lag:.0f} machine cycles at K {kmax:.3f}, "
          f"{'under' if lag < LINE else 'NOT under'} a scanline of {LINE}")
    return 0 if lag < LINE else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
