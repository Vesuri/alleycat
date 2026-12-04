#!/usr/bin/env python3
"""The DLI cache's rule for RANDOM (translator/emit.py dli_bound, translator/dlipath.py; make
test-blocks, docs/translator-design.md T17 point 5) on small handlers written here.

Each handler is 6502 code at $4000 that ends at an RTI, decoded (translator/decode.py) and run
through dli_bound with every instruction costing 0. The rule: RANDOM, read by LDA at a constant
address, may sit in a register, set N and Z (until an instruction sets them again), be combined
once by AND, ORA or EOR with a constant or a byte at a constant address that the handler never
stores, and be stored to a POKEY sound register (translator/chips.py DLI_SOUND), in one form on
every path that reaches that store. Any other use refuses the handler (dlipath.Unbounded): a
branch on the flags it set, a push of it or of the flags, an index or address from it, another
op, a second combination, a byte of unknown address, a byte the handler stores, a store of it
elsewhere (memory, a timed register), and a sound store that gets it on some paths only. Each
case below is a handler and its verdict: the stores of RANDOM's value and their forms
(emit.random_form), or a refusal and the words its reason holds.

--plant NAME: dlipath.py or emit.py with one deliberate error; the run must then fail
(--expect-fail), and stops at the first case that does.

usage: dli_bound_check.py [--plant NAME] [--expect-fail]
Last line "dli-bound: ok (...)" or "dli-bound: FAIL ...".
"""
from __future__ import annotations

import argparse
import importlib
import sys
import types
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from translator import decode as DC  # noqa: E402

BASE = 0x4000

# (name, the handler's bytes before its RTI, the verdict): a dict {store's offset: form}, or a
# refusal's words
CASES = [
    ("alone", "AD 0A D2  8D 02 D2", {3: (1, None)}),
    ("and-abs", "AD 0A D2  2D 29 85  8D 02 D2", {6: (2, ("abs", 0x8529))}),
    ("ora-imm", "AD 0A D2  09 0F  8D 03 D2", {5: (3, ("imm", 0x0F))}),
    ("eor-zp", "AD 0A D2  45 80  8D 04 D2", {5: (4, ("abs", 0x80))}),
    ("in-y", "AD 0A D2  A8  8C 06 D2", {4: (1, None)}),
    ("two-stores", "AD 0A D2  8D 02 D2  8D 06 D2", {3: (1, None), 6: (1, None)}),
    ("flags-reset", "AD 0A D2  8D 02 D2  EE A8 02  D0 00", {3: (1, None)}),
    ("discarded", "AD 0A D2  A9 00  8D 02 D2", {}),
    ("plain-sound", "AD 28 85  8D 03 D2", {}),
    ("branch", "AD 0A D2  F0 00", "in br"),
    ("store-ram", "AD 0A D2  8D 00 06", "stored other than"),
    ("store-timed", "AD 0A D2  8D 1A D0", "stored other than"),
    ("push", "AD 0A D2  48  68", "stored"),
    ("push-flags", "AD 0A D2  08  28", "in zext"),
    ("index", "AD 0A D2  AA  BD 00 90", "in zext"),
    ("adc", "AD 0A D2  18  69 01  8D 02 D2", "RANDOM's value in"),
    ("compare", "AD 0A D2  C9 03", "in sub"),
    ("two-ops", "AD 0A D2  29 03  09 01  8D 02 D2", "in a second"),
    ("unknown-byte", "AD 0A D2  3D 00 90  8D 02 D2", "unknown address"),
    ("stored-byte", "AD 0A D2  2D 29 85  8D 02 D2  EE 29 85", "which the handler stores"),
    ("some-paths", "AE 00 90  F0 03  AD 0A D2  8D 02 D2", "on some paths only"),
    ("two-forms", "AD 0A D2  AE 00 90  F0 02  29 0F  8D 02 D2", "two forms"),
    ("flags-other", "AD 0A D2  2D 29 85  8D 02 D2  AE 00 90  F0 00", {6: (2, ("abs", 0x8529))}),
]

