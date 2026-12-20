#!/usr/bin/env python3
"""The access log's resolution (src/runtime/accesses.cpp, built for the host with
tests/access_shim.cpp) against each store's call made at once (make test-present, docs/runtime.md
"The access log").

Each case fills guest memory at random and scripts a run of main code's stores into a 64-byte
window (keeps and PM stores, at rising a5, often into the same bytes), with some calls storing
into the window themselves (a DLI's own store, as a full keep list's evaluation makes). The run
is made twice:

- at once: each store's call (keepLogged or collideLogged, at the position the shim's clock
  gives its a5), then the store;
- logged: each store appends its entry (a5, the address, the byte it replaces, the kind) and
  lands, as entries.s's rt_keep and rt_pm_store do; accessResolve then, at a random point in
  the run and at its end, as a clock access or the VBI does. The point's resolution is often an
  interrupt's (accessResolve(true)), and then often between a store's append and its landing,
  where main code stands when rt_keep or rt_pm_store has unmasked the VBI.

The calls must be the same, in the same order, with the same arguments, each finding the window
as the call at once found it; memory must end the same. After main code's resolution the log
is empty; after an interrupt's, it holds the last entry alone, first, when memory still holds
that entry's byte before (its store not landed, or landing the same byte), with that entry's
call not made, and else it is empty.

--plant NAME: accesses.cpp with one deliberate error; the run must then fail (--expect-fail),
and stops at the first case that does.

usage: access_log_diff.py [--cases N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "access-log: ok (...)" or "access-log: FAIL ...".
"""
from __future__ import annotations

import argparse
import ctypes
import random
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src/runtime/accesses.cpp"
SHIM = REPO / "tests/access_shim.cpp"
CALLS, WINDOW, ACCESS_MAX = 1024, 64, 256

PLANTS = {
    "undo-order": ("    for (int i = n - 1; i >= 0; i--) {", "    for (int i = 0; i < n; i++) {"),
    "no-undo": ("        rt_guest[e.addr] = e.before;\n", ""),
    "no-redo": ("        rt_guest[e.addr] = after[i];\n", ""),
    "redo-first": ("        if (e.kind == kAccessKeep)\n            keepLogged(e.addr, at[i].full(), at[i].cycle);\n        else\n            collideLogged(e.addr, at[i].full());\n        rt_guest[e.addr] = after[i];",
                   "        rt_guest[e.addr] = after[i];\n        if (e.kind == kAccessKeep)\n            keepLogged(e.addr, at[i].full(), at[i].cycle);\n        else\n            collideLogged(e.addr, at[i].full());"),
    "position": ("    accessLines(rt_alog, n, at);", "    accessLines(rt_alog + 1, n - 1, at);"),
    "kind": ("        if (e.kind == kAccessKeep)", "        if (e.kind != kAccessPm && e.addr & 1)"),
    "end": ("    rt_alog_end = rt_alog;\n    for", "    for"),
    "last": ("    for (int i = 0; i < n; i++) {\n        const AccessEntry& e", "    for (int i = 0; i < n - 1; i++) {\n        const AccessEntry& e"),
    "hold-none": ("    bool hold = interrupted && rt_guest[held.addr] == held.before;",
                  "    bool hold = false;"),
    "hold-landed": ("    bool hold = interrupted && rt_guest[held.addr] == held.before;",
                    "    bool hold = interrupted;"),
    "hold-main": ("    bool hold = interrupted && rt_guest[held.addr] == held.before;",
                  "    bool hold = rt_guest[held.addr] == held.before;"),
    "hold-first": ("    AccessEntry held = rt_alog[n - 1];", "    AccessEntry held = rt_alog[0];"),
    "hold-end": ("        rt_alog_end = rt_alog + 1;\n", ""),
    "hold-before": ("        held.before = rt_guest[held.addr];", "        (void)0;"),
}


