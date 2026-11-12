#!/usr/bin/env python3
"""6502 semantics differential: the IR interpreted on the host against the host 6502 core
(`make test-6502`, docs/cpu-oracle.md).

Corpora (deterministic seeds):
  forms     every opcode of the decoder's table, random states
  boundary  every opcode under each boundary variant of its mode that random states rarely
            reach (lesson 40): page crossings, 16-bit index wraps, zero-page index wraps, the
            (zp,X) sum wrap, a pointer at $00FF, JMP ($xxFF), stack wrap, decimal digits at
            their edges (memory operands too), taken branches forwards and backwards, compares
            of equal values
  bcd       ADC #imm and SBC #imm in decimal mode over all 256 x 256 operands and both carries
  blocks    straight-line runs of 2..8 instructions of the boot and game images, from every
            static instruction start to the first transfer, random states

Each case runs the same bytes from the same state on both sides: A, X, Y, S, P and a random
64 KB with the code at a random address in $0200-$EFFF (an instruction across $FFFF is not
tested: the core reads such an operand past the end of its memory, and guest code runs below
$C000). The comparison:
- A, X, Y, S, the PC and P's N, V, D, I, Z and C;
- all 64 KB of memory;
- the accesses, through the core's hardware stop: in every instruction case one address the
  interpreter did not touch is marked, and the core must not stop on it; and one data access
  the interpreter made at $0200 or above (where the core checks every access of an absolute,
  indexed or indirect operand) is marked, and the core must stop there with the same read or
  written value.

The core's one deviation (docs/cpu-oracle.md): it reads the high byte of a (zp,X) or (zp),Y
pointer at $00FF from $0100. A mismatch counts as that deviation only if the interpreter, rerun
with $0000 holding $0100's byte, then agrees everywhere except $0000; every indirect opcode
must reproduce it. Anything else fails.

Shared by both sides: the case bytes and state, and the decoder's opcode table (cross-checked
against the survey's bit rules by `make static-map-check`).
"""

from __future__ import annotations

import argparse
import ctypes
import random
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from translator import cfg, image  # noqa: E402
from translator.decode import BRANCHES, ENDS, OPCODES, SIZE, decode  # noqa: E402
from translator import interp as I  # noqa: E402

LIB = REPO / "build/oracle/liba8cpu.dylib"
A8_OK, A8_CIM, A8_HARDWARE = 0, -1, -2
STACK_OPS = {"PHA", "PHP", "PLA", "PLP", "JSR", "RTS", "RTI", "BRK"}
BCD_EDGES = bytes([0x00, 0x01, 0x08, 0x09, 0x0A, 0x0F, 0x10, 0x19, 0x80, 0x89, 0x90, 0x99,
                   0x9A, 0x9F, 0xA0, 0xF9, 0xFA, 0xFF])
INDIRECT = {op for op, (_, mode) in OPCODES.items() if mode in ("izx", "izy")}
# the core reads these through its unchecked path even at $0200 and above
UNCHECKED = {"JMP", "BRK"}


class Regs(ctypes.Structure):
    _fields_ = [("pc", ctypes.c_uint16), ("a", ctypes.c_uint8), ("x", ctypes.c_uint8),
                ("y", ctypes.c_uint8), ("s", ctypes.c_uint8), ("p", ctypes.c_uint8)]


class Oracle:
    def __init__(self, path: Path = LIB):
        if not path.is_file():
            raise SystemExit(f"{path}: missing (make oracle)")
        self.lib = ctypes.CDLL(str(path))
        self.lib.a8_mem.restype = ctypes.c_void_p
        self.lib.a8_step.argtypes = (ctypes.POINTER(Regs), ctypes.POINTER(ctypes.c_int))
        self.lib.a8_hardware.argtypes = (ctypes.c_uint16, ctypes.c_int)
        self.lib.a8_last_hardware.argtypes = (ctypes.POINTER(ctypes.c_uint16),
                                              ctypes.POINTER(ctypes.c_int))
        self.mem = self.lib.a8_mem()

    def load(self, mem: bytes) -> None:
        ctypes.memmove(self.mem, bytes(mem), 0x10000)

    def memory(self) -> bytes:
        return ctypes.string_at(self.mem, 0x10000)

    def step(self, r: Regs, hw: tuple[int, ...] = ()) -> int:
        for a in hw:
            self.lib.a8_hardware(a, 1)
        cyc = ctypes.c_int()
        st = self.lib.a8_step(ctypes.byref(r), ctypes.byref(cyc))
        for a in hw:
            self.lib.a8_hardware(a, 0)
        return st

    def last_hardware(self) -> tuple[int, int]:
        a, v = ctypes.c_uint16(), ctypes.c_int()
        self.lib.a8_last_hardware(ctypes.byref(a), ctypes.byref(v))
        return a.value, v.value


