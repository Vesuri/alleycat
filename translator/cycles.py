"""The static 68000 cycle count of an emitted line (docs/translator-design.md T3, "the static
cycle table"; `make feasibility`, tools/feasibility.py, weighs it by the reference's
instruction counts).

DERIVED from the M68000 user's manual's instruction timing tables (8 MHz, no wait states, the
68000 on the A500): the effective-address times, MOVE by source and destination, and the
standard, immediate, quick, single-operand, shift, bit, Scc and branch tables. A conditional
branch counts as not taken (8 cycles in its .s form, 12 in .w) unless the caller asks for the
taken cost (10); vasm picks the branch size, so a branch without a size counts as .w. Scc counts
6 (its cost when the condition holds). A jsr counts its own 20 cycles; the callee is costed
separately (the support helpers by their straight path, runtime entries not at all).

A form outside the tables raises, so the table can not silently miss what the lowering emits.

`bus=True` rounds each instruction up to a multiple of 4 cycles: on the A500 the 68000's bus
cycles take the Chip bus's alternate slots, so an instruction whose internal cycles leave it
off that grid can wait up to 2 cycles for its next access. Counting every instruction rounded
up is an upper bound (DERIVED; consecutive internal cycles can realign).
"""

from __future__ import annotations

import re

from .flags import split

EA_BW = {"dn": 0, "an": 0, "ind": 4, "post": 4, "pre": 6, "d16": 8, "d8x": 10, "absw": 8,
         "absl": 12, "pc16": 8, "pc8x": 10, "imm": 4}
EA_L = {"dn": 0, "an": 0, "ind": 8, "post": 8, "pre": 10, "d16": 12, "d8x": 14, "absw": 12,
        "absl": 16, "pc16": 12, "pc8x": 14, "imm": 8}
MOVE_DST_BW = {"dn": 0, "an": 0, "ind": 4, "post": 4, "pre": 4, "d16": 8, "d8x": 10, "absw": 8,
               "absl": 12}
MOVE_DST_L = {"dn": 0, "an": 0, "ind": 8, "post": 8, "pre": 8, "d16": 12, "d8x": 14,
              "absw": 12, "absl": 16}
LEA = {"ind": 4, "d16": 8, "d8x": 12, "absw": 8, "absl": 12, "pc16": 8, "pc8x": 12}
JMP = {"ind": 8, "d16": 10, "d8x": 14, "absw": 10, "absl": 12, "pc16": 10, "pc8x": 14}
JSR = {"ind": 16, "d16": 18, "d8x": 22, "absw": 18, "absl": 20, "pc16": 18, "pc8x": 22}
BCC = {"bhi", "bls", "bcc", "bcs", "bne", "beq", "bvc", "bvs", "bpl", "bmi", "bge", "blt",
       "bgt", "ble"}
SCC = {"st", "sf", "shi", "sls", "scc", "scs", "sne", "seq", "svc", "svs", "spl", "smi"}


class CycleError(Exception):
    pass


def ea(op: str) -> str:
    o = op.strip().lower()
    if re.fullmatch(r"d[0-7]", o):
        return "dn"
    if re.fullmatch(r"a[0-7]|sp", o):
        return "an"
    if o.startswith("#"):
        return "imm"
    if re.fullmatch(r"\(a[0-7]\)", o):
        return "ind"
    if re.fullmatch(r"\(a[0-7]\)\+", o):
        return "post"
    if re.fullmatch(r"-\(a[0-7]\)", o):
        return "pre"
    if re.fullmatch(r"\([^,]*,\s*pc\s*,[^)]*\)|.*\(pc,[^)]*\)", o):
        return "pc8x"
    if re.fullmatch(r".*\(pc\)", o):
        return "pc16"
    if re.fullmatch(r"\([^,]*,\s*a[0-7]\s*,\s*[da][0-7](\.[wl])?\)|.*\(a[0-7],[da][0-7](\.[wl])?\)", o):
        return "d8x"
    if re.fullmatch(r".*\(a[0-7]\)", o):
        return "d16"
    if o.endswith(".w"):
        return "absw"
    return "absl"


