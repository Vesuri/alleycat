"""`make gen`: translate the boot and game images (docs/translator-design.md T3, G1-G8).

Output in build/gen/, never edited by hand (G1):
- `boot.s`, `game.s`: the 68000 text of each image (translator/emit.py);
- `support.s`: the support helpers (translator/support.py);
- `program.s`: the assembly root: runtime references, the includes, the state bytes, the dirty
  marks and the dispatch table;
- `cycles.csv`: the static 68000 cycle count of each emitted guest instruction (translator/
  cycles.py), not taken and taken, each also with every 68000 instruction rounded up to the
  Chip bus's 4-cycle grid, its runtime calls, and the cycles of the guest clock's lea among
  them (T16, translator/clock.py). `make feasibility` weighs it by the reference's
  instruction counts (tools/feasibility.py);
- `irq-footprint.csv`: the interrupt footprint and the main-code instructions that touch it
  (translator/irq.py, T13). A violation fails generation.

Each file starts with a header: the generator version, the file's name, the SHA-256 of its inputs
(the translator sources, annotations/ and, for an image, its loaded bytes) and of its body
(`make gen-check`, translator/check.py).

The program is assembled with vasm (`-m68000 -Felf`) to prove it assembles; the object stays in
build/gen/. Then `make gen` prints:
- the DLI table handlers (T17 point 1, translator/dlitable.py), and why each other DLI handler is
  not one;
- the HLE table (G3, `annotations/hle.csv`, translator/hle.py): one row per owner authorization;
- the audit: the counters of tests/audit.csv, where a count above its expected value fails;
- the coverage (G6): the executed instruction starts of every survey run, per image, as
  translated (with the T12 forms among them), HLE, a stop site, or unclassified. A stop site or
  an unclassified start fails.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from . import emit, hle as H, image, irq, map as tmap, support
from .flags import split
from .lower import MARK_SHIFT

VERSION = "alleycat-gen 1 (6502 to 68000)"
OUT = image.REPO / "build/gen"
AUDIT = image.REPO / "tests/audit.csv"
SUPPORT, PROGRAM = "support", "program"
FILES = tuple(image.IMAGES) + (SUPPORT, PROGRAM)
CYCLES, FOOTPRINT = "cycles.csv", "irq-footprint.csv"
VASM_FLAGS = ("-quiet", "-m68000", "-Felf", "-nowarn=2047", "-maxerrors=0")
FAR_ROUNDS = 8
OUT_OF_RANGE = re.compile(r'error 2029 in line (\d+) of "(\w+)\.s"')
LABEL = re.compile(r"^([bg])_([0-9A-F]{4})")


class GenError(Exception):
    pass


def cpu(state: Path) -> dict[str, int]:
    out = {}
    for line in (state / "cpu.txt").read_text().splitlines():
        k, v = line.split()
        out[k] = int(v.lstrip("$"), 16)
    return out


def inputs_digest(name: str, images: dict[str, image.Image] | None,
                  root: Path = image.ANNOTATIONS) -> str:
    h = hashlib.sha256()
    files = sorted((image.REPO / "translator").glob("*.py")) + sorted(root.glob("*.csv"))
    for f in files:
        h.update(f.name.encode() + b"\0" + f.read_bytes())
    if name in image.IMAGES:
        if images is None:
            raise GenError(f"{name}: the image is needed for its digest")
        h.update(name.encode() + b"\0" + bytes(images[name].mem))
    return h.hexdigest()


HEADER_LINES = 4


def header(name: str, inputs: str, body: bytes) -> bytes:
    return (f"; {VERSION}\n; file {name}\n; inputs {inputs}\n"
            f"; body {hashlib.sha256(body).hexdigest()}\n").encode()


def parse_header(data: bytes) -> tuple[str, str, str, bytes] | None:
    parts = data.split(b"\n", 4)
    if len(parts) < 5 or parts[0] != f"; {VERSION}".encode():
        return None
    try:
        name = parts[1].decode().removeprefix("; file ")
        inputs = parts[2].decode().removeprefix("; inputs ")
        body = parts[3].decode().removeprefix("; body ")
    except UnicodeDecodeError:
        return None
    return name, inputs, body, parts[4]


def texts(prog: emit.Program, units: dict[str, emit.Unit]) -> dict[str, str]:
    out = {n: "\n".join(units[n].lines) + "\n" for n in image.IMAGES}
    out[SUPPORT] = support.TEXT if support.TEXT.endswith("\n") else support.TEXT + "\n"
    out[PROGRAM] = "\n".join(prog.program_text(units)) + "\n"
    return out


def owner(lines: list[str], k: int) -> int | None:
    """The guest address whose lowering holds line k: the last label before it."""
    for j in range(k, -1, -1):
        m = LABEL.match(lines[j])
        if m:
            return int(m.group(2), 16)
    return None


def build(capdir: Path, out: Path, hle: bool = True) -> tuple[dict, emit.Program,
                                                             dict[str, emit.Unit], irq.Proof, int]:
    """Lower, write and assemble. A .w branch vasm finds out of range is widened (emit.wide)
    and the program generated again, until it assembles. hle=False lowers the HLE rows' guest
    code as translated (the host tests' program)."""
    images = image.load(capdir)
    prog = emit.Program(images, entry_p=cpu(capdir / image.STATES["game"])["P"], hle=hle)
    for _ in range(FAR_ROUNDS):
        units = {n: prog.unit(n) for n in image.IMAGES}
        proof = irq.prove(prog, units)
        write_all(out, images, prog, units, proof)
        r = assemble_program(out)
        if r.returncode == 0:
            return images, prog, units, proof, (out / "program.o").stat().st_size
        new = set()
        for m in OUT_OF_RANGE.finditer(r.stdout + r.stderr):
            k, n = int(m.group(1)) - 1 - HEADER_LINES, m.group(2)
            if n not in units or not 0 <= k < len(units[n].lines):
                raise GenError(f"vasm: an out-of-range branch outside the image text: {m.group(0)}")
            ln = units[n].lines[k]
            mn, _, ops = split(ln)
            a = owner(units[n].lines, k)
            key = (n, a, mn, ops[0] if ops else "")
            if a is None or key in prog.far:
                raise GenError(f"{n}.s line {k}: {ln.strip()} stays out of range")
            new.add(key)
        if not new:
            raise GenError(f"vasm failed on program.s:\n{(r.stdout + r.stderr)[:4000]}")
        prog.far |= new
    raise GenError(f"the far branches did not settle in {FAR_ROUNDS} rounds")


def write_all(out: Path, images, prog, units, proof) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, body in texts(prog, units).items():
        b = body.encode()
        (out / f"{name}.s").write_bytes(header(name, inputs_digest(name, images), b) + b)
    rows = [("image", "address", "instruction", "cycles", "taken", "cycles_bus", "taken_bus",
             "runtime_calls", "clock", "entries")]
    for n in image.IMAGES:
        for a, text, *rest in units[n].cycles:
            rows.append((n, f"${a:04X}", text, *rest))
    (out / CYCLES).write_bytes(csv_bytes(rows))
    rows = [("kind", "first", "last", "what")]
    rows += [("footprint", f"${lo:04X}", f"${hi:04X}", what) for lo, hi, what in proof.footprint]
    rows += [("touch", f"${a:04X}", f"${a:04X}", f"{text} ({on} of {t} touches)")
             for a, text, t, on in proof.rows]
    (out / FOOTPRINT).write_bytes(csv_bytes(rows))


def csv_bytes(rows) -> bytes:
    """CSV with a field quoted only where it holds a comma or a quote (an instruction such as
    `STA $B800,X`)."""
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue().encode()


def vasm() -> str:
    sys.path.insert(0, str(image.REPO / "tests"))
    import m68k_core as M            # the pinned vasm (manifest/m68k-core.tsv)
    bad = M.verify_tools()
    if bad:
        raise GenError("the tool pins fail: " + "; ".join(bad))
    return str(M.VASM)


def assemble_program(out: Path) -> subprocess.CompletedProcess:
    return subprocess.run([vasm(), *VASM_FLAGS, "-o", "program.o", "program.s"], cwd=out,
                          capture_output=True, text=True)


def audit(units: dict[str, emit.Unit], path: Path = AUDIT) -> int:
    with path.open() as f:
        expected = {r["counter"]: (int(r["expected"]), r["reason"]) for r in csv.DictReader(f)}
    total = Counter()
    for u in units.values():
        total.update(u.stats)
    bad = 0
    for c in sorted(expected):
        want, why = expected[c]
        got = total[c]
        mark = "FAIL" if got > want else "ok" if got == want else "below (update tests/audit.csv)"
        bad += got > want
        sites = " ".join(f"{n[0]}${a:04X}" for n in image.IMAGES
                         for a in sorted(set(units[n].sites.get(c, ()))))
        print(f"gen: audit {c:28} {got:5} expected {want:5} {mark}: {why}"
              + (f" [{sites}]" if got and got <= 16 else ""))
    other = sorted(set(total) - set(expected))
    print("gen: counters " + ", ".join(f"{c} {total[c]}" for c in other))
    return bad


def coverage(prog: emit.Program, survey: Path, hle: list[dict]) -> int:
    tr = tmap.Traces(survey)
    bad = 0
    print(f"gen: coverage over {len(tr.runs)} survey runs (instruction starts):")
    print(f"gen: {'image':6} {'executed':>9} {'translated':>11} {'T12 forms':>10} {'HLE':>5} "
          f"{'stop':>5} {'unclassified':>13}")
    for n in image.IMAGES:
        g = prog.cfgs[n]
        forms = {a for (img, a) in prog.forms.operand if img == n}
        forms |= {byte for (img, _w), (byte, _op) in prog.forms.opcode.items() if img == n}
        starts = set(tr.exec.get(image.PHASE[n], {}))
        # a handoff target runs in its phase's trace before the phase changes
        there = {t for tn, t in g.handoffs.values() if t in prog.cfgs[tn].insns}
        t = f = h = s = u = 0
        missing = []
        for a in sorted(starts):
            if any(r["image"] == n and r["last"].strip()
                   and image.addr(r["first"]) <= a <= image.addr(r["last"]) for r in hle):
                h += 1
            elif a in g.stops:
                s += 1
                missing.append(a)
            elif a in g.insns or a in there:
                t += 1
                f += a in forms
            else:
                u += 1
                missing.append(a)
        bad += s + u
        print(f"gen: {n:6} {len(starts):9} {t:11} {f:10} {h:5} {s:5} {u:13}"
              + (" " + " ".join(f"${a:04X}" for a in missing[:8]) if missing else ""))
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capdir", type=Path, help="the image captures (tools/map.sh)")
    ap.add_argument("survey", type=Path, help="the survey runs (tools/map.sh)")
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    try:
        hle = H.load()
        images, prog, units, proof, size = build(a.capdir, a.out)
    except (GenError, H.HleError, emit.EmitError, irq.IrqError) as e:
        print(f"gen: FAIL {e}")
        return 1
    for n in image.IMAGES:
        u = units[n]
        print(f"gen: {n}.s: {len(prog.cfgs[n].insns)} instructions, {len(u.lines)} lines, "
              f"{len(u.entries)} dispatch rows")
    print(f"gen: {len(prog.far)} far branches widened")
    print(f"gen: program.o {size} bytes (vasm {' '.join(VASM_FLAGS)}); dirty marks "
          f"${0x10000 >> MARK_SHIFT:x} bytes")
    print(f"gen: interrupts: {proof.handlers} handlers, {proof.handler_insns} handler and "
          f"{proof.main_insns} main instructions, {len(proof.footprint)} footprint ranges, "
          f"{proof.touching} main instructions touch it once, {proof.masked} masked shifts, "
          f"{proof.runtime_d} handler ADC/SBC with D at run time")
    print("gen: DLI tables: " + (", ".join(
        f"${h:04X} ({sum(len(r) for r in t.writes)} writes, "
        f"{sum(1 for r in t.writes for w in r if not w.const)} from memory)"
        for h, t in sorted(prog.dli_tables.items())) or "none"))
    for h, why in sorted(prog.dli_not_table.items()):
        print(f"gen:   ${h:04X} not a table: {why}")
    print(f"gen: HLE table: {len(hle)} rows")
    for r in hle:
        print(f"gen:   {r['image']} {r['first']}-{r['last'] or '(hook)'} {r['service']}: "
              f"{r['reason']} (oracle {r['oracle']})")
    failed = audit(units)
    bad = coverage(prog, a.survey, hle)
    if failed or bad:
        print(f"gen: FAIL ({failed} audit counters above expected, {bad} executed starts not "
              f"translated)")
        return 1
    print("gen: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