def effective(mem, mode: str, operand: int, x: int, y: int) -> int | None:
    """The data address of an operand, computed here independently of translator/sem.py."""
    if mode in ("zp", "abs"):
        return operand
    if mode == "zpx":
        return (operand + x) & 0xFF
    if mode == "zpy":
        return (operand + y) & 0xFF
    if mode == "abx":
        return (operand + x) & 0xFFFF
    if mode == "aby":
        return (operand + y) & 0xFFFF
    if mode == "izx":
        p = (operand + x) & 0xFF
        return mem[p] | mem[(p + 1) & 0xFF] << 8
    if mode == "izy":
        return ((mem[operand] | mem[(operand + 1) & 0xFF] << 8) + y) & 0xFFFF
    return None


def pointer_wrap(op: int, operand: int, x: int) -> bool:
    """The case's (zp,X) or (zp),Y pointer is at $00FF: the core's deviation applies."""
    mode = OPCODES[op][1]
    return (mode == "izy" and operand == 0xFF) or (mode == "izx" and (operand + x) & 0xFF == 0xFF)


class Case:
    __slots__ = ("op", "pc", "a", "x", "y", "s", "p", "mem", "variant")

    def __init__(self, op, pc, a, x, y, s, p, mem, variant):
        self.op, self.pc, self.a, self.x, self.y, self.s, self.p = op, pc, a, x, y, s, p
        self.mem, self.variant = mem, variant

    def state(self, mem=None) -> I.State:
        return I.State.from_p(self.a, self.x, self.y, self.s, self.p, self.pc,
                              self.mem if mem is None else mem)

    def regs(self) -> Regs:
        return Regs(self.pc, self.a, self.x, self.y, self.s, self.p)


def variants(op: int) -> list[str]:
    mn, mode = OPCODES[op]
    v = []
    if mode in ("abx", "aby"):
        v += ["page", "nopage", "wrap16"]
    if mode == "izy":
        v += ["page", "nopage", "wrap16", "ptrwrap"]
    if mode == "izx":
        v += ["izxwrap", "ptrwrap"]
    if mode in ("zpx", "zpy"):
        v += ["zpwrap"]
    if mode == "ind":
        v += ["indwrap"]
    if mode == "rel":
        v += ["taken", "back", "page", "nottaken"]
    if mn in STACK_OPS:
        v += ["stackwrap"]
    if mn in ("ADC", "SBC"):
        v += ["bcd"]
    if mn in ("CMP", "CPX", "CPY"):
        v += ["equal"]
    return v


