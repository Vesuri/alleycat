#!/usr/bin/env python3
"""Sabotage the 68000 checks (lesson 41): each plant puts one fault into the lowering, the
emission, the interrupt proof, a generated file or the host run's synchronisation, and the
check named with it must fail. Exit 1 if a plant passes unnoticed (`make test-m68k` runs the
lowering plants, `make test-blocks` the program plants, `make gen-check` the generation and
guardrail plants, `make test-host` the host plants).

Checks, each reduced for its plants:
  forms    tests/m68k_diff.py forms corpus
  bcd      tests/m68k_diff.py bcd corpus
  blocks   tests/m68k_diff.py blocks corpus (test mode, the T12 forms)
  program  tests/m68k_blocks.py (the generated program)
  host     tests/m68k_host.py on the boot tape from game-entry (`make test-host`, --host-ref)
  gen      translator/gen.py build: generation must fail
  check    translator/check.py on a planted copy of build/gen
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import io
import random
import re
import shutil
import struct
import sys
import tempfile
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
import m68k_blocks as B  # noqa: E402
import m68k_diff as D  # noqa: E402
import m68k_host as H  # noqa: E402
from translator import check as K, clock as CK, emit as E, flags as F, gen as G, irq as Q  # noqa: E402
from translator import lower as L  # noqa: E402

real_lower = L.lower
real_c_to_x = F.Mover.c_to_x
real_marks = L.Body.marks
real_unmask = L.UNMASK
real_emit_mover = E.Mover
real_atomic = Q.atomic
real_timed = E.Program.timed
real_dli_writes = E.Program.dli_writes
real_poke_write = L.Body.poke_write
real_log = L.Body.log
real_log_sound = L.Body.log_sound
real_cacheable = E.Program.dli_cacheable


def any_return_folds(x, preds, ins):
    """Fold every JSR's return point, also one another path reaches."""
    return x - 3 in ins and ins[x - 3].mnem == "JSR"


def late_read(self, n, a, lines, lab):
    """A clock read's d6 one cycle off."""
    out, cold = real_timed(self, n, a, lines, lab)
    return [re.sub(r"^\tmove\.w\t#(\d+),d6$",
                   lambda m: f"\tmove.w\t#{int(m.group(1)) + 1},d6", ln) for ln in out], cold


def short_bounds(self, n):
    """Each cacheable DLI handler's log bound one less (T17 point 5)."""
    return {h: b - 1 if b > 1 else b for h, b in real_cacheable(self, n).items()}


def late_dli_write(self, n, a, lines):
    """A DLI's timed write's count one cycle off."""
    return [re.sub(r"^\tmove\.w\t#(\d+),d6$",
                   lambda m: f"\tmove.w\t#{int(m.group(1)) + 1},d6", ln)
            for ln in real_dli_writes(self, n, a, lines)]


def late_poke(self, src, indexed):
    self.ctx = dataclasses.replace(self.ctx, poke=self.ctx.poke + 1)
    real_poke_write(self, src, indexed)


def unlogged_index(self, k, op, store):
    """A cacheable DLI handler's indexed reads not logged (T17 point 5)."""
    if k == "index" and not store and self.ctx.log:
        return
    real_log(self, k, op, store)


def unlogged_sound(self, latch):
    """A cacheable DLI handler's sound stores not logged (T17 point 5)."""
    return


def random_kind(self, latch):
    """A store of RANDOM's value logged with the next form's kind (T17 point 5)."""
    if self.ctx.random_store:
        kind, src = self.ctx.random_store
        self.ctx = dataclasses.replace(self.ctx, random_store=(kind % 4 + 1, src))
    real_log_sound(self, latch)


def text_plant(fn):
    """Rewrite the main-path lines of every lowering."""
    def lower(i, ctx, fs):
        lw = real_lower(i, ctx, fs)
        lw.out = fn(i, ctx, lw.out)
        return lw
    return lower


def no_stack_test(i, ctx, out):
    """A pointer store's stack-page test dropped: page one stored (T10)."""
    k = next((j for j, ln in enumerate(out) if ln == "\tcmpi.w\t#$200,d7"), None)
    if k is None or not out[k + 1].startswith("\tbcs.w\t"):
        return out
    return out[:k] + out[k + 2:]


def short_stack_test(i, ctx, out):
    """A pointer store's stack-page test a byte short: $01FF stored (T10)."""
    return [ln.replace("cmpi.w\t#$200,d7", "cmpi.w\t#$1ff,d7") for ln in out]


def cold_plant(fn):
    """Rewrite the cold-path lines of every lowering."""
    def lower(i, ctx, fs):
        lw = real_lower(i, ctx, fs)
        lw.cold = fn(i, ctx, lw.cold)
        return lw
    return lower


def short_pm_range(i, ctx, cold):
    """A pointer store's PM test a page short: no rt_pm_store for $A700-$A7FF (T9)."""
    return [ln.replace("cmpi.w\t#$a800,d7", "cmpi.w\t#$a700,d7") for ln in cold]


