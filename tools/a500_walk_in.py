#!/usr/bin/env python3
"""Measure the automatic alley walk-in in physical fields, with the stick centred.

Run as a DRIVER of amiga/diag_run.sh. OUT is a text record. With --profile FILE,
trace 50 fields starting 60 fields after the first alley list. Use the unprofiled
run for the timing comparison, especially on a 68020 (docs/amiga-build.md).
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

import a500_tape as a
from a500_profile import sample

START_FIELDS = 80
WALK_CENTRE = 0x78         # $9912's initial walk-in target, reached at $64BB
ALLEY_DLIS = 25           # the alley display list's requests, before gameplay changes it


def measure(tape, trace):
    g = tape.g
    if tape.run(0, ("title", 0), 2000) < 0 or "title" not in tape.reached:
        return False
    g.cmd("delete")
    g.cmd("monitor fields 90", timeout=120)
    guest = g.value("*(unsigned int *)&rt_guest") & 0xFFFFFFFF
    shown = "g_presentStats.shown"
    sprite = f"g_present.sprites[{shown}]"
    counters = {
        "vbi": "g_vbiCount",
        "x": f"*(unsigned char *){guest + 0x9987}",
        "walk": f"*(unsigned char *){guest + 0x990F}",
        "passes": "rt_passes[0]",
        "waits": "g_pace.waits[0]",
        "spins": "g_pace.spins[0]",
        "drops": "g_pace.dropped[0]",
        "builds": "g_presentStats.frames",
        "converted": "g_presentStats.converted",
        "dlis": f"((unsigned char *)&'(anonymous namespace)::s_listDlis')[{shown}]",
        "sprpos": f"{sprite}[0]",
        "sprctl": f"{sprite}[1]",
    }
    field = 0
    first = centre = displayed = None
    tape.send("key", f"{a.CONSOLE['start']:02x}", True)
    while field < 2600:
        now = sample(g, counters)
        # The Copper latched this list at the sync. Convert its sprite 0 HSTART
        # back to the guest's HPOS (present.cpp: HSTART = 2*HPOS + 40).
        hstart = (now["sprpos"] & 255) * 2 + (now["sprctl"] & 1)
        shown_x = (hstart - 40) // 2 if hstart else -1
        tape.log(f"field={field} " + " ".join(f"{k}={v}" for k, v in now.items()) +
                 f" shown_x={shown_x}")
        if first is None and now["dlis"] == ALLEY_DLIS and now["walk"] == 1:
            first = field
            tape.log(f"first alley list field={field}")
        if first is not None:
            if centre is None and not now["walk"] and now["x"] == WALK_CENTRE:
                centre = field
                tape.log(f"guest walk-in complete field={field} elapsed={field - first}")
            if displayed is None and shown_x == WALK_CENTRE and now["x"] == WALK_CENTRE:
                displayed = field
                tape.log(f"sprite at centre field={field} elapsed={field - first}")
            if centre is not None and displayed is not None:
                return True
            if trace is not None and field == first + 60:
                g.cmd(f'monitor profile 50 "" "{trace}"', timeout=180)
                field += 50
                continue
        if field == START_FIELDS:
            tape.send("key", f"{a.CONSOLE['start']:02x}", False)
        near = first is None or field - first < 60 or now["x"] >= 100
        step = 1 if near else 10
        if field < START_FIELDS:
            step = min(step, START_FIELDS - field)
        g.cmd(f"monitor fields {step}", timeout=120)
        field += step
    tape.log("missed walk-in completion")
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--profile", type=Path)
    args = parser.parse_args()
    run = Path(os.environ["ALLEYCAT_RUN"]).resolve()
    g = a.Gdb(int(os.environ["DEBUG_PORT"]), str(run), os.environ["ALLEYCAT_ELF"],
              os.environ.get("GDB", "m68k-amiga-elf-gdb"))
    a.require_harness(g, "key", "input", "fields", "exact-fields", "gapless-profile")
    with args.out.open("w") as out:
        tape = a.Tape(g, a.states(), [], ["title"], out)
        ok = measure(tape, args.profile)
        tape.quit(run)
    quit_file = run / "dh1/quit.txt"
    return 0 if ok and quit_file.exists() and quit_file.read_text().split()[-1:] == ["0"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
