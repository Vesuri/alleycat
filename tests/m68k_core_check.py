#!/usr/bin/env python3
"""Prove the host 68000 core (`make test-m68k-core`, docs/m68k-core.md): every plant must stop
with the reason named with it, and every control must run clean. Exit 1 otherwise.

- Bare-model controls: Unicorn's M68000 model alone runs an odd-address `move.w` and a `bfins`
  to the end, so the core's own checks are what fail them.
- Controls: a 68000 program runs to its end with the expected results under every check; byte
  accesses at odd addresses and longs at addresses 2 mod 4 pass; every 68000 form of the corpus
  assembles and passes the 68000 instruction check.
- Plants: odd word and long accesses, an odd PC and an odd stack fault; 68020 forms fail the
  build, a CPU directive fails the lint, and 68020 encodings written as data fail at run time.
- Program mode (`Core(program=True)`, the whole program on the host): the same controls and
  plants once more, the instruction check made per block; and its own plants, a write into
  the code and a loop that outruns the block budget.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m68k_core as M  # noqa: E402
import uc as U  # noqa: E402

CODE, DATA, STACK = 0x1000, 0x8000, 0xF000
EXIT = "done:\n\tnop\n"

# 68000 forms the check must pass, one per line (assembled at CODE, decoded, not run).
CORPUS_68000 = """
move.b d0,d1|move.w (a0),d1|move.l (a0)+,-(a1)|move.w 4(a0),d0|move.l 2(a0,d1.w),d0
move.b -2(a0,a1.l),d0|move.w (a0,d1.w),d0|move.w 1(a0,d1.w),-3(a1,a2.l)|btst #3,-1(a2,d3.l)
addi.w #$1234,5(a3,a4.w)|jmp -128(a0,d7.l)|move.w $1234.w,d0|move.l $12345678,d0|move.w #$1234,d0
move.w *+6(pc),d0|move.w *+4(pc,d0.w),d0|move.l *+2(pc,a0.l),d1|movea.l a0,a1|movea.w (a0),a1
moveq #-1,d0|move.w d0,ccr|move.w sr,d0|move.w d0,sr|move.l a0,usp|move.l usp,a0
movem.l d0-d7/a0-a6,-(a7)|movem.w (a7)+,d0-d3|movep.w 0(a0),d0|movep.l d0,2(a0)
lea 4(a0,d0.w),a1|pea (a0)|exg d0,d1|exg a0,d1|swap d0|ext.w d0|ext.l d0
add.b d0,d1|add.w (a0),d1|add.l d1,(a0)|adda.w d0,a0|addi.w #1,(a0)|addq.l #8,a0
addx.b d0,d1|addx.l -(a0),-(a1)|sub.w d0,d1|suba.l a0,a1|subi.b #1,d0|subq.w #1,d0
subx.w d0,d1|neg.b d0|negx.l d0|clr.w (a0)|cmp.b d0,d1|cmpa.w d0,a0|cmpi.l #1,d0
cmpm.b (a0)+,(a1)+|tst.b (a0)|tst.l d0|muls.w d0,d1|mulu.w (a0),d1|divs.w d0,d1
divu.w #3,d1|abcd d0,d1|abcd -(a0),-(a1)|sbcd d0,d1|nbcd (a0)|and.b d0,d1|andi.w #1,(a0)
or.l (a0),d0|ori.b #1,ccr|eor.w d0,(a0)|eori.w #1,sr|not.b d0|andi.b #$fe,ccr
asl.b #1,d0|asr.w d1,d0|lsl.l #8,d0|lsr.w (a0)|rol.b #3,d0|ror.l d1,d0|roxl.w #1,d0
roxr.b d1,d0|btst #3,d0|btst d1,(a0)|bset #7,(a0)|bclr d0,d1|bchg #1,d0|tas (a0)
scc d0|seq (a0)|dbra d0,*|dbne d1,*+4|bra.s *+4|bra.w *+200|bsr.w *+100|beq.s *+4
bne.w *+300|jmp (a0)|jmp 4(a0,d0.w)|jsr (a0)|jsr $1234.w|rts|rte|rtr|link a6,#-8|unlk a6
trap #0|trapv|chk.w d0,d1|nop|reset|stop #$2700|illegal
"""

NOT_68000 = [  # (name, vasm source line, 68020 encoding as words for the run-time check)
    ("bfins", "bfins d0,(a0){0:8}", "$efd0,$0008"),
    ("extb.l", "extb.l d0", "$49c0"),
    ("muls.l", "muls.l d0,d1", "$4c00,$1801"),
    ("divu.l", "divu.l d0,d1", "$4c40,$1001"),
    ("bra.l", "bra.l *+6", "$60ff,$0000,$0004"),
    ("a scaled index", "move.l (a0,d0.w*4),d1", "$2230,$0400"),
    ("memory indirect", "move.l ([a0]),d0", "$2030,$0151"),
    ("a full-format index", "move.l (1000,a0,d0.l),d1", "$2230,$0920,$03e8"),
    ("a full-format index, no displacement", "move.l (0.w,a0,d0.l),d1", "$2230,$0900"),
    ("a scaled index from the PC", "move.w *+4(pc,d0.w*2),d1", "$323b,$0202"),
    ("rtd", "rtd #4", "$4e74,$0004"),
    ("move from ccr", "move.w ccr,d0", "$42c0"),
    ("tst.l an", "tst.l a0", "$4a88"),
    ("cas", "cas.w d0,d1,(a0)", "$0cd0,$0040"),
    ("movec", "movec d0,vbr", "$4e7b,$0801"),
]

# rtd returns through the stack, so it never reaches the end of a bare run.
BARE_SKIP = {"rtd"}


class Run:
    def __init__(self, tmp: Path, program: bool = False):
        self.tmp = tmp
        self.program = program
        self.mode = "program mode: " if program else ""
        self.n = 0
        self.passed = 0
        self.failed = 0
        self.c: M.Core | None = None
        self.bare = None
        self.intr: list[int] = []

    def ok(self, msg: str) -> None:
        self.passed += 1
        print(f"m68k-core: ok   {self.mode}{msg}")

    def bad(self, msg: str) -> None:
        self.failed += 1
        print(f"m68k-core: FAIL {self.mode}{msg}")

    def asm(self, body: str, org: int = CODE) -> bytes:
        self.n += 1
        return M.assemble(f"\torg ${org:x}\n{body}", self.tmp / f"c{self.n}.bin")

    def core(self, body: str, regs: dict | None = None):
        """Assemble `body` + `done:` at CODE on the shared core, cleared; run it to `done`."""
        code = self.asm(body + EXIT)
        c = self.c
        if c is None:
            c = self.c = M.Core(program=self.program)
            c.map(0, 0x10000)
        if self.program:
            c.blocks = {}
            c.code = (CODE, CODE + len(code))
            c.budget = 1000
        # Memory cleared; every vector at an address that is never reached.
        c.write(0, (0xFF00).to_bytes(4, "big") * 256 + bytes(0x10000 - 1024))
        c.write(CODE, code)
        for k in [f"d{n}" for n in range(8)] + [f"a{n}" for n in range(7)]:
            c.w(k, (regs or {}).get(k, 0))
        c.executed = 0
        until = CODE + len(code) - 2
        return c, c.run(CODE, until, sp=STACK)

    def control(self, name: str, body: str, regs=None, expect: dict | None = None) -> None:
        c, fault = self.core(body, regs)
        got = {k: c.r(k) for k in expect or {}}
        if fault:
            self.bad(f"control {name}: {fault}")
        elif got != (expect or {}):
            self.bad(f"control {name}: registers {got}, expected {expect}")
        elif self.program and not c.blocks:
            self.bad(f"control {name}: the block hook saw no block")
        elif not self.program and c.executed == 0:
            self.bad(f"control {name}: the code hook saw no instruction")
        else:
            self.ok(f"control {name}: clean ("
                    + (f"{len(c.blocks)} blocks checked)" if self.program
                       else f"{c.executed} instructions)"))

    def plant(self, name: str, body: str, reason: str, regs=None) -> None:
        try:
            _, fault = self.core(body, regs)
        except M.AsmError as e:
            fault = f"build: {e}"
        if fault and reason in fault:
            self.ok(f"plant {name}: caught ({fault.splitlines()[0]})")
        else:
            self.bad(f"plant {name}: {fault or 'not caught'} (expected {reason!r})")


def bare(r: Run, name: str, body: str, regs: dict) -> None:
    """Unicorn's M68000 model with no checks (one engine, cleared per run): the plant runs to
    its end."""
    code = r.asm(body + EXIT)
    if r.bare is None:
        e = U.Engine(U.ARCH_M68K, U.MODE_BIG_ENDIAN, M.CPU_M68K_M68000)
        e.map(0, 0x10000)
        r.intr = []

        @U.INTR_CB
        def hook(h, n, user):
            r.intr.append(n)
            U.uc.uc_emu_stop(h)
        e.hook(U.HOOK_INTR, hook)
        r.bare = e
    e = r.bare
    r.intr.clear()
    e.write(0, bytes(0x10000))
    e.write(CODE, code)
    e.flush()
    for k in [f"d{n}" for n in range(8)] + [f"a{n}" for n in range(7)]:
        e.reg_write(U.M68K[k], regs.get(k, 0))
    e.reg_write(U.M68K["sr"], 0x2700)
    e.reg_write(U.M68K["a7"], STACK)
    until = CODE + len(code) - 2
    err = e.start(CODE, until)
    pc = e.reg_read(U.M68K["pc"])
    if not err and not r.intr and pc == until:
        r.ok(f"bare model runs {name} to its end (MEASURED: the core's checks are needed)")
    else:
        r.bad(f"bare model on {name}: err {err}, exceptions {r.intr}, pc ${pc:x}: the control "
              "no longer shows the model's gap; re-measure docs/m68k-core.md")


def corpus(r: Run) -> None:
    lines = [x.strip() for ln in CORPUS_68000.strip().splitlines() for x in ln.split("|")]
    md = (r.c or M.Core()).md
    bad = []
    for ln in lines:
        try:
            raw = r.asm(f"\t{ln}\n")
        except M.AsmError as e:
            first = str(e).splitlines()
            bad.append(f"{ln}: {first[1] if len(first) > 1 else first[0]}")
            continue
        insn = next(md.disasm(raw, CODE, 1), None)
        why = "not decodable" if insn is None else M.not_68000(insn)
        if why or insn.size != len(raw):
            bad.append(f"{ln}: {why or f'decoded {insn.size} of {len(raw)} bytes'}")
    if bad:
        r.bad(f"control corpus: {len(bad)} of {len(lines)} 68000 forms rejected: "
              + "; ".join(bad[:6]))
    else:
        r.ok(f"control corpus: {len(lines)} 68000 forms assemble and pass the check")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tmp", type=Path, help="work directory (default: a temporary one)")
    a = ap.parse_args(argv)
    bad = M.verify_tools()
    if bad:
        for b in bad:
            print(f"m68k-core: FAIL tool pin {b}")
        return 1
    print("m68k-core: ok   tools match manifest/m68k-core.tsv")
    with tempfile.TemporaryDirectory() as td:
        tmp = a.tmp or Path(td)
        tmp.mkdir(parents=True, exist_ok=True)
        r = Run(tmp)
        odd = {"a0": DATA + 1}
        bare(r, "an odd-address move.w read", "\tmove.w (a0),d0\n", odd)
        bare(r, "an odd-address move.w write", "\tmove.w d0,(a0)\n", odd)
        bare(r, "an odd-address move.l read", "\tmove.l (a0),d0\n", odd)
        for name, _, words in NOT_68000:
            if name not in BARE_SKIP:
                bare(r, f"{name} (written as data)", f"\tdc.w {words}\n", {"a0": DATA, "d0": 3})

        checks(r)
        corpus(r)
        prog = Run(tmp, program=True)
        prog.n = r.n
        checks(prog)
        prog.plant("a write into the code", "\tlea *(pc),a0\n\tmove.b d0,(a0)\n",
                   "a write into the code")
        prog.plant("a loop past the block budget", "loop:\tbra.s loop\n",
                   "the block budget ran out")
        passed, failed = r.passed + prog.passed, r.failed + prog.failed
    print(f"m68k-core: {passed} passed, {failed} failed")
    return 1 if failed else 0


def checks(r: Run) -> None:
    """The controls and plants, on the core in r's mode."""
    odd = {"a0": DATA + 1}
    r.control("a 68000 program", """
\tmoveq #0,d7
\tlea data(pc),a0
\tmove.w (a0)+,d0
\tmove.l (a0)+,d1
\tadd.w d0,d7
\tadd.l d1,d7
\tmove.b #$99,d2
\tmove.b #$01,d3
\tmove.w #4,ccr
\tabcd d3,d2
\tmove.w d2,-(a7)
\tmove.w (a7)+,d4
\tbsr.s sub
\tmoveq #3,d5
loop:\tadd.l d5,d7
\tdbra d5,loop
\tlea 1(a0,d5.w),a1
\tmovep.w 0(a1),d6
\tbra.s out
sub:\tmovem.l d0-d1,-(a7)
\tmovem.l (a7)+,d0-d1
\trts
\tcnop 0,2
data:\tdc.w $1234
\tdc.l $00010002
\tdc.w $ab00,$cd00
out:
""", expect={"d7": 0x1234 + 0x10002 + 3 + 2 + 1 + 0, "d4": 0x0000, "d6": 0xabcd,
         "d5": 0xFFFF, "a7": STACK})
    r.control("odd byte accesses", "\tmove.b (a0),d0\n\tmove.b d0,(a0)+\n"
              "\tmove.b d0,-(a0)\n\taddq.b #1,(a0)\n", odd)
    r.control("a long at an address 2 mod 4", "\tmove.l (a0),d0\n\tmove.l d0,(a0)\n",
              {"a0": DATA + 2})
    r.plant("an odd-address move.w read", "\tmove.w (a0),d0\n",
            "address error: 2-byte read", odd)
    r.plant("an odd-address move.w write", "\tmove.w d0,(a0)\n",
            "address error: 2-byte write", odd)
    r.plant("an odd-address move.l read", "\tmove.l 2(a0),d0\n",
            "address error: 4-byte read", odd)
    r.plant("an odd-address add.w to memory", "\taddq.w #1,(a0)\n",
            "address error: 2-byte", odd)
    r.plant("an odd indexed word", "\tmoveq #3,d1\n\tmove.w (a0,d1.w),d0\n",
            "address error: 2-byte read", {"a0": DATA})
    r.plant("an odd PC", "\tjmp (a0)\n", "address error: odd PC", {"a0": CODE + 0x101})
    r.plant("an odd stack", "\tsubq.l #1,a7\n\tbsr.w *+4\n", "address error: 4-byte write")
    r.plant("an illegal instruction", "\tillegal\n", "exception 4")
    r.plant("a divide by zero", "\tmoveq #0,d0\n\tdivu.w d0,d1\n", "exception 5")
    r.plant("bfins under a CPU directive", "\tmachine 68020\n\tbfins d0,(a0){0:8}\n",
            "a CPU directive")
    r.plant("bfins under opt p=", "\topt p=68020\n\tbfins d0,(a0){0:8}\n",
            "a CPU directive")
    for name, src, words in NOT_68000:
        r.plant(f"{name} (vasm -m68000)", f"\t{src}\n", "vasm -m68000 failed",
                {"a0": DATA})
        r.plant(f"{name} (written as data)", f"\tdc.w {words}\n", "not 68000",
                {"a0": DATA})


if __name__ == "__main__":
    sys.exit(main())