def late_pm_start(i, ctx, out):
    """A pointer store's test on the way to RAM a page late: $A300-$A3FF stored with no
    rt_pm_store (T9)."""
    return [ln.replace("cmpi.w\t#$a300,d7", "cmpi.w\t#$a400,d7") for ln in out]


def late_pm_store(i, ctx, out):
    """rt_pm_store after the store it precedes (T9)."""
    k = next((j for j, ln in enumerate(out) if ln == f"\tjsr\t{L.PM_STORE}"), None)
    if k is None:
        return out
    s = next((j for j in range(k + 1, len(out)) if out[j].startswith("\tmove.b\t")), None)
    if s is None:
        return out
    return out[:k] + out[k + 1:s + 1] + [out[k]] + out[s + 1:]


def late_keep(i, ctx, out):
    """rt_keep after the store it precedes (T17 point 4)."""
    k = next((j for j, ln in enumerate(out) if ln == f"\tjsr\t{L.KEEP}"), None)
    if k is None:
        return out
    s = next((j for j in range(k + 1, len(out)) if out[j].startswith("\tmove.b\t")), None)
    if s is None:
        return out
    return out[:k] + out[k + 1:s + 1] + [out[k]] + out[s + 1:]


def no_pointer_keep(i, ctx, out):
    """A pointer store's rt_keep dropped (T17 point 4)."""
    if i.mode not in ("izx", "izy"):
        return out
    return [ln for ln in out if ln != f"\tjsr\t{L.KEEP}"]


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


HOST_REF: Path | None = None       # the boot tape's host reference (--host-ref)


def one_flag_site() -> int:
    """The first game CLC, by address, that the boot tape runs between game-entry and play
    with an ADC after it: the C the ADC reads."""
    def counts(state):
        return struct.unpack("<65536I", (HOST_REF / state / "coverage.bin").read_bytes())
    c0, c1 = counts("game-entry"), counts("play")
    mem = (HOST_REF / "game-entry" / "ram.bin").read_bytes()
    for a in range(0x2000, 0xC000):
        if mem[a] == 0x18 and mem[a + 1] in (0x65, 0x69, 0x6D, 0x75, 0x79, 0x7D) \
                and c1[a] > c0[a] and c1[a + 1] > c0[a + 1]:
            return a
    raise ValueError("no CLC before an ADC runs between game-entry and play")


@contextlib.contextmanager
def one_flag():
    site = one_flag_site()

    def lower(i, ctx, fs):
        if i.addr == site and i.mnem == "CLC" and ctx.label.startswith("g_"):
            i = dataclasses.replace(i, op=0x38, mnem="SEC")
        return real_lower(i, ctx, fs)
    with patched(L, "lower", lower):
        yield


@contextlib.contextmanager
def php_read():
    with patched(H.Host, "__init__", lambda self, *a, **k: (real_host_init(self, *a, **k),
                                                            setattr(self, "php_unread",
                                                                    False))[0]):
        yield


real_host_init = H.Host.__init__