# a plant: (file, old, new) in translator/dlipath.py ("d") or translator/emit.py ("e")
PLANTS = {
    "flags": ("d", 'flags = {**flags, **{f: FLAG_RANDOM for f in FLAG_KINDS["nz"]}}',
              'flags = {**flags, **{f: None for f in FLAG_KINDS["nz"]}}'),
    "second-op": ("d", "if r.op is not None or not isinstance(o, (int, Mem)):",
                  "if not isinstance(o, (int, Mem)):"),
    "operand": ("d", '("abs", o.addr))', '("abs", o.addr + 1))'),
    "store": ("e", 'if ea is None or not chips.in_chips(ea) or chip_entry(ea, "w") not in '
                   'chips.DLI_SOUND:', "if ea is None:"),
    "stored-byte": ("e", 'if v.src and v.src[0] == "abs" and any(', 'if False and any('),
    "paths": ("e", "if len(forms) > 1 or a in plain:", "if False:"),
}


def modules(plant: str | None):
    """translator.dlipath and translator.emit, one of them with the plant."""
    import translator.dlipath as dlipath
    import translator.emit as emit
    if not plant:
        return dlipath, emit
    where, old, new = PLANTS[plant]
    mod = dlipath if where == "d" else emit
    text = Path(mod.__file__).read_text()
    if text.count(old) != 1:
        raise SystemExit(f"dli-bound: FAIL the plant's text occurs {text.count(old)} times")
    m = types.ModuleType(mod.__name__)
    m.__file__, m.__package__ = mod.__file__, "translator"
    sys.modules[mod.__name__] = m
    exec(compile(text.replace(old, new), mod.__file__, "exec"), m.__dict__)
    if where == "d":
        # emit's own dlipath: the planted one (emit imports it from the package)
        import translator
        translator.dlipath = m
        emit = importlib.reload(emit)
        return m, emit
    return dlipath, m


def handler(text: str) -> tuple[dict, set]:
    mem = bytearray(0x10000)
    code = bytes.fromhex(text.replace(" ", "")) + b"\x40"     # RTI
    mem[BASE:BASE + len(code)] = code
    insns, a = {}, BASE
    while a < BASE + len(code):
        insns[a] = DC.decode(bytes(mem), a)
        a += insns[a].size
    return insns, set(insns)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"dli-bound: FAIL unknown plant {a.plant}")
    dlipath, emit = modules(a.plant)
    bad = []
    n = {"accepted": 0, "refused": 0}
    for name, text, want in CASES:
        insns, code = handler(text)
        try:
            _, forms = emit.dli_bound(insns, BASE, code, lambda i: 0)
            got = {k - BASE: v for k, v in forms.items()}
            if not isinstance(want, dict):
                bad.append(f"{name}: accepted with {got}, want refused ({want})")
            elif got != want:
                bad.append(f"{name}: forms {got}, want {want}")
            else:
                n["accepted"] += 1
        except dlipath.Unbounded as e:
            if isinstance(want, dict):
                bad.append(f"{name}: refused ({e}), want {want}")
            elif not any(w in str(e) for w in want.split("|")):
                bad.append(f"{name}: refused ({e}), want the words {want!r}")
            else:
                n["refused"] += 1
        if bad and a.expect_fail:
            break
    summary = f"{n['accepted']} accepted, {n['refused']} refused, of {len(CASES)}"
    if a.expect_fail:
        if bad:
            print(f"dli-bound: {bad[0]}")
        print(f"dli-bound: {'ok, the plant fails' if bad else 'FAIL nothing differs'} ({summary})")
        return 0 if bad else 1
    for b in bad:
        print(f"dli-bound: {b}")
    if bad:
        print(f"dli-bound: FAIL {len(bad)} cases ({summary})")
        return 1
    print(f"dli-bound: ok ({summary})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
