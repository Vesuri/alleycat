"""Lift a decoded 6502 instruction to IR (translator/ir.py).

The NMOS 6502 as documented, the semantics `make test-6502` checks against the host 6502 core
(docs/cpu-oracle.md):
- zero-page indexing (`zp,X`, `zp,Y`) and the `(zp,X)` and `(zp),Y` pointers wrap within page
  zero; absolute indexing and `(zp),Y` wrap at 16 bits;
- `JMP ($xxFF)` reads its high byte from `$xx00`;
- the stack is page 1, S wraps at 8 bits;
- JSR pushes the address of its last byte, RTS adds 1 to the pulled address, RTI does not;
- PHP and BRK push P with B and bit 5 set; PLP and RTI ignore both;
- BRK pushes the address + 2, sets I (D unchanged, as the NMOS 6502) and takes the vector at
  `$FFFE`;
- ADC and SBC follow D at run time: decimal ADC and SBC as the NMOS 6502, invalid digits
  included (ir.py `dadd`, `dsub`);
- LAX loads A and X (T14).
"""

from __future__ import annotations

from .decode import BRANCHES, Insn
from .ir import B_BIT, BIT5, FLAG_BIT, Op, T

BRANCH_FLAG = {"BPL": ("N", 0), "BMI": ("N", 1), "BVC": ("V", 0), "BVS": ("V", 1),
               "BCC": ("C", 0), "BCS": ("C", 1), "BNE": ("Z", 0), "BEQ": ("Z", 1)}
SET_CLEAR = {"CLC": ("C", 0), "SEC": ("C", 1), "CLI": ("I", 0), "SEI": ("I", 1),
             "CLV": ("V", 0), "CLD": ("D", 0), "SED": ("D", 1)}
LOADS = {"LDA": ("A",), "LDX": ("X",), "LDY": ("Y",), "LAX": ("A", "X")}
STORES = {"STA": "A", "STX": "X", "STY": "Y"}
TRANSFERS = {"TAX": ("A", "X"), "TAY": ("A", "Y"), "TXA": ("X", "A"), "TYA": ("Y", "A"),
             "TSX": ("S", "X"), "TXS": ("X", "S")}
STEPS = {"INX": ("X", "add"), "INY": ("Y", "add"), "DEX": ("X", "sub"), "DEY": ("Y", "sub")}
LOGIC = {"AND": "and", "ORA": "or", "EOR": "xor"}
COMPARES = {"CMP": "A", "CPX": "X", "CPY": "Y"}


class LiftError(Exception):
    pass