def host_plant(name: str):
    """A monitor or stress plant of the host run (T13), by Host's plant argument."""
    return patched(H.Host, "__init__",
                   lambda self, *a, **k: real_host_init(self, *a, **dict(k, plant=name)))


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
    ("pm-store-dropped", "forms", "no rt_pm_store before PM stores (T9)",
     lambda: patched(L.Body, "pm_store", lambda self, k: None)),
    ("unmask-dropped", "forms", "a masked shift never unmasks (T13)",
     lambda: patched(L, "UNMASK", "nop")),
    ("decimal-binary", "bcd", "a static decimal ADC/SBC lowered binary (T7)",
     lambda: patched(L, "lower", binary_decimal)),
    ("opcode-check", "blocks", "a writer's opcode check compares another value (T12)",
     lambda: patched(L, "lower", text_plant(wrong_opcode_check))),
    ("stack-page-test", "program", "a pointer store's stack-page test dropped (T10)",
     lambda: patched(L, "lower", text_plant(no_stack_test))),
    ("stack-page-edge", "program", "a pointer store's stack-page test a byte short (T10)",
     lambda: patched(L, "lower", text_plant(short_stack_test))),
    ("dispatch-chain", "program", "a depth-2 RTS compares other targets (T11)",
     lambda: patched(L, "lower", text_plant(wrong_chain))),
    ("pm-store-late", "program", "rt_pm_store after the store, not before it (T9)",
     lambda: patched(L, "lower", text_plant(late_pm_store))),
    ("pm-store-range", "program", "a pointer store's PM test a page short (T9)",
     lambda: patched(L, "lower", cold_plant(short_pm_range))),
    ("pm-store-start", "program", "a pointer store's test on the way to RAM a page late (T9)",
     lambda: patched(L, "lower", text_plant(late_pm_start))),
    ("keep-dropped", "program", "no rt_keep before main code's stores into the keep set (T17 "
     "point 4)", lambda: patched(L.Body, "keep", lambda self, k: None)),
    ("keep-late", "program", "rt_keep after the store, not before it (T17 point 4)",
     lambda: patched(L, "lower", text_plant(late_keep))),
    ("keep-pointer", "program", "a pointer store's rt_keep dropped (T17 point 4)",
     lambda: patched(L, "lower", text_plant(no_pointer_keep))),
    ("leader-flags", "program", "no flags brought home at a fall-through into a leader (T6)",
     lambda: patched(E, "Mover", NoCanonical)),
    ("clock-fold", "program", "the guest clock folds every JSR's return point into the JSR's "
     "block, also one another path reaches (T16)",
     lambda: patched(CK.Clock, "folds", any_return_folds)),
    ("clock-read", "program", "a clock read's d6 one cycle off (T16)",
     lambda: patched(E.Program, "timed", late_read)),
    ("dli-write", "program", "a DLI's timed write's count one cycle off (T16)",
     lambda: patched(E.Program, "dli_writes", late_dli_write)),
    ("copper-poke", "poke", "a Copper generator's timed write's count one cycle off (T17)",
     lambda: patched(L.Body, "poke_write", late_poke)),
    ("copper-read-guard", "poke", "a Copper generator's indexed read guard removed (T17)",
     lambda: patched(L.Body, "guard_poke_read", lambda self, index: None)),
    ("dli-log", "program", "a cacheable DLI handler's indexed reads not logged (T17 point 5)",
     lambda: patched(L.Body, "log", unlogged_index)),
    ("dli-bound", "program", "each cacheable DLI handler's log bound one less (T17 point 5)",
     lambda: patched(E.Program, "dli_cacheable", short_bounds)),
    ("dli-sound", "program", "a cacheable DLI handler's sound stores not logged (T17 point 5)",
     lambda: patched(L.Body, "log_sound", unlogged_sound)),
    ("dli-random", "program", "a store of RANDOM's value logged with another kind (T17 point 5)",
     lambda: patched(L.Body, "log_sound", random_kind)),
    ("no-mask", "gen", "the RTCLOK shifts lowered without the mask (T13)",
     lambda: patched(Q, "atomic", lambda prog, n="game": set())),
    ("one-flag", "host", "one executed game CLC before an ADC lowered as SEC",
     one_flag),
    ("late-nmi", "host-late", "the sync control: every NMI delivered one visit late",
     contextlib.nullcontext),
    ("taint-php", "host", "a PHP counted as reading the flags the OS is not passed (T6, T8)",
     php_read),
    ("monitor-split", "host", "the monitor's footprint all of RAM: an indirect instruction's "
     "pointer read and access are two touches (T13)", lambda: host_plant("monitor-split")),
    ("monitor-store", "host", "the DLI counter $02A8 left out of the monitor's footprint (T13)",
     lambda: host_plant("monitor-store")),
    ("monitor-dead", "host", "the monitor's dead stack one byte over the interrupted S (T13)",
     lambda: host_plant("monitor-dead")),
    ("stress-temps", "host-stress", "the stress run's delivery clobbers the T4 scratch "
     "registers (T13)", lambda: host_plant("stress-temps")),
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
    elif kind == "poke":
        pg = B.Program(capdir, tmp / "poke", poke=True)
        bad = B.poke_handlers(pg, random.Random(6504), Counter())
        return bool(bad), bad[0] if bad else "Copper generators passed"
    elif kind in ("host", "host-late", "host-stress"):
        rc, out = quiet(H.main, [str(capdir), str(HOST_REF), "--start", "game-entry", "--tmp",
                                 str(tmp / "host")] + {"host-late": ["--late"],
                                                       "host-stress": ["--stress", "1"]}.get(
                                                           kind, []))
        lines = [ln for ln in out.splitlines() if ln.startswith("host: FAIL")]
        return rc != 0 and bool(lines), lines[0] if lines else (out.splitlines() or [""])[-1]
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
    ap.add_argument("--only", choices=("lowering", "program", "gen", "host"), action="append",
                    help="lowering: forms, bcd, blocks; program; gen: gen and check; host")
    ap.add_argument("--host-ref", type=Path, help="the boot tape's reference with --trace host "
                    "(the host plants)")
    a = ap.parse_args(argv)
    groups = set(a.only or ("lowering", "program", "gen") + (("host",) if a.host_ref else ()))
    if "host" in groups and a.host_ref is None:
        ap.error("the host plants need --host-ref")
    global HOST_REF
    HOST_REF = a.host_ref
    group = {"forms": "lowering", "bcd": "lowering", "blocks": "lowering",
             "program": "program", "poke": "program", "gen": "gen", "host": "host", "host-late": "host",
             "host-stress": "host"}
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