def make_case(rng: random.Random, op: int, variant: str | None, k: int = 0) -> Case:
    mn, mode = OPCODES[op]
    size = 1 + SIZE[mode]
    mem = bytearray(rng.randbytes(0x10000))
    a, x, y, s, p = (rng.getrandbits(8) for _ in range(5))
    p &= 0xCF
    pc = rng.randrange(0x0200, 0xF000 - size)
    lo, hi = rng.getrandbits(8), rng.getrandbits(8)
    rnd = rng.getrandbits

    if variant in ("page", "nopage"):
        cross = variant == "page"
        if mode == "rel":
            pc = (pc & 0xFF00) | (0xF0 + rnd(8) % 0x0E)
            lo = 0x10 + rnd(8) % 0x60
        elif mode == "izy":
            lo = rnd(8) % 0xFF
            while True:
                mem[lo], y = rnd(8), rnd(8)
                if (mem[lo] + y > 0xFF) == cross:
                    break
        else:
            while True:
                lo, idx = rnd(8), rnd(8)
                if (lo + idx > 0xFF) == cross:
                    break
            x, y = (idx, y) if mode == "abx" else (x, idx)
    elif variant == "wrap16":
        if mode == "izy":
            lo = rnd(8) % 0xFF
            mem[lo + 1] = 0xFF
            while True:
                mem[lo], y = rnd(8), rnd(8)
                if mem[lo] + y > 0xFF:
                    break
        else:
            hi = 0xFF
            while True:
                lo, idx = rnd(8), rnd(8)
                if lo + idx > 0xFF:
                    break
            x, y = (idx, y) if mode == "abx" else (x, idx)
    elif variant == "zpwrap":
        while True:
            lo, idx = rnd(8), rnd(8)
            if lo + idx > 0xFF:
                break
        x, y = (idx, y) if mode == "zpx" else (x, idx)
    elif variant == "izxwrap":
        while True:
            lo, x = rnd(8), rnd(8)
            if lo + x > 0x100:
                break
    elif variant == "ptrwrap":
        lo = (0xFF - x) & 0xFF if mode == "izx" else 0xFF
    elif variant == "indwrap":
        lo = 0xFF
    elif variant == "stackwrap":
        s = (0x00, 0x01, 0x02, 0xFE, 0xFF)[k % 5]
    elif variant == "bcd":
        p |= 0x08
        a = BCD_EDGES[rnd(8) % len(BCD_EDGES)]
        if mode == "imm":
            lo = BCD_EDGES[rnd(8) % len(BCD_EDGES)]
    elif variant == "equal":
        reg = x if mn == "CPX" else y if mn == "CPY" else a
        if mode == "imm":
            lo = reg
    if mode == "rel" and variant in ("taken", "back", "page", "nottaken"):
        flag, want = (op >> 6) & 3, (op >> 5) & 1
        bit = (0x80, 0x40, 0x01, 0x02)[flag]
        if variant == "nottaken":
            want ^= 1
        p = p | bit if want else p & ~bit & 0xFF
        if variant == "back":
            lo = 0x80 | rnd(7)
    mem[pc] = op
    if size > 1:
        mem[pc + 1] = lo
    if size > 2:
        mem[pc + 2] = hi
    operand = lo if size == 2 else lo | hi << 8
    ea = effective(mem, mode, operand, x, y)
    if variant in ("bcd", "equal") and ea is not None and not pc <= ea < pc + size:
        if variant == "bcd":
            mem[ea] = BCD_EDGES[rnd(8) % len(BCD_EDGES)]
        else:
            mem[ea] = x if mn == "CPX" else y if mn == "CPY" else a
    return Case(op, pc, a, x, y, s, p, mem, variant or "random")


