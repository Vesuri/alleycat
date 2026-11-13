#!/usr/bin/env python3
"""Hold the Amiga boot probe against the reference (make test-amiga, docs/runtime.md).

Usage: tools/amiga_boot_check.py REFDIR AMIGADIR GDBLOG [--sabotage NAME]

REFDIR holds refrun dumps of boot-loader and game-entry (reference/states.txt). AMIGADIR holds
amiga/boot.gdb's dumps of the guest memory at the same two states, and GDBLOG its records
(ALLEYCAT_STATE: A, X, Y, S, D and I, the vertical blanks and RTCLOK; ALLEYCAT_RUN: the
vertical blanks and RTCLOK at the first return from the game's frame wait; ALLEYCAT_END: the next
stop). Both states must be recorded, and at each:

- the 48 KB of RAM equal the reference's under tools/runtime_image.py's rule: a differing byte
  passes only inside a named OS range and only if the reference's writer is OS ROM code or an
  interrupt push (its OS_RANGES, its compare);
- A, X, Y and S equal the reference's, and D and I equal its P's.

boot-loader checks the runtime's OS cold start and disk boot (src/runtime/os.cpp); game-entry
the translated boot loader and mover with SIOV served from the ATR. From game-entry the game
waits for RTCLOK+2 to change, so the run on checks the VBI's delivery: the wait must return,
RTCLOK must have advanced by the vertical blanks counted there, at least one (every VBI runs
the OS's VBI once; tests/os_diff.py holds what it does), and the run must go on to a stop.
Later the game writes RTCLOK itself, so the count stops at the wait. The other flags are not
compared: the generated program keeps only the flags live at a leader (T6), and make test-host
compares those.

--sabotage applies one deliberate error to the Amiga side, so the check's control fails.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime_image as R  # noqa: E402

STATES = ("boot-loader", "game-entry")
RECORD = re.compile(r"^ALLEYCAT_STATE (\S+) a=(..) x=(..) y=(..) s=(..) d=(\d) i=(\d) "
                    r"vblanks=(\d+) rtclok=(\w{6})$")
RUN = re.compile(r"^ALLEYCAT_RUN vblanks=(\d+) rtclok=(\w{6})$")
END = re.compile(r"^ALLEYCAT_END vblanks=(\d+) kind=(\d+)(?: name=(.*))?$")
SABOTAGES = ("tabmap", "sector", "coldst", "x", "vbi")


def sabotage(name, dumps, regs):
    """One error on the Amiga side, each of a kind the check must catch."""
    if name == "tabmap":        # a cold-start constant the game reads (lives, TABMAP)
        for st in STATES:
            dumps[st][0x02A5] ^= 0x01
    elif name == "sector":      # one moved sector of the game shifted by a byte
        m = dumps["game-entry"]
        m[0x1B00:0x1B80] = m[0x1B01:0x1B81]
    elif name == "coldst":      # an OS byte the loader's exit writes (COLDST := 0)
        dumps["game-entry"][0x0244] ^= 0xFF
    elif name == "x":
        regs["game-entry"]["X"] ^= 0x01
    elif name == "vbi":         # one VBI that did not advance RTCLOK
        regs["run"]["rtclok"] -= 1


def main(argv):
    args = argv[1:]
    sab = None
    if "--sabotage" in args:
        i = args.index("--sabotage")
        sab = args[i + 1] if i + 1 < len(args) else None
        del args[i:i + 2]
        if sab not in SABOTAGES:
            print(f"amiga_boot_check: --sabotage takes one of {', '.join(SABOTAGES)}",
                  file=sys.stderr)
            return 3
    if len(args) != 3:
        print(__doc__, file=sys.stderr)
        return 3
    refdir, amigadir, log = Path(args[0]), Path(args[1]), Path(args[2])
    regs = {}
    for ln in log.read_text(errors="replace").splitlines():
        m, r, e = RECORD.match(ln.strip()), RUN.match(ln.strip()), END.match(ln.strip())
        if m:
            a, x, y, s = (int(m.group(k), 16) for k in range(2, 6))
            regs[m.group(1)] = {"A": a, "X": x, "Y": y, "S": s,
                                "D": int(m.group(6)), "I": int(m.group(7)),
                                "vblanks": int(m.group(8)), "rtclok": int(m.group(9), 16)}
        elif r:
            regs["run"] = {"vblanks": int(r.group(1)), "rtclok": int(r.group(2), 16)}
        elif e:
            regs["end"] = {"vblanks": int(e.group(1)), "kind": int(e.group(2)),
                           "name": e.group(3) or ""}
        elif ln.startswith("ALLEYCAT_"):
            print(f"amiga_boot_check: the probe recorded {ln.strip()}")
    missing = [st for st in STATES + ("run", "end") if st not in regs]
    if missing:
        print(f"amiga_boot_check: FAIL the probe did not reach {', '.join(missing)}")
        return 1
    dumps, refs = {}, {}
    for st in STATES:
        d = (amigadir / f"{st}.bin").read_bytes()
        if len(d) != 0x10000:
            print(f"amiga_boot_check: FAIL {amigadir}/{st}.bin is not 64 KB")
            return 1
        dumps[st] = bytearray(d)
        refs[st] = R.read_dump(refdir, st)
    if sab:
        sabotage(sab, dumps, regs)
    bad = 0
    for st in STATES:
        ram, writer, cpu = refs[st]
        want = dict(cpu)
        want["D"], want["I"] = cpu["P"] >> 3 & 1, cpu["P"] >> 2 & 1
        got = {k: regs[st][k] for k in ("A", "X", "Y", "S", "D", "I")}
        n = R.compare(st, dumps[st], ram, writer, got, want)
        print(f"{st}: {'equal' if not n else f'{n} differences'} outside the named OS ranges; "
              + " ".join(f"{k}=${v:02X}" for k, v in got.items()))
        bad += n
    g, r, e = regs["game-entry"], regs["run"], regs["end"]
    vb = r["vblanks"] - g["vblanks"]
    clock = (r["rtclok"] - g["rtclok"]) & 0xFFFFFF
    print(f"run: from game-entry to the frame wait's return {vb} vertical blanks, RTCLOK "
          f"+{clock}; then {e['vblanks'] - r['vblanks']} more to stop kind {e['kind']} {e['name']}")
    if vb < 1 or clock != vb:
        print("amiga_boot_check: FAIL RTCLOK did not advance once per vertical blank")
        bad += 1
    if bad:
        print(f"amiga_boot_check: FAIL, {bad} differences not accounted for")
        return 1
    print("amiga_boot_check: ok, the Amiga's boot equals the reference at boot-loader and "
          "game-entry outside the named OS ranges")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
