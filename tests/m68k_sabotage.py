#!/usr/bin/env python3
"""Sabotage the 68000 checks (lesson 41): each plant puts one fault into the lowering, the
emission, the interrupt proof or a generated file, and the check named with it must fail.
Exit 1 if a plant passes unnoticed (`make test-m68k` runs the lowering plants, `make
test-blocks` the program plants, `make gen-check` the generation and guardrail plants).

Checks, each reduced for its plants:
  forms    tests/m68k_diff.py forms corpus
  bcd      tests/m68k_diff.py bcd corpus
  blocks   tests/m68k_diff.py blocks corpus (test mode, the T12 forms)
  program  tests/m68k_blocks.py (the generated program)
  gen      translator/gen.py build: generation must fail
  check    translator/check.py on a planted copy of build/gen
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
import m68k_blocks as B  # noqa: E402
import m68k_diff as D  # noqa: E402
from translator import check as K, emit as E, flags as F, gen as G, irq as Q  # noqa: E402
from translator import lower as L  # noqa: E402

real_lower = L.lower
real_c_to_x = F.Mover.c_to_x
real_marks = L.Body.marks
real_unmask = L.UNMASK
real_emit_mover = E.Mover
real_atomic = Q.atomic


def text_plant(fn):
    """Rewrite the main-path lines of every lowering."""
    def lower(i, ctx, fs):
        lw = real_lower(i, ctx, fs)
        lw.out = fn(i, ctx, lw.out)
        return lw
    return lower


def wrong_return_check(i, ctx, out):
    k = next((j for j, ln in enumerate(out) if re.match(r"\tjsr\t[bg]_", ln)), None)
    if k is not None and k + 1 < len(out):
        m = re.match(r"\tcmpi\.b\t#(\$?[0-9a-f]+),d7$", out[k + 1])
        if m:
            v = int(m.group(1).lstrip("$"), 16 if "$" in m.group(1) else 10) ^ 1
            out = out[:k + 1] + [f"\tcmpi.b\t#${v:x},d7"] + out[k + 2:]
    return out


def wrong_chain(i, ctx, out):
    if i.mnem != "RTS" or ctx.depth != 2:
        return out
    return [re.sub(r"cmp\.w\t#\$([0-9a-f]+),d7",
                   lambda m: f"cmp.w\t#${int(m.group(1), 16) ^ 1:x},d7", ln) for ln in out]


def wrong_opcode_check(i, ctx, out):
    if not ctx.opcode_check:
        return out
    a, v = ctx.opcode_check
    return [ln.replace(f"cmpi.b\t#{L.hx(v)},", f"cmpi.b\t#{L.hx(v ^ 0xFF)},") for ln in out]


def binary_decimal(i, ctx, fs):
    if ctx.d == 1:
        ctx.d = 0
    return real_lower(i, ctx, fs)


class NoCanonical(F.Mover):
    def canonical(self, flags) -> None:
        return None


@contextlib.contextmanager
def patched(target, name, value):
    old = getattr(target, name)
    setattr(target, name, value)
    try:
        yield
    finally:
        setattr(target, name, old)


PLANTS = [
    ("carry-polarity", "forms", "C into X with the other polarity",
     lambda: patched(F.Mover, "c_to_x", lambda self, want=True, tmp="d7":
                     real_c_to_x(self, not want, tmp))),
    ("marks-dropped", "forms", "no dirty marks after display stores (T9)",
     lambda: patched(L.Body, "marks", lambda self, k: None)),
    ("unmask-dropped", "forms", "a masked shift never unmasks (T13)",
     lambda: patched(L, "UNMASK", "nop")),
    ("decimal-binary", "bcd", "a static decimal ADC/SBC lowered binary (T7)",
     lambda: patched(L, "lower", binary_decimal)),
    ("opcode-check", "blocks", "a writer's opcode check compares another value (T12)",
     lambda: patched(L, "lower", text_plant(wrong_opcode_check))),
    ("return-check", "program", "a JSR's return check compares another low byte (T10)",
     lambda: patched(L, "lower", text_plant(wrong_return_check))),
    ("dispatch-chain", "program", "a depth-2 RTS compares other targets (T11)",
     lambda: patched(L, "lower", text_plant(wrong_chain))),
    ("leader-flags", "program", "no flags brought home at a fall-through into a leader (T6)",
     lambda: patched(E, "Mover", NoCanonical)),
    ("no-mask", "gen", "the RTCLOK shifts lowered without the mask (T13)",
     lambda: patched(Q, "atomic", lambda prog, n="game": set())),
]

CHECK_PLANTS = ("body-edit", "stale-inputs", "xy-word-write", "xy-moveq", "cpu-directive")


def quiet(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            return fn(*a), buf.getvalue()
        except SystemExit as e:
            return int(e.code or 0), buf.getvalue()


def run_check(kind: str, capdir: Path, survey: Path, tmp: Path) -> tuple[bool, str]:
    """True when the check fails, as a plant needs it to."""
    if kind == "forms":
        rc, out = quiet(D.main, ["--corpus", "forms", "--forms", "8", "--tmp",
                                 str(tmp / "diff")])
    elif kind == "bcd":
        rc, out = quiet(D.main, ["--corpus", "bcd", "--bcd-step", "7", "--tmp",
                                 str(tmp / "diff")])
    elif kind == "blocks":
        rc, out = quiet(D.main, [str(capdir), "--corpus", "blocks", "--blocks", "2", "--tmp",
                                 str(tmp / "diff")])
    elif kind == "program":
        rc, out = quiet(B.main, [str(capdir), str(survey), "--per", "2", "--limit", "800",
                                 "--tmp", str(tmp / "blocks")])
    elif kind == "gen":
        try:
            quiet(G.build, capdir, tmp / "gen")
        except Q.IrqError as e:
            return True, f"IrqError: {e}"
        return False, "generation passed"
    else:
        raise ValueError(kind)
    lines = [ln for ln in out.splitlines() if ln.strip()]
    first = next((ln for ln in lines if ln.startswith(("MISMATCH", "blocks: FAIL no",
                                                       "m68k: FAIL"))), lines[-1] if lines else "")
    return rc != 0, first


def check_plant(name: str, capdir: Path, tmp: Path) -> tuple[bool, str]:
    if name in ("xy-word-write", "xy-moveq", "cpu-directive"):
        text = {"xy-word-write": "g_0000:\n\tmove.w\td6,d1\n", "xy-moveq": "\tmoveq\t#0,d2\n",
                "cpu-directive": "\tmachine\t68020\n"}[name]
        bad = K.lint_text("plant.s", text)
        return bool(bad), bad[0] if bad else "lint passed"
    out = tmp / f"gen-{name}"
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(G.OUT, out)
    f = out / "game.s"
    data = f.read_bytes()
    if name == "body-edit":
        data = data.replace(b"\tmoveq\t#0,d0\n", b"\tmoveq\t#1,d0\n", 1)
    else:
        lines = data.split(b"\n")
        lines[2] = b"; inputs " + b"0" * 64
        data = b"\n".join(lines)
    f.write_bytes(data)
    bad = K.check_gen(capdir, False, out)
    return bool(bad), bad[0] if bad else "check passed"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capdir", type=Path)
    ap.add_argument("survey", type=Path)
    ap.add_argument("--only", choices=("lowering", "program", "gen"), action="append",
                    help="lowering: forms, bcd, blocks; program; gen: gen and check")
    a = ap.parse_args(argv)
    groups = set(a.only or ("lowering", "program", "gen"))
    group = {"forms": "lowering", "bcd": "lowering", "blocks": "lowering",
             "program": "program", "gen": "gen"}
    caught = total = 0
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        for name, kind, what, plant in PLANTS:
            if group[kind] not in groups:
                continue
            total += 1
            with plant():
                try:
                    ok, why = run_check(kind, a.capdir, a.survey, tmp)
                except Exception as e:          # noqa: BLE001 (a plant that breaks the check)
                    ok, why = False, f"the check raised {type(e).__name__}: {e}"
            caught += ok
            print(f"m68k-sabotage: {'caught' if ok else 'MISSED'} {name} ({kind}: {what}): "
                  f"{why[:160]}")
        if "gen" in groups:
            for name in CHECK_PLANTS:
                total += 1
                ok, why = check_plant(name, a.capdir, tmp)
                caught += ok
                print(f"m68k-sabotage: {'caught' if ok else 'MISSED'} {name} (check): "
                      f"{why[:160]}")
    print(f"m68k-sabotage: {caught} of {total} plants caught")
    return 0 if caught == total else 1


if __name__ == "__main__":
    sys.exit(main())