class Harness:
    def __init__(self, oracle: Oracle, rng: random.Random, max_report: int = 20):
        self.o = oracle
        self.rng = rng
        self.counts = Counter()
        self.bad: list[str] = []
        self.deviation = Counter()      # opcode -> cases explained by the deviation
        self.max_report = max_report

    def fail(self, corpus: str, text: str) -> None:
        self.counts[f"{corpus}:bad"] += 1
        if len(self.bad) < self.max_report:
            self.bad.append(f"{corpus}: {text}")

    @staticmethod
    def diff(r: Regs, s: I.State, omem: bytes, skip0: bool = False) -> list[str]:
        out = []
        for name, ov, iv in (("A", r.a, s.regs["A"]), ("X", r.x, s.regs["X"]),
                             ("Y", r.y, s.regs["Y"]), ("S", r.s, s.regs["S"]),
                             ("P", r.p & 0xCF, s.p()), ("PC", r.pc, s.pc)):
            if ov != iv:
                out.append(f"{name} core ${ov:02X} interp ${iv:02X}")
        imem = bytes(s.mem)
        if omem != imem:
            diffs = [a for a in range(0x10000) if omem[a] != imem[a] and not (skip0 and a == 0)]
            if diffs:
                out.append("memory " + ", ".join(f"${a:04X} core ${omem[a]:02X} interp "
                                                 f"${imem[a]:02X}" for a in diffs[:4])
                           + (f" (+{len(diffs) - 4})" if len(diffs) > 4 else ""))
        return out

    def case(self, corpus: str, c: Case) -> None:
        """One instruction from the case's state on both sides."""
        self.counts[corpus] += 1
        mn, mode = OPCODES[c.op]
        s = c.state()
        I.step(s)
        size = 1 + SIZE[mode]
        code = {(c.pc + b) & 0xFFFF for b in range(size)}
        touched = {a for a, _, _ in s.accesses}
        # an address the interpreter did not touch: the core must not stop on it
        while True:
            quiet = self.rng.getrandbits(16)
            if quiet not in touched and quiet not in code:
                break
        self.o.load(c.mem)
        r = c.regs()
        st = self.o.step(r, (quiet,))
        insn = f"${c.pc:04X} {decode(c.mem, c.pc).text()} ({c.variant}; A={c.a:02X} X={c.x:02X} " \
               f"Y={c.y:02X} S={c.s:02X} P={c.p:02X})"
        if st == A8_HARDWARE:
            ha, hv = self.o.last_hardware()
            self.fail(corpus, f"{insn}: the core accessed ${ha:04X}, which the interpreter did "
                              f"not touch")
            return
        if st != A8_OK:
            self.fail(corpus, f"{insn}: the core returned {st}")
            return
        omem = self.o.memory()
        d = self.diff(r, s, omem)
        if d:
            operand = c.mem[(c.pc + 1) & 0xFFFF]
            if c.op in INDIRECT and pointer_wrap(c.op, operand, c.x):
                m2 = bytearray(c.mem)
                m2[0] = m2[0x100]
                s2 = c.state(m2)
                I.step(s2)
                if not self.diff(r, s2, omem, skip0=True):
                    self.counts[f"{corpus}:deviation"] += 1
                    self.deviation[c.op] += 1
                    return
            self.fail(corpus, f"{insn}: " + "; ".join(d))
            return
        # one data access at $0200 or above: the core must stop there with the same access
        if mn in UNCHECKED or (c.op in INDIRECT and pointer_wrap(c.op, c.mem[c.pc + 1], c.x)):
            return
        data = [(a, k, v) for a, k, v in s.accesses if a >= 0x200]
        if not data:
            return
        probe = self.rng.choice(data)[0]
        first = next((k, v) for a, k, v in s.accesses if a == probe)
        want = -1 if first[0] == "r" else first[1]
        self.o.load(c.mem)
        r = c.regs()
        st = self.o.step(r, (probe,))
        self.counts[f"{corpus}:probes"] += 1
        got = self.o.last_hardware() if st == A8_HARDWARE else None
        if got != (probe, want):
            what = "a read" if want < 0 else f"a write of ${want:02X}"
            seen = "no stop" if got is None else \
                f"${got[0]:04X} {'read' if got[1] < 0 else f'write ${got[1]:02X}'}"
            self.fail(corpus, f"{insn}: the interpreter's first access to ${probe:04X} is {what}; "
                              f"the core: {seen}")

    def block(self, corpus: str, name: str, insns: list, mem: bytearray, a, x, y, s, p) -> None:
        """A straight-line run from the same state on both sides, compared at its end."""
        self.counts[corpus] += 1
        self.counts[f"{corpus}:insns"] += len(insns)
        st = I.State.from_p(a, x, y, s, p, insns[0].addr, mem)
        for _ in insns:
            I.step(st)
        self.o.load(mem)
        r = Regs(insns[0].addr, a, x, y, s, p)
        for _ in insns:
            rc = self.o.step(r)
            if rc != A8_OK:
                self.fail(corpus, f"{name} ${insns[0].addr:04X}: the core returned {rc}")
                return
        d = self.diff(r, st, self.o.memory())
        if d:
            text = "; ".join(i.text() for i in insns)
            self.fail(corpus, f"{name} ${insns[0].addr:04X} [{text}] (A={a:02X} X={x:02X} "
                              f"Y={y:02X} S={s:02X} P={p:02X}): " + "; ".join(d))


def run_forms(h: Harness, n: int) -> None:
    for op in sorted(OPCODES):
        for _ in range(n):
            h.case("forms", make_case(h.rng, op, None))


def run_boundary(h: Harness, n: int) -> None:
    for op in sorted(OPCODES):
        for v in variants(op):
            for k in range(n):
                h.case("boundary", make_case(h.rng, op, v, k))