class _B:
    def __init__(self, insn: Insn):
        self.i = insn
        self.ops: list[Op] = []
        self.n = 0
        self.nl = 0

    # -- emission ---------------------------------------------------------
    def v(self, op, w, *args) -> T:
        self.n += 1
        t = T(self.n, w)
        self.ops.append(Op(op, t, args))
        return t

    def e(self, op, *args) -> None:
        self.ops.append(Op(op, None, args))

    def label(self) -> str:
        self.nl += 1
        return f"L{self.nl}"

    def at(self, label: str) -> None:
        self.e("label", label)

    def get(self, r: str) -> T:
        return self.v("get", 8, r)

    def word(self, hi, lo) -> T:
        """hi << 8 | lo as a 16-bit value."""
        h = self.v("shl", 16, self.v("zext", 16, hi), 8)
        return self.v("or", 16, h, self.v("zext", 16, lo))

    # -- addressing (each a method, so a sabotage plant can replace one) ---
    def zp_index(self, base: int, r: str) -> T:
        """zp,X and zp,Y: the sum wraps within page zero."""
        return self.v("zext", 16, self.v("add", 8, self.get(r), base))

    def abs_index(self, base: int, r) -> T:
        """abs,X, abs,Y and the (zp),Y sum: wraps at 16 bits."""
        idx = self.get(r) if isinstance(r, str) else r
        return self.v("add", 16, base, self.v("zext", 16, idx))

    def zp_pointer(self, p) -> T:
        """The 16-bit pointer at p in page zero; its high byte at p + 1 wraps within the page."""
        if isinstance(p, int):
            lo = self.v("load", 8, p & 0xFF)
            hi = self.v("load", 8, (p + 1) & 0xFF)
        else:
            lo = self.v("load", 8, self.v("zext", 16, p))
            hi = self.v("load", 8, self.v("zext", 16, self.v("add", 8, p, 1)))
        return self.word(hi, lo)

    def ind_pointer(self, a: int) -> T:
        """JMP (abs): the NMOS 6502 reads the high byte from the same page ($xxFF -> $xx00)."""
        lo = self.v("load", 8, a)
        hi = self.v("load", 8, (a & 0xFF00) | ((a + 1) & 0xFF))
        return self.word(hi, lo)

    def ea(self):
        i = self.i
        m, o = i.mode, i.operand
        if m in ("zp", "abs"):
            return o
        if m == "zpx":
            return self.zp_index(o, "X")
        if m == "zpy":
            return self.zp_index(o, "Y")
        if m == "abx":
            return self.abs_index(o, "X")
        if m == "aby":
            return self.abs_index(o, "Y")
        if m == "izx":
            return self.zp_pointer(self.v("add", 8, self.get("X"), o))
        if m == "izy":
            return self.abs_index(self.zp_pointer(o), "Y")
        raise LiftError(f"${i.addr:04X}: {i.text()}: no effective address")

    def read(self):
        m = self.i.mode
        if m == "imm":
            return self.i.operand
        if m == "acc":
            return self.get("A")
        return self.v("load", 8, self.ea())

    # -- stack ------------------------------------------------------------
    def stack_addr(self, s) -> T:
        return self.v("or", 16, self.v("zext", 16, s), 0x100)

    def push(self, val) -> None:
        s = self.get("S")
        self.e("store", self.stack_addr(s), val)
        self.e("put", "S", self.v("sub", 8, s, 1))

    def pull(self) -> T:
        s = self.v("add", 8, self.get("S"), 1)
        self.e("put", "S", s)
        return self.v("load", 8, self.stack_addr(s))

    def push_word(self, w: int) -> None:
        self.push(w >> 8 & 0xFF)
        self.push(w & 0xFF)

    def pull_word(self) -> T:
        lo = self.pull()
        hi = self.pull()
        return self.word(hi, lo)

    def p_image(self) -> T:
        """P as PHP and BRK push it: B and bit 5 set."""
        p = self.v("const", 8, 1 << B_BIT | 1 << BIT5)
        for f, bit in FLAG_BIT.items():
            b = self.v("zext", 8, self.v("flag", 1, f))
            p = self.v("or", 8, p, self.v("shl", 8, b, bit) if bit else b)
        return p

    def set_p(self, p) -> None:
        """PLP and RTI: every flag from the pulled byte; B and bit 5 are ignored."""
        for f, bit in FLAG_BIT.items():
            self.e("setflag", f, self.v("trunc", 1, self.v("shr", 8, p, bit) if bit else p))

    def ret_target(self, pulled) -> T:
        return self.v("add", 16, pulled, 1)

    def brk_return(self) -> int:
        return (self.i.addr + 2) & 0xFFFF

    # -- arithmetic -------------------------------------------------------
    def adc(self, m) -> None:
        a, c = self.get("A"), self.v("flag", 1, "C")
        dec, end = self.label(), self.label()
        self.e("br", self.v("flag", 1, "D"), dec)
        s = self.v("add", 16, self.v("zext", 16, a), self.v("zext", 16, m))
        r = self.v("trunc", 8, self.v("add", 16, s, self.v("zext", 16, c)))
        self.e("flags", "add", a, m, c, r)
        self.e("put", "A", r)
        self.e("goto", end)
        self.at(dec)
        r = self.v("dadd", 8, a, m, c)
        self.e("flags", "dadd", a, m, c, r)
        self.e("put", "A", r)
        self.at(end)

    def sbc(self, m) -> None:
        a, c = self.get("A"), self.v("flag", 1, "C")
        borrow = self.v("zext", 8, self.v("xor", 1, c, 1))
        r = self.v("sub", 8, self.v("sub", 8, a, m), borrow)
        self.e("flags", "sub", a, m, c, r)
        dec, end = self.label(), self.label()
        self.e("br", self.v("flag", 1, "D"), dec)
        self.e("put", "A", r)
        self.e("goto", end)
        self.at(dec)
        self.e("put", "A", self.v("dsub", 8, a, m, c))
        self.at(end)

    def shift(self, mnem: str):
        """ASL, LSR, ROL, ROR on A or memory."""
        acc = self.i.mode == "acc"
        addr = None if acc else self.ea()
        a = self.get("A") if acc else self.v("load", 8, addr)
        if mnem in ("ASL", "ROL"):
            r = self.v("shl", 8, a, 1)
            if mnem == "ROL":
                r = self.v("or", 8, r, self.v("zext", 8, self.v("flag", 1, "C")))
            kind = "shl"
        else:
            r = self.v("shr", 8, a, 1)
            if mnem == "ROR":
                r = self.v("or", 8, r, self.v("shl", 8, self.v("zext", 8, self.v("flag", 1, "C")), 7))
            kind = "shr"
        self.e("flags", kind, a, 0, 0, r)
        if acc:
            self.e("put", "A", r)
        else:
            self.e("store", addr, r)


