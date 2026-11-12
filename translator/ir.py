"""Per-instruction semantic IR (docs/translator-design.md, "IR and semantics").

An instruction lifts to a list of `Op`s over temporaries `T(n, w)` (w in bits: 1, 8, 16).
Value arguments are temporaries or int constants (read at the destination width). The guest
registers A, X, Y and S are 8-bit; the flags N, V, D, I, Z and C are single bits. B and bit 5
exist only in a pushed image of P (PHP, BRK), as the 6502 writes them.

Value ops (dst = result):
  const v | get r | flag f | load addr (one byte at a 16-bit address)
  add sub and or xor a b | not a | shl shr a n | zext trunc a (to dst width)
  eq ne ltu a b (dst w=1) | select c a b
  dadd dsub a b c: the NMOS 6502's decimal ADC and SBC result (w=8); c is the carry in
Effects:
  put r v | setflag f v | store addr v
  flags kind a b c r: define the flags `kind` writes (FLAG_KINDS) from the operands a and b,
    the carry in c and the result r
Local control: label L | goto L | br c L (taken when c != 0)
Exits (end the instruction; without one it falls through to the next PC):
  jump pc | call pc | ret pc | rti pc | brk pc
Call, return and BRK exits carry targets only; the stack traffic is explicit ops.
"""

from __future__ import annotations

from dataclasses import dataclass

FLAGS = ("N", "V", "D", "I", "Z", "C")
FLAG_BIT = {"N": 7, "V": 6, "D": 3, "I": 2, "Z": 1, "C": 0}
B_BIT, BIT5 = 4, 5

# kind -> the flags it writes. Every flag the NMOS 6502 writes has a defined value, decimal
# mode included, so there is no undefined set (lesson 38 masks nothing here).
FLAG_KINDS = {
    "nz": {"N", "Z"},                   # loads, transfers, logic, INC/DEC: from r
    "add": {"N", "V", "Z", "C"},        # binary ADC
    "sub": {"N", "V", "Z", "C"},        # SBC, binary and decimal (NMOS: flags from binary)
    "dadd": {"N", "V", "Z", "C"},       # decimal ADC (NMOS: Z binary, N and V intermediate)
    "cmp": {"N", "Z", "C"},             # CMP, CPX, CPY
    "bit": {"N", "V", "Z"},             # BIT: N, V from b; Z from a & b
    "shl": {"N", "Z", "C"},             # ASL, ROL: C from bit 7 of a
    "shr": {"N", "Z", "C"},             # LSR, ROR: C from bit 0 of a
}

EXITS = {"jump", "call", "ret", "rti", "brk"}


@dataclass(frozen=True)
class T:
    n: int
    w: int

    def __str__(self) -> str:
        return f"t{self.n}"


@dataclass(frozen=True)
class Op:
    op: str
    dst: T | None
    args: tuple

    def __str__(self) -> str:
        a = ", ".join(str(x) if not isinstance(x, int) else f"0x{x:x}" for x in self.args)
        if self.dst is None:
            return f"{self.op} {a}".rstrip()
        return f"{self.dst}:{self.dst.w} = {self.op} {a}".rstrip()


def mask(w: int) -> int:
    return (1 << w) - 1