def build(out: Path, plant: str | None) -> ctypes.CDLL:
    src = SRC.read_text()
    if plant:
        old, new = PLANTS[plant]
        if src.count(old) != 1:
            raise SystemExit(f"access-log: FAIL the plant's text occurs {src.count(old)} times")
        src = src.replace(old, new)
    s = out / "accesses.cpp"
    s.write_text(src)
    lib = out / "libaccess.dylib"
    subprocess.run(["clang++", "-std=c++17", "-O1", "-Wall", "-Wextra", "-Werror", "-shared",
                    "-fPIC", "-include", "stdint.h", "-I", str(REPO / "src/runtime"),
                    "-Wno-unused-parameter", "-Wno-unused-function", "-o", str(lib), str(s),
                    str(SHIM)], check=True)
    return ctypes.CDLL(str(lib))


def line_of(a5):
    return (a5 >> 7) % 262       # the shim's clock


def cycle_of(a5):
    return a5 % 114


def mem_at(lib, addr):
    return lib.access_memory().contents[addr]


def held_before(lib, last):
    """Whether memory still holds the byte the last store replaced (the log's last entry),
    so that an interrupt's resolution holds it."""
    k = lib.access_pending()
    return bool(k) and (lib.access_entry(k - 1) & 0xFF) == mem_at(lib, lib.access_entry(k - 1) >> 8)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=600)
    ap.add_argument("--seed", type=int, default=37)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"access-log: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        lib = build(Path(td), a.plant)
        U32, U8 = ctypes.c_uint32, ctypes.c_uint8
        lib.access_reset.argtypes = [U32, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int16)]
        lib.access_store.argtypes = [U32, U32, U32, U8]
        lib.access_append.argtypes = [U32, U32, U32]
        lib.access_land.argtypes = [U32, U8]
        lib.access_entry.restype = U32
        lib.access_direct.argtypes = [U32, U32, U32, U8]
        lib.access_calls.argtypes = [ctypes.POINTER(U32), ctypes.POINTER(U8)]
        lib.access_memory.restype = ctypes.POINTER(U8 * 0x10000)
        n = {"cases": 0, "stores": 0, "resolutions": 0, "pokes": 0, "repeats": 0,
             "interrupts": 0, "interrupts before a landing": 0, "entries held": 0}
        bad: list[str] = []

        def calls():
            c = (U32 * (3 * CALLS))()
            s = (U8 * (WINDOW * CALLS))()
            k = lib.access_calls(c, s)
            return [(tuple(c[3 * i:3 * i + 3]), bytes(s[WINDOW * i:WINDOW * i + WINDOW]))
                    for i in range(k)]

        for case in range(a.cases):
            mem = bytes(rng.getrandbits(8) for _ in range(0x10000))
            base = rng.randrange(0x10000 - WINDOW)
            count = rng.choice((1, 2, rng.randrange(3, 40), rng.randrange(40, ACCESS_MAX + 1)))
            hot = [base + rng.randrange(WINDOW) for _ in range(rng.choice((1, 3, 8, WINDOW)))]
            stores, a5, seen = [], rng.getrandbits(20), set()
            for _ in range(count):
                a5 += rng.randrange(0, 200)
                addr = rng.choice(hot)
                n["repeats"] += addr in seen
                seen.add(addr)
                stores.append((rng.randrange(2), a5 & 0xFFFFFFFF, addr, rng.getrandbits(8)))
            pokes = (ctypes.c_int16 * (2 * CALLS))()
            for i in range(CALLS):
                hit = rng.random() < 0.1
                pokes[2 * i] = rng.randrange(WINDOW) if hit else -1
                pokes[2 * i + 1] = rng.getrandbits(8)
                n["pokes"] += hit and i < count
            # logged, resolved at a random point and at the end (first, as it may make the last
            # store land the byte it replaces, which main code's resolution must not hold)
            same_last = rng.random() < 0.3
            lib.access_reset(base, mem, pokes)
            cut = rng.randrange(count + 1)
            mode = rng.choice(("main", "interrupt", "before a landing", "before a landing"))
            got = []
            for i, s in enumerate(stores):
                if i == cut and mode == "before a landing":
                    # main code between the store's append and its landing: an interrupt's
                    # resolution holds that entry alone, its call not made
                    kind, a5s, addr, v = s
                    lib.access_append(kind, a5s, addr)
                    made = lib.access_calls_made()
                    lib.access_resolve_interrupted()
                    n["resolutions"] += 1
                    n["interrupts"] += 1
                    n["interrupts before a landing"] += 1
                    if lib.access_pending() != 1:
                        got.append(f"{lib.access_pending()} entries left by an interrupt before "
                                   "a landing, want the store's alone")
                    elif lib.access_entry(0) != (addr << 8 | mem_at(lib, addr)):
                        got.append("an interrupt before a landing left another entry")
                    n["entries held"] += lib.access_pending() == 1
                    if any(c[0][2] == addr and c[0][1] == (line_of(a5s) << 8 | cycle_of(a5s))
                           and c[0][0] == kind for c in calls()[made:]):
                        got.append("an interrupt made the call of a store not landed")
                    lib.access_land(addr, v)
                    continue
                if i == cut:
                    last = stores[i - 1] if i else None
                    before = held_before(lib, last)
                    if mode == "interrupt":
                        lib.access_resolve_interrupted()
                        n["interrupts"] += 1
                    else:
                        lib.access_resolve()
                    n["resolutions"] += 1
                    want_left = int(mode == "interrupt" and last is not None and before)
                    n["entries held"] += want_left
                    if lib.access_pending() != want_left:
                        got.append(f"{lib.access_pending()} entries left by a {mode} resolution, "
                                   f"want {want_left}")
                if i == count - 1 and same_last:
                    s = stores[i] = (s[0], s[1], s[2], mem_at(lib, s[2]))
                lib.access_store(*s)
            lib.access_resolve()
            n["resolutions"] += 1
            if lib.access_pending():
                got.append("the log not empty after a resolution")
            have, have_mem = calls(), bytes(lib.access_memory().contents)
            # at once
            lib.access_reset(base, mem, pokes)
            for s in stores:
                lib.access_direct(*s)
            want, want_mem = calls(), bytes(lib.access_memory().contents)
            if len(have) != len(want):
                got.append(f"{len(have)} calls, want {len(want)}")
            for i, (h, w) in enumerate(zip(have, want)):
                if h[0] != w[0]:
                    got.append(f"call {i} {h[0]}, want {w[0]}")
                    break
                if h[1] != w[1]:
                    d = next(j for j in range(WINDOW) if h[1][j] != w[1][j])
                    got.append(f"call {i} found ${base + d:04X} = ${h[1][d]:02X}, want ${w[1][d]:02X}")
                    break
            if have_mem != want_mem:
                d = next(j for j in range(0x10000) if have_mem[j] != want_mem[j])
                got.append(f"memory ${d:04X} = ${have_mem[d]:02X}, want ${want_mem[d]:02X}")
            n["cases"] += 1
            n["stores"] += count
            if got:
                n["bad"] = n.get("bad", 0) + 1
                if len(bad) < 8:
                    bad.append(f"case {case}: {count} stores, resolved at {cut}: " + "; ".join(got))
                if a.expect_fail:
                    break
    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    for b in bad:
        print(f"access-log: {b}")
    print(f"access-log: {summary}")
    nbad = n.get("bad", 0)
    if a.expect_fail:
        print(f"access-log: {'ok, the plant fails' if nbad else 'FAIL nothing differs'} "
              f"(at case {n['cases']})")
        return 0 if nbad else 1
    if nbad:
        print(f"access-log: FAIL ({nbad} cases differ)")
        return 1
    print(f"access-log: ok ({n['cases']} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