def lift(i: Insn) -> list[Op]:
    b = _B(i)
    mn = i.mnem
    if mn in LOADS:
        v = b.read()
        if isinstance(v, int):
            v = b.v("const", 8, v)
        for r in LOADS[mn]:
            b.e("put", r, v)
        b.e("flags", "nz", 0, 0, 0, v)
    elif mn in STORES:
        b.e("store", b.ea(), b.get(STORES[mn]))
    elif mn in TRANSFERS:
        src, dst = TRANSFERS[mn]
        v = b.get(src)
        b.e("put", dst, v)
        if dst != "S":
            b.e("flags", "nz", 0, 0, 0, v)
    elif mn in STEPS:
        r, op = STEPS[mn]
        v = b.v(op, 8, b.get(r), 1)
        b.e("put", r, v)
        b.e("flags", "nz", 0, 0, 0, v)
    elif mn in ("INC", "DEC"):
        addr = b.ea()
        v = b.v("add" if mn == "INC" else "sub", 8, b.v("load", 8, addr), 1)
        b.e("store", addr, v)
        b.e("flags", "nz", 0, 0, 0, v)
    elif mn in ("ASL", "LSR", "ROL", "ROR"):
        b.shift(mn)
    elif mn in LOGIC:
        v = b.v(LOGIC[mn], 8, b.get("A"), b.read())
        b.e("put", "A", v)
        b.e("flags", "nz", 0, 0, 0, v)
    elif mn == "BIT":
        m = b.read()
        a = b.get("A")
        b.e("flags", "bit", a, m, 0, b.v("and", 8, a, m))
    elif mn in COMPARES:
        a, m = b.get(COMPARES[mn]), b.read()
        b.e("flags", "cmp", a, m, 0, b.v("sub", 8, a, m))
    elif mn == "ADC":
        b.adc(b.read())
    elif mn == "SBC":
        b.sbc(b.read())
    elif mn in BRANCHES:
        f, want = BRANCH_FLAG[mn]
        c = b.v("flag", 1, f)
        if not want:
            c = b.v("xor", 1, c, 1)
        go, end = b.label(), b.label()
        b.e("br", c, go)
        b.e("goto", end)
        b.at(go)
        b.e("jump", i.target)
        b.at(end)
    elif mn == "JMP":
        b.e("jump", i.target if i.mode == "abs" else b.ind_pointer(i.operand))
    elif mn == "JSR":
        b.push_word((i.addr + 2) & 0xFFFF)
        b.e("call", i.target)
    elif mn == "RTS":
        b.e("ret", b.ret_target(b.pull_word()))
    elif mn == "RTI":
        b.set_p(b.pull())
        b.e("rti", b.pull_word())
    elif mn == "BRK":
        b.push_word(b.brk_return())
        b.push(b.p_image())
        b.e("setflag", "I", 1)
        b.e("brk", b.word(b.v("load", 8, 0xFFFF), b.v("load", 8, 0xFFFE)))
    elif mn == "PHA":
        b.push(b.get("A"))
    elif mn == "PHP":
        b.push(b.p_image())
    elif mn == "PLA":
        v = b.pull()
        b.e("put", "A", v)
        b.e("flags", "nz", 0, 0, 0, v)
    elif mn == "PLP":
        b.set_p(b.pull())
    elif mn in SET_CLEAR:
        f, v = SET_CLEAR[mn]
        b.e("setflag", f, v)
    elif mn == "NOP":
        pass
    else:
        raise LiftError(f"${i.addr:04X}: {i.text()}: no semantics")
    return b.ops
