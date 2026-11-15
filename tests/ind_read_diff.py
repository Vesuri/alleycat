#!/usr/bin/env python3
"""rt_ind_r8 (src/runtime/entries.s) on the host 68000 core against T8's rule for a (zp),Y read
at $C000 and above (make test-amiga, docs/runtime.md "The chip registers").

The entry is cut from entries.s and assembled alone (tests/m68k_core.py's vasm -m68000), with
rt_chip_rx, stop_access and the stop's text at fixed addresses that end the run. Every address
from $C000 to $FFFF is read once, with d6's high word, the other registers and guest memory at
random. Against the rule:

- $E000-$E3FF, the OS character set (O9), which the cold start puts in guest memory: the entry
  returns with guest memory's byte in d7.b, the registers but d6, d7, a0 and a1 kept;
- the chip page, $D000-$D7FF: it jumps to rt_chip_rx with the address in d6.w, the registers
  but a0 and a1 kept;
- any other address: it jumps to stop_access with the address in a0.w and the ROM read's text
  in a1.

--plant NAME: the entry with one deliberate error; the run must then fail (--expect-fail).

usage: ind_read_diff.py [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "ind-read: ok (...)" or "ind-read: FAIL ...".
"""
from __future__ import annotations

import argparse
import random
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import m68k_core as M  # noqa: E402

ENTRIES = REPO / "src/runtime/entries.s"

CODE, CHIP_RX, STOP, TEXT, STACK = 0x1000, 0x3000, 0x3010, 0x3100, 0x1F000
GUEST = 0x40000

PLANTS = {
    "font-top": ("\tcmpi.w\t#$e400,d6\n", "\tcmpi.w\t#$e800,d6\n"),
    "font-base": ("\tcmpi.w\t#$e000,d6\n", "\tcmpi.w\t#$d800,d6\n"),
    "unbiased": ("\teori.w\t#$8000,d6\n", ""),
    "no-chip": ("\tbcs.w\trt_chip_rx\n", "\tbcs.s\t.rom\n"),
    "no-stop": ("\tbcc.s\t.rom\n", "\tnop\n"),
}

KEPT = ("d0", "d1", "d2", "d3", "d4", "d5", "a2", "a3", "a4", "a5", "a6")


def entry_text(plant: str | None) -> str:
    src = ENTRIES.read_text()
    a = src.index("rt_ind_r8:\n")
    end = "\tbra.w\tstop_access\n"
    text = src[a:src.index(end, a) + len(end)]
    if plant:
        old, new = PLANTS[plant]
        if text.count(old) != 1:
            raise SystemExit(f"ind-read: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    return text


def program(plant: str | None, tmp: Path) -> tuple[bytes, int]:
    head = "\n".join(f"{n}\tequ\t${v:x}" for n, v in (
        ("rt_chip_rx", CHIP_RX), ("stop_access", STOP), ("stop_text5", TEXT)))
    src = f"{head}\n\torg\t${CODE:x}\nstart:\tjsr\trt_ind_r8\ndone:\tnop\n{entry_text(plant)}"
    code = M.assemble(src, tmp / "ind_read.bin")
    done = code.index(b"\x4e\x71")
    if done not in (4, 6):
        raise SystemExit(f"ind-read: FAIL the call's return at {done}")
    return code, CODE + done


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=23)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"ind-read: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        code, done = program(a.plant, Path(td))
    c = M.Core()
    c.map(0, 0x40000)
    c.map(GUEST, 0x10000)
    c.write(CODE, code)
    mem = bytes(rng.getrandbits(8) for _ in range(0x10000))
    c.write(GUEST, mem)
    for stop in (done, CHIP_RX, STOP):
        c.stubs[stop] = lambda core: True
    bad: list[str] = []
    n = {"font": 0, "chip": 0, "stops": 0, "bad": 0}

    for addr in range(0xC000, 0x10000):
        regs = {r: rng.getrandbits(32) for r in KEPT + ("d6", "d7", "a0", "a1")}
        regs["a6"] = GUEST + 0x8000
        regs["d6"] = (regs["d6"] & 0xFFFF0000) | addr
        for r, v in regs.items():
            c.w(r, v)
        fault = c.run(CODE, 0xFFFFF0, sr=0x2000, sp=STACK)
        pc = c.r("pc")
        got = []
        if fault and not fault.startswith("stopped at"):
            got.append(f"fault {fault}")
        kept = KEPT
        if 0xE000 <= addr < 0xE400:
            n["font"] += 1
            if pc != done:
                got.append(f"ended at ${pc:X}, not the return")
            elif c.r("d7") & 0xFF != mem[addr]:
                got.append(f"d7.b ${c.r('d7') & 0xFF:02X}, want ${mem[addr]:02X}")
            want_sp = STACK
        elif 0xD000 <= addr < 0xD800:
            n["chip"] += 1
            if pc != CHIP_RX:
                got.append(f"ended at ${pc:X}, not rt_chip_rx")
            elif c.r("d6") & 0xFFFF != addr:
                got.append(f"d6.w ${c.r('d6') & 0xFFFF:04X}")
            kept = KEPT + ("d6", "d7")
            want_sp = STACK - 4
        else:
            n["stops"] += 1
            if pc != STOP:
                got.append(f"ended at ${pc:X}, not stop_access")
            elif c.r("a0") & 0xFFFF != addr or c.r("a1") != TEXT:
                got.append(f"a0 ${c.r('a0'):08X} a1 ${c.r('a1'):08X}")
            kept = KEPT + ("d7",)
            want_sp = STACK - 4
        for r in kept:
            if c.r(r) != regs[r]:
                got.append(f"{r} ${c.r(r):08X}, was ${regs[r]:08X}")
        if c.r("a7") != want_sp:
            got.append(f"a7 ${c.r('a7'):X}, want ${want_sp:X}")
        if got:
            n["bad"] += 1
            if len(bad) < 8:
                bad.append(f"${addr:04X}: " + "; ".join(got))

    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    for b in bad:
        print(f"ind-read: {b}")
    if bytes(c.read(GUEST, 0x10000)) != mem:
        print("ind-read: guest memory changed")
        n["bad"] += 1
    ok = n["bad"] == 0
    if a.expect_fail:
        print(f"ind-read: {'FAIL the plant ' + a.plant + ' passed' if ok else 'ok, the plant ' + a.plant + ' failed'} ({summary})")
        return 1 if ok else 0
    print(f"ind-read: {'ok' if ok else 'FAIL'} ({summary})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
