"""Guardrails G1 (generated files) and G2 (hand-written code), docs/translation-lessons.md.

  python3 -m translator.check gen CAPDIR [--regen]
      Every file of build/gen/*.s has the header of translator/gen.py, its inputs digest matches
      the current translator sources, annotations and image, and its body digest matches its
      body (no hand edits). --regen regenerates into a temporary directory and requires every
      file, and cycles.csv and irq-footprint.csv, to be byte-identical.
      In the generated text (G2's register contract and the 68000 target):
      - no CPU directive in any file (vasm runs with -m68000 alone);
      - in the image texts, no write to d1 or d2 (X, Y) other than a byte operation (T4: they
        stay zero-extended). The support helpers use them as scratch inside a movem save and
        restore, which the bcd corpus of `make test-m68k` checks (X's and Y's bits 8-15).
  python3 -m translator.check lint [PATHS]
      No guest-address-named symbol in hand-written code (default: amiga/, and src/ once it
      exists): runtime code is named by surface item (G2).
"""

from __future__ import annotations

import hashlib
import re
import sys
import tempfile
from pathlib import Path

from . import gen, image
from .flags import split

HAND = ("src", "amiga")
SOURCES = {".c", ".cpp", ".h", ".s", ".asm", ".i", ".inc"}
# A guest-address name: the generated label style, and disassembler styles.
GUEST_NAME = re.compile(r"\b(?:[bg]_[0-9A-Fa-f]{4}\w*"
                        r"|(?:sub|loc|lab|fn|func|byte|word|unk|code)_[0-9A-Fa-f]{4})\b")
CPU_DIRECTIVE = re.compile(r"^(?:\S+:)?\s+(?:machine|mc68\d+|cpu32|opt\s+.*\b(?:p|cpu)\s*=)\b",
                           re.I)
WRITERS = {"move", "moveq", "add", "addq", "addi", "sub", "subq", "subi", "and", "andi", "or",
           "ori", "eor", "eori", "not", "neg", "negx", "clr", "lsl", "lsr", "asl", "asr", "rol",
           "ror", "roxl", "roxr", "addx", "subx", "ext", "swap", "exg", "st", "sf", "shi", "sls",
           "scc", "scs", "sne", "seq", "svc", "svs", "spl", "smi", "sge", "slt", "sgt", "sle",
           "bset", "bclr", "bchg", "movem", "mulu", "muls", "divu", "divs", "abcd", "sbcd",
           "nbcd", "tas", "lea", "movea"}
SCC = {"st", "sf", "shi", "sls", "scc", "scs", "sne", "seq", "svc", "svs", "spl", "smi", "sge",
       "slt", "sgt", "sle"}


def lint_text(name: str, text: str, registers: bool = True) -> list[str]:
    """G2's register contract and the 68000 target in one generated file."""
    bad = []
    for k, ln in enumerate(text.splitlines(), 1):
        if CPU_DIRECTIVE.match(ln):
            bad.append(f"{name}:{k}: a CPU directive: {ln.strip()}")
            continue
        mn, size, ops = split(ln)
        if not registers or not mn or mn not in WRITERS or not ops:
            continue
        dst = ops[-1].lower()
        regs = {"d1", "d2"}
        if mn in ("exg",):
            hit = regs & {o.lower() for o in ops}
        elif mn == "movem":
            hit = regs & set(re.findall(r"d[0-7]", dst)) if not dst.startswith(("(", "-")) \
                else set()
        elif mn == "swap" or mn == "ext":
            hit = regs & {ops[0].lower()}
        else:
            hit = regs & {dst}
        if not hit:
            continue
        byte = size == "b" or (mn in SCC and not size)
        if mn in ("moveq", "exg", "swap", "ext", "movem", "lea", "movea") or not byte:
            bad.append(f"{name}:{k}: a {mn}{'.' + size if size else ''} write to "
                       f"{'/'.join(sorted(hit))} (T4: X and Y take byte writes only): {ln.strip()}")
    return bad


def check_gen(capdir: Path, regen: bool, out: Path = gen.OUT) -> list[str]:
    files = sorted(out.glob("*.s"))
    names = {f.stem for f in files}
    if not files:
        return [f"no generated files in {out}; run make gen"]
    bad = [f"{n}.s is missing" for n in gen.FILES if n not in names]
    images = image.load(capdir)
    for f in files:
        h = gen.parse_header(f.read_bytes())
        if h is None:
            bad.append(f"{f.name}: no generator header")
            continue
        name, inputs, body_hash, body = h
        if name not in gen.FILES or f.stem != name:
            bad.append(f"{f.name}: header names {name!r}")
            continue
        if inputs != gen.inputs_digest(name, images):
            bad.append(f"{f.name}: stale (its inputs changed since generation); run make gen")
        if body_hash != hashlib.sha256(body).hexdigest():
            bad.append(f"{f.name}: the body does not match its header (edited by hand?)")
        bad += lint_text(f.name, body.decode(), registers=name in image.IMAGES)
    if regen and not bad:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                gen.build(capdir, Path(tmp))
            except gen.GenError as e:
                return [f"regeneration failed: {e}"]
            for f in files + [out / gen.CYCLES, out / gen.FOOTPRINT]:
                if (Path(tmp) / f.name).read_bytes() != f.read_bytes():
                    bad.append(f"{f.name}: regeneration is not byte-identical")
    return bad


# The Amiga build's outputs (ignored): its objects and the disassembly of the linked program.
BUILD_OUTPUTS = (("amiga", "obj"), ("amiga", "out"))


def lint(paths: list[Path]) -> list[str]:
    bad = []
    for root in paths:
        if not root.exists():
            continue
        for f in sorted([root] if root.is_file() else root.rglob("*")):
            parts = f.relative_to(image.REPO).parts
            if f.suffix.lower() not in SOURCES or "gen" in parts[:2] or parts[:2] in BUILD_OUTPUTS:
                continue
            for k, line in enumerate(f.read_text(errors="replace").splitlines(), 1):
                for m in GUEST_NAME.finditer(line):
                    bad.append(f"{f.relative_to(image.REPO)}:{k}: guest-address name "
                               f"{m.group(0)}")
    return bad


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("gen", "lint") or (argv[0] == "gen" and len(argv) < 2):
        print(__doc__)
        return 2
    if argv[0] == "gen":
        bad = check_gen(Path(argv[1]), "--regen" in argv)
        what = "generated files"
    else:
        paths = [Path(p).resolve() for p in argv[1:]] or [image.REPO / p for p in HAND]
        bad = lint(paths)
        what = "hand-written code"
    for b in bad[:50]:
        print(f"check: {b}")
    print(f"check: {what}: {len(bad)} violations")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