def run_bcd(h: Harness, step: int = 1) -> None:
    """Decimal ADC #imm and SBC #imm over every A, operand and carry (step > 1 samples)."""
    rng = h.rng
    for op in (0x69, 0xE9):
        base = make_case(rng, op, None)
        for av in range(0, 256, step):
            for m in range(0, 256, step):
                for carry in (0, 1):
                    mem = bytearray(base.mem)
                    mem[base.pc + 1] = m
                    p = (base.p & ~0x01 | 0x08 | carry) & 0xCF
                    h.case("bcd", Case(op, base.pc, av, base.x, base.y, base.s, p, mem, "bcd"))


def blocks_of(images: dict) -> list[tuple[str, list]]:
    """Every run of 2..8 static instructions from each start along fall-through, ending at
    the first transfer."""
    ann = cfg.Annotations.load()
    stops = cfg.load_stops()
    out = []
    for name in image.IMAGES:
        g = cfg.build(images[name], ann, stops)
        if g.errors:
            raise SystemExit(f"{name}: the descent has errors (make static-map-check)")
        for start in sorted(g.insns):
            run, a = [], start
            while a in g.insns and len(run) < 8:
                i = g.insns[a]
                run.append(i)
                if i.mnem in BRANCHES or i.mnem in ENDS or i.mnem == "JSR":
                    break
                a = (a + i.size) & 0xFFFF
            if len(run) >= 2:
                out.append((name, run))
    return out


def run_blocks(h: Harness, images: dict, per: int = 1, limit: int | None = None) -> None:
    rng = h.rng
    blocks = blocks_of(images)
    if limit:
        blocks = blocks[::max(1, len(blocks) // limit)]
    for name, run in blocks:
        for _ in range(per):
            mem = bytearray(rng.randbytes(0x10000))
            for i in run:
                for b in range(i.size):
                    mem[(i.addr + b) & 0xFFFF] = images[name].mem[(i.addr + b) & 0xFFFF]
            a, x, y, s, p = (rng.getrandbits(8) for _ in range(5))
            h.block("blocks", name, run, mem, a, x, y, s, p & 0xCF)


def summary(h: Harness, corpora: list[str]) -> tuple[bool, list[str]]:
    lines, ok = [], True
    for c in corpora:
        n = h.counts[c]
        line = f"{c}: {n} cases"
        if c == "blocks":
            line += f", {h.counts['blocks:insns']} instructions"
        if h.counts[f"{c}:probes"]:
            line += f", {h.counts[f'{c}:probes']} access probes"
        line += f", {h.counts[f'{c}:bad']} mismatches"
        if h.counts[f"{c}:deviation"]:
            line += f", {h.counts[f'{c}:deviation']} zp-pointer-wrap"
        if n == 0 or h.counts[f"{c}:bad"]:
            ok = False
        lines.append(line)
    if "boundary" in corpora:
        missing = sorted(INDIRECT - set(h.deviation))
        lines.append(f"zp-pointer-wrap reproduced on {len(INDIRECT) - len(missing)} of "
                     f"{len(INDIRECT)} indirect opcodes"
                     + (": missing " + " ".join(f"${o:02X}" for o in missing) if missing else ""))
        ok = ok and not missing
    return ok, lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("images", nargs="?", type=Path, help="capture directory (tools/test_6502.sh)")
    ap.add_argument("--corpus", action="append",
                    choices=("forms", "boundary", "bcd", "blocks"), help="default: all")
    ap.add_argument("--forms", type=int, default=200, help="random cases per opcode")
    ap.add_argument("--boundary", type=int, default=40, help="cases per opcode and variant")
    ap.add_argument("--bcd-step", type=int, default=1, help="1: every A and operand")
    ap.add_argument("--blocks", type=int, default=1, help="random states per block")
    ap.add_argument("--seed", type=int, default=6502)
    a = ap.parse_args(argv)
    corpora = a.corpus or ["forms", "boundary", "bcd", "blocks"]
    h = Harness(Oracle(), random.Random(a.seed))
    if "forms" in corpora:
        run_forms(h, a.forms)
    if "boundary" in corpora:
        run_boundary(h, a.boundary)
    if "bcd" in corpora:
        run_bcd(h, a.bcd_step)
    if "blocks" in corpora:
        if not a.images:
            raise SystemExit("the blocks corpus needs the capture directory")
        run_blocks(h, image.load(a.images), a.blocks)
    ok, lines = summary(h, corpora)
    for b in h.bad:
        print("MISMATCH " + b)
    for line in lines:
        print("6502: " + line)
    print(f"6502: {'clean' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