def cost(line: str, taken: bool = False) -> int:
    mn, size, ops = split(line)
    if not mn or mn in ("dc", "ds", "even", "cnop"):
        return 0
    long = size == "l"
    table = EA_L if long else EA_BW
    e = [ea(o) for o in ops]
    if mn == "move":
        if ops[-1] == "ccr":
            return 12 + EA_BW[e[0]]
        dst = (MOVE_DST_L if long else MOVE_DST_BW)[e[1]]
        return 4 + table[e[0]] + dst
    if mn == "movea":
        return 4 + table[e[0]]
    if mn == "cmpa":
        return 6 + table[e[0]]
    if mn == "moveq":
        return 4
    if mn == "lea":
        return LEA[e[0]]
    if mn == "pea":
        return LEA[e[0]] + 8
    if mn in ("add", "sub", "and", "or", "cmp", "eor"):
        if e[-1] == "dn" and mn != "eor":
            return (6 if long else 4) + table[e[0]] + (2 if long and e[0] in ("dn", "an", "imm")
                                                         else 0)
        if e == ["dn", "dn"]:
            return 8 if long else 4
        return (12 if long else 8) + table[e[1]]
    if mn in ("adda", "suba"):
        return (6 if long else 8) + table[e[0]] + (2 if long and e[0] in ("dn", "an", "imm")
                                                     else 0)
    if mn in ("addi", "subi", "andi", "ori", "eori", "cmpi"):
        if ops[-1] == "ccr":
            return 20
        if e[1] == "dn":
            return (14 if mn == "cmpi" else 16) if long else 8
        return ((12 if mn == "cmpi" else 20) if long else (8 if mn == "cmpi" else 12)) + table[e[1]]
    if mn in ("addq", "subq"):
        if e[1] == "dn":
            return 8 if long else 4
        if e[1] == "an":
            return 8
        return (12 if long else 8) + table[e[1]]
    if mn in ("addx", "subx"):
        return 8 if long else 4
    if mn in ("neg", "negx", "not", "clr"):
        return (6 if long else 4) if e[0] == "dn" else (12 if long else 8) + table[e[0]]
    if mn == "tst":
        return 4 + table[e[0]]
    if mn in ("ext", "swap", "nop"):
        return 4
    if mn == "exg":
        return 6
    if mn in ("lsl", "lsr", "asl", "asr", "rol", "ror", "roxl", "roxr"):
        if len(ops) == 1:
            return 8 + table[e[0]]
        if e[0] != "imm":
            raise CycleError(f"a register shift count: {line.strip()}")
        n = int(ops[0].lstrip("#$"), 16 if "$" in ops[0] else 10)
        return (8 if long else 6) + 2 * n
    if mn == "btst":
        if e[1] == "dn":
            return 10 if e[0] == "imm" else 6
        return (8 if e[0] == "imm" else 4) + EA_BW[e[1]]
    if mn in SCC:
        return 6 if e[0] == "dn" else 8 + EA_BW[e[0]]
    if mn in BCC:
        if taken:
            return 10
        return 8 if size == "s" else 12
    if mn == "bra":
        return 10
    if mn == "bsr":
        return 18
    if mn == "jmp":
        return JMP[e[0]]
    if mn == "jsr":
        return JSR[e[0]]
    if mn == "rts":
        return 16
    if mn == "movem":
        regs = ops[0] if e[1] not in ("dn", "an") else ops[1]
        n = 0
        for part in regs.split("/"):
            a, _, b = part.partition("-")
            n += 1 if not b else int(b[1]) - int(a[1]) + 1
        to_mem = ops[1].startswith("-(") or not re.fullmatch(r"[da][0-7].*", ops[1])
        per = 8 if long else 4
        if to_mem:
            return 8 + per * n
        return 12 + per * n
    raise CycleError(f"no timing for: {line.strip()}")


def on_bus(c: int) -> int:
    return (c + 3) // 4 * 4


def path(lines: list[str], bus: bool = False) -> int:
    """The cost of lines run in order, conditional branches not taken."""
    return sum(on_bus(cost(ln)) if bus else cost(ln) for ln in lines)
