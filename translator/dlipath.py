"""A DLI handler's paths (docs/translator-design.md T17 point 5), for the cache's log bound and
its indexed chip stores: the instructions' IR (translator/sem.py) run from the handler's entry
with a register or flag known only where the handler set it from constants.

A value is an int or None, unknown: the entry's registers and flags and every read are unknown,
and an op on an unknown value gives one. A branch on a known flag goes its one way, one on an
unknown flag both ways. A path ends at the RTI. A path of more than MAX_STEPS instructions, more
than MAX_PATHS paths, an exit other than a fall-through, a constant jump or the RTI, and an
access an instruction's check refuses make the handler unbounded (Unbounded, with the reason).
"""

from __future__ import annotations

from typing import Callable

from .decode import Insn
from .interp import decimal_add, decimal_sub, status
from .ir import FLAG_KINDS, FLAGS, Op, T, mask
from .sem import lift

MAX_STEPS = 256         # instructions on a path
MAX_PATHS = 4096        # paths, ended and pending
REGS = ("A", "X", "Y", "S")


class Unbounded(Exception):
    pass


# an access: the instruction, its address (None unknown) and "r" or "w"; raises Unbounded
Access = Callable[[Insn, "int | None", str], None]


def _binary(op: str, x: int, y: int) -> int:
    return {"add": x + y, "sub": x - y, "and": x & y, "or": x | y, "xor": x ^ y}[op]


def outcomes(i: Insn, ops: list[Op], regs: dict, flags: dict, access: Access) -> list[tuple]:
    """Every way the instruction's IR can go from (regs, flags): (regs, flags, exit, target),
    exit "fallthrough" or the IR's exit op, target its address or None."""
    labels = {o.args[0]: k for k, o in enumerate(ops) if o.op == "label"}
    out: list[tuple] = []

    def go(k: int, env: dict, regs: dict, flags: dict) -> None:
        def val(x, w: int):
            if isinstance(x, T):
                return env[x]
            return x & mask(w)

        while k < len(ops):
            o = ops[k]
            k += 1
            op, d, a = o.op, o.dst, o.args
            w = d.w if d else 8
            if op == "const":
                env[d] = a[0] & mask(w)
            elif op == "get":
                env[d] = regs[a[0]]
            elif op == "flag":
                env[d] = flags[a[0]]
            elif op == "load":
                ea = val(a[0], 16)
                access(i, ea, "r")
                env[d] = None
            elif op in ("add", "sub", "and", "or", "xor"):
                x, y = val(a[0], w), val(a[1], w)
                env[d] = None if x is None or y is None else _binary(op, x, y) & mask(w)
            elif op == "not":
                x = val(a[0], w)
                env[d] = None if x is None else ~x & mask(w)
            elif op in ("shl", "shr"):
                x, n = val(a[0], w), val(a[1], 8)
                env[d] = None if x is None or n is None else \
                    (x << n if op == "shl" else x >> n) & mask(w)
            elif op in ("zext", "trunc"):
                x = val(a[0], 16)
                env[d] = None if x is None else x & mask(w)
            elif op in ("eq", "ne", "ltu"):
                ww = next((x.w for x in a if isinstance(x, T)), 16)
                x, y = val(a[0], ww), val(a[1], ww)
                env[d] = None if x is None or y is None else \
                    int({"eq": x == y, "ne": x != y, "ltu": x < y}[op])
            elif op == "select":
                c, x, y = val(a[0], 1), val(a[1], w), val(a[2], w)
                env[d] = (x if c else y) if c is not None else (x if x == y else None)
            elif op in ("dadd", "dsub"):
                x, y, c = val(a[0], 8), val(a[1], 8), val(a[2], 1)
                env[d] = None if None in (x, y, c) else \
                    (decimal_add(x, y, c) if op == "dadd" else decimal_sub(x, y, c))
            elif op == "put":
                regs = {**regs, a[0]: val(a[1], 8)}
            elif op == "setflag":
                flags = {**flags, a[0]: val(a[1], 1)}
            elif op == "store":
                access(i, val(a[0], 16), "w")
            elif op == "flags":
                kind = a[0]
                x, y, c, r = val(a[1], 8), val(a[2], 8), val(a[3], 1), val(a[4], 8)
                need = (r,) if kind == "nz" else (x, y, c, r)
                if None in need:
                    flags = {**flags, **{f: None for f in FLAG_KINDS[kind]}}
                else:
                    flags = {**flags, **status(kind, x or 0, y or 0, c or 0, r)}
            elif op == "label":
                pass
            elif op == "goto":
                k = labels[a[0]]
            elif op == "br":
                c = val(a[0], 1)
                if c is None:           # both ways: taken here, not taken below
                    go(labels[a[1]], dict(env), regs, flags)
                elif c:
                    k = labels[a[1]]
            elif op in ("jump", "call", "ret", "rti", "brk"):
                out.append((regs, flags, op, val(a[0], 16)))
                return
            else:
                raise Unbounded(f"${i.addr:04X}: IR op {op}")
        out.append((regs, flags, "fallthrough", None))

    go(0, {}, dict(regs), dict(flags))
    return out


def bound(insns: dict[int, Insn], entry: int, cost: Callable[[Insn], int], access: Access) -> int:
    """The most a path from `entry` to its RTI costs, each instruction it runs cost(insn)."""
    best, ended = 0, 0
    todo = [(entry, {r: None for r in REGS}, {f: None for f in FLAGS}, 0, 0)]
    lifted: dict[int, list[Op]] = {}
    while todo:
        pc, regs, flags, steps, n = todo.pop()
        if steps == MAX_STEPS:
            raise Unbounded(f"a path from ${entry:04X} passes {MAX_STEPS} instructions")
        i = insns.get(pc)
        if i is None:
            raise Unbounded(f"${pc:04X} is no instruction")
        if pc not in lifted:
            lifted[pc] = lift(i)
        n += cost(i)
        for r2, f2, kind, target in outcomes(i, lifted[pc], regs, flags, access):
            if kind == "rti":
                ended += 1
                best = max(best, n)
                continue
            if kind == "fallthrough":
                nxt = (pc + i.size) & 0xFFFF
            elif kind == "jump" and target is not None:
                nxt = target
            else:
                raise Unbounded(f"${pc:04X}: {i.mnem} leaves the handler's paths ({kind})")
            todo.append((nxt, r2, f2, steps + 1, n))
        if ended + len(todo) > MAX_PATHS:
            raise Unbounded(f"more than {MAX_PATHS} paths from ${entry:04X}")
    return best
