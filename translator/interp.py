"""Host interpreter for the IR: the semantics under test in the 6502 differential
(`make test-6502`, tests/m6502_diff.py).

Guest memory is a flat 64 KB, byte-exact, all RAM: the interpreter is the CPU alone, as the
oracle is (docs/cpu-oracle.md, "Not covered"). Every load and store is recorded in order in
`State.accesses`, so the differential can check which addresses an instruction touches.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .decode import decode
from .ir import FLAG_BIT, FLAGS, Op, T, mask
from .sem import lift

REGS = ("A", "X", "Y", "S")


class InterpError(Exception):
    pass


@dataclass
class Exit:
    kind: str               # fallthrough, jump, call, ret, rti, brk


@dataclass
class State:
    regs: dict[str, int]
    flags: dict[str, int]
    mem: bytearray
    pc: int = 0
    accesses: list[tuple[int, str, int]] = field(default_factory=list)   # (addr, r|w, value)

    @classmethod
    def from_p(cls, a: int, x: int, y: int, s: int, p: int, pc: int, mem) -> 'State':
        return cls({"A": a, "X": x, "Y": y, "S": s},
                   {f: p >> bit & 1 for f, bit in FLAG_BIT.items()}, bytearray(mem), pc)

    def p(self) -> int:
        """P with N, V, D, I, Z and C; B and bit 5 clear."""
        return sum(self.flags[f] << FLAG_BIT[f] for f in FLAGS)

    def load(self, addr: int) -> int:
        v = self.mem[addr]
        self.accesses.append((addr, "r", v))
        return v

    def store(self, addr: int, v: int) -> None:
        self.mem[addr] = v
        self.accesses.append((addr, "w", v))


def status(kind: str, a: int, b: int, c: int, r: int) -> dict[str, int]:
    """The flags a flags op defines (ir.FLAG_KINDS)."""
    nz = {"N": r >> 7 & 1, "Z": int(r == 0)}
    if kind == "nz":
        return nz
    if kind == "add":
        return {**nz, "C": int(a + b + c > 0xFF), "V": ((a ^ r) & (b ^ r)) >> 7 & 1}
    if kind == "sub":
        return {**nz, "C": int(a - b - (1 - c) >= 0), "V": ((a ^ b) & (a ^ r)) >> 7 & 1}
    if kind == "dadd":
        return decimal_add_flags(a, b, c)
    if kind == "cmp":
        return {**nz, "C": int(a >= b)}
    if kind == "bit":
        return {"N": b >> 7 & 1, "V": b >> 6 & 1, "Z": int(r == 0)}
    if kind == "shl":
        return {**nz, "C": a >> 7 & 1}
    if kind == "shr":
        return {**nz, "C": a & 1}
    raise InterpError(f"flags kind {kind}")


def _decimal_add(a: int, b: int, c: int) -> tuple[int, int]:
    """NMOS decimal ADC before the high-digit adjustment: (low digit sum, full sum)."""
    lo = (a & 0x0F) + (b & 0x0F) + c
    if lo >= 0x0A:
        lo = ((lo + 0x06) & 0x0F) + 0x10
    return lo, (a & 0xF0) + (b & 0xF0) + lo


def decimal_add(a: int, b: int, c: int) -> int:
    """Decimal ADC's A: the high digit adjusted when the sum reaches $A0."""
    _, s = _decimal_add(a, b, c)
    if s >= 0xA0:
        s += 0x60
    return s & 0xFF


def decimal_add_flags(a: int, b: int, c: int) -> dict[str, int]:
    """NMOS decimal ADC: C from the adjusted sum, N and V from the sum before the high-digit
    adjustment (signed), Z from the binary sum."""
    lo, s = _decimal_add(a, b, c)
    signed = (a & 0xF0) - (a & 0x80) * 2 + (b & 0xF0) - (b & 0x80) * 2 + lo
    return {"C": int(s + (0x60 if s >= 0xA0 else 0) >= 0x100), "N": s >> 7 & 1,
            "V": int(signed < -128 or signed > 127), "Z": int((a + b + c) & 0xFF == 0)}


def decimal_sub(a: int, b: int, c: int) -> int:
    """NMOS decimal SBC's A (its flags are the binary SBC's)."""
    lo = (a & 0x0F) - (b & 0x0F) + c - 1
    if lo < 0:
        lo = ((lo - 0x06) & 0x0F) - 0x10
    s = (a & 0xF0) - (b & 0xF0) + lo
    if s < 0:
        s -= 0x60
    return s & 0xFF


def execute(ops: list[Op], s: State, pc: int, next_pc: int) -> Exit:
    """Run one instruction's IR on `s`; sets s.pc."""
    labels = {o.args[0]: k for k, o in enumerate(ops) if o.op == "label"}
    env: dict[T, int] = {}

    def val(x, w: int) -> int:
        return env[x] if isinstance(x, T) else x & mask(w)

    k = 0
    while k < len(ops):
        o = ops[k]
        k += 1
        op, d, a = o.op, o.dst, o.args
        w = d.w if d else 8
        if op == "const":
            env[d] = a[0] & mask(w)
        elif op == "get":
            env[d] = s.regs[a[0]]
        elif op == "flag":
            env[d] = s.flags[a[0]]
        elif op == "load":
            env[d] = s.load(val(a[0], 16))
        elif op in ("add", "sub", "and", "or", "xor"):
            x, y = val(a[0], w), val(a[1], w)
            r = {"add": x + y, "sub": x - y, "and": x & y, "or": x | y, "xor": x ^ y}[op]
            env[d] = r & mask(w)
        elif op == "not":
            env[d] = ~val(a[0], w) & mask(w)
        elif op in ("shl", "shr"):
            x, n = val(a[0], w), val(a[1], 8)
            env[d] = (x << n if op == "shl" else x >> n) & mask(w)
        elif op in ("zext", "trunc"):
            env[d] = val(a[0], 16) & mask(w)
        elif op in ("eq", "ne", "ltu"):
            ww = next((x.w for x in a if isinstance(x, T)), 16)
            x, y = val(a[0], ww), val(a[1], ww)
            env[d] = int({"eq": x == y, "ne": x != y, "ltu": x < y}[op])
        elif op == "select":
            env[d] = val(a[1], w) if val(a[0], 1) else val(a[2], w)
        elif op in ("dadd", "dsub"):
            x, y, c = val(a[0], 8), val(a[1], 8), val(a[2], 1)
            env[d] = decimal_add(x, y, c) if op == "dadd" else decimal_sub(x, y, c)
        elif op == "put":
            s.regs[a[0]] = val(a[1], 8)
        elif op == "setflag":
            s.flags[a[0]] = val(a[1], 1)
        elif op == "store":
            s.store(val(a[0], 16), val(a[1], 8))
        elif op == "flags":
            kind = a[0]
            s.flags.update(status(kind, val(a[1], 8), val(a[2], 8), val(a[3], 1), val(a[4], 8)))
        elif op == "label":
            pass
        elif op == "goto":
            k = labels[a[0]]
        elif op == "br":
            if val(a[0], 1):
                k = labels[a[1]]
        elif op in ("jump", "call", "ret", "rti", "brk"):
            s.pc = val(a[0], 16)
            return Exit(op)
        else:
            raise InterpError(f"op {op}")
    s.pc = next_pc
    return Exit("fallthrough")


def step(s: State):
    """Fetch, decode, lift and execute the instruction at PC."""
    i = decode(s.mem, s.pc)
    return execute(lift(i), s, i.addr, (i.addr + i.size) & 0xFFFF), i
