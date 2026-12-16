"""The interrupt footprint proof (docs/translator-design.md T13), run by `make gen`.

Asynchronous delivery is safe when no main-code instruction can be seen half done by an
interrupt. An interrupt can only come between two 68000 instructions, so the proof is about
the guest-memory touches of each main-code instruction's lowering: if two of them reach the
interrupt footprint (what a handler, or the runtime's OS VBI and keyboard service, may write), a
handler running between them would be seen half done. That fails generation.

Re-derived here, from the CFG and the lowering:
- the handlers (VBI and DLI entries) and the instructions they reach, which main code must not
  reach;
- the footprint: the handlers' constant non-chip stores, the ranges of their indexed stores,
  their pointer stores (any address), and the runtime's OS RAM writes (`RUNTIME_WRITES`);
- per main-code instruction, its guest-memory touches by kind and range, and the count of
  guest-memory lines in its lowering, which must agree with them;
- a memory shift with two touches of the footprint (the 68000 has no byte shift of memory)
  is lowered masked (`atomic`, `lower.Ctx.atomic`): INTENA's master bit cleared before its
  load and set after its store, which the proof checks in the lowering; any other
  instruction with two touches fails;
- every handler ADC and SBC takes D at run time (T7), every handler ends at depth 0 (the stack
  analysis), and the delivery saves every register and the CCR, so the handlers are transparent.

The guest stack is not footprint: a handler pushes below S, which main code never reads (T13,
"the frame bytes").
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import chips, flow, smc
from .flags import split

# The OS RAM the runtime's OS services write during an interrupt: the VBI (RTCLOK, ATRACT and
# the attract colour state, the timers, the controller shadows) and the keyboard IRQ (CH, CH1,
# KEYDEL, SRTIMR, ATRACT, SSFLAG; src/runtime/vbi.cpp). docs/external-surface.md, "The OS".
RUNTIME_WRITES = ((0x0012, 0x0014, "RTCLOK"), (0x004D, 0x004F, "ATRACT, DRKMSK, COLRSH"),
                  (0x0218, 0x022B, "CDTMV1-5, CDTMA1-2, CDTMF3-5, SRTIMR"),
                  (0x0270, 0x0287, "PADDL0-7, STICK0-3, PTRIG0-7, STRIG0-3"),
                  (0x02F1, 0x02F2, "KEYDEL, CH1"), (0x02FC, 0x02FC, "CH"),
                  (0x02FF, 0x02FF, "SSFLAG"))
ANY = (0x0000, 0xFFFF)
GUEST_OPERAND = re.compile(r"\(a6\)|\(0,a[06],d[0-7]\.w\)")


class IrqError(Exception):
    pass


@dataclass
class Proof:
    footprint: list[tuple[int, int, str]]
    handlers: int
    handler_insns: int
    main_insns: int
    touching: int            # main-code instructions with a touch on the footprint
    rows: list[tuple]
    runtime_d: int           # handler ADC and SBC sites that take D at run time
    masked: int              # main-code shifts lowered with interrupts masked


def touches(i, operand_bytes=None, opcode_check=None) -> list[tuple[str, int, int]]:
    """The guest-memory touches of an instruction as the lowering makes them: (kind, lo, hi).
    Stack accesses through a4 are left out; chip-page accesses go to runtime entries."""
    m, o = i.mode, i.operand
    out: list[tuple[str, int, int]] = []
    if operand_bytes:                               # T12: the operand read from the code
        lo, hi = operand_bytes
        if smc.operand_word(lo, hi):
            out.append(("read", lo, hi))
        else:
            out += [("read", hi, hi), ("read", lo, lo)]
    if i.mnem == "JMP" and m == "ind":
        hi = (o & 0xFF00) | ((o + 1) & 0xFF)
        return [("read", hi, hi), ("read", o, o)]
    if m in ("imp", "acc", "imm", "rel") or i.mnem in ("JMP", "JSR"):
        return out
    rw = "write" if i.mnem in ("STA", "STX", "STY") else "rmw" if i.writes_memory() else "read"
    n = 2 if i.mnem in ("ASL", "LSR", "ROL", "ROR") else 1         # load, then store
    if operand_bytes:
        out += [(rw,) + ANY]
    elif m in ("zp", "abs"):
        if not chips.in_chips(o):
            out += [(rw, o, o)] * n
    elif m in ("abx", "aby"):
        if not chips.in_chips(o):
            out += [(rw, o, o + 0xFF)] * n
    elif m in ("zpx", "zpy"):
        out += [(rw, 0, 0xFF)] * n
    elif m == "izy":
        if o & 1 or o == 0xFF:
            out += [("read", (o + 1) & 0xFF, (o + 1) & 0xFF), ("read", o, o)]
        else:
            out += [("read", o, o + 1)]                 # one word read
        out += [(rw,) + ANY]
    elif m == "izx":
        out += [("read", 0, 0xFF), ("read", 0, 0xFF), (rw,) + ANY]
    else:
        raise IrqError(f"${i.addr:04X}: mode {m}")
    if opcode_check:
        out.append(("read", opcode_check[0], opcode_check[0]))
    return out


def guest_lines(lines: list[str]) -> int:
    """Main-path lines of a lowering with a guest-memory operand."""
    n = 0
    for ln in lines:
        mn, _, ops = split(ln)
        if mn and any(GUEST_OPERAND.search(o) for o in ops) and mn != "lea":
            n += 1
    return n


def meets(lo: int, hi: int, fp) -> bool:
    return any(lo <= b and a <= hi for a, b, _ in fp)


SHIFTS = ("ASL", "LSR", "ROL", "ROR")


def regions(prog, n: str = "game") -> tuple[set, set]:
    p = prog.p[n]
    reach_h = flow.closure(p, sorted(p.handlers))
    reach_main = flow.closure(p, p.mains)
    shared = reach_h & reach_main
    if shared:
        raise IrqError(f"{len(shared)} instructions reachable from main code and a handler, "
                       f"e.g. ${min(shared):04X}")
    return reach_h, reach_main


def footprint(prog, n: str = "game") -> list[tuple[int, int, str]]:
    """What a handler or the runtime's interrupt-time services may write."""
    ins = prog.cfgs[n].insns
    fp: list[tuple[int, int, str]] = list(RUNTIME_WRITES)
    for a in sorted(regions(prog, n)[0]):
        i = ins[a]
        if i.writes_memory():
            for kind, lo, hi in touches(i, prog.forms.operand.get((n, a))):
                if kind != "read":
                    fp.append((lo, hi, f"handler ${a:04X} {i.text()}"))
    return fp


def on_footprint(prog, n: str, a: int, fp) -> list[tuple[str, int, int]]:
    i = prog.cfgs[n].insns[a]
    t = touches(i, prog.forms.operand.get((n, a)), prog.forms.opcode.get((n, a)))
    return [x for x in t if meets(x[1], x[2], fp)]


def atomic(prog, n: str = "game") -> set[int]:
    """Main-code memory shifts with two touches of the footprint: lowered masked."""
    if n != "game":
        return set()
    fp = footprint(prog, n)
    ins = prog.cfgs[n].insns
    return {a for a in regions(prog, n)[1]
            if ins[a].mnem in SHIFTS and len(on_footprint(prog, n, a, fp)) > 1}


def masked(lines: list[str]) -> bool:
    """The mask is set before the first guest-memory line and cleared after the last."""
    from .lower import MASK, UNMASK
    body = [ln.strip() for ln in lines if ln.startswith("\t")]
    g = [k for k, ln in enumerate(body) if guest_lines(["\t" + ln])]
    m = [k for k, ln in enumerate(body) if ln == MASK]
    u = [k for k, ln in enumerate(body) if ln == UNMASK]
    return bool(g) and len(m) == 1 and len(u) == 1 and m[0] < g[0] and u[0] > g[-1]


def prove(prog, units) -> Proof:
    """prog: emit.Program; units: its lowered units (their main-path lines per instruction)."""
    n = "game"
    ins = prog.cfgs[n].insns
    reach_h, reach_main = regions(prog, n)
    fp = footprint(prog, n)
    runtime_d = sum(1 for a in reach_h if ins[a].mnem in ("ADC", "SBC")
                    and prog.static_d(n, a) is None)     # D from the interrupted code (T7)
    rows, touching, nmasked = [], 0, 0
    main = units[n].main
    for a in sorted(reach_main):
        i = ins[a]
        t = touches(i, prog.forms.operand.get((n, a)), prog.forms.opcode.get((n, a)))
        lines = main.get(a, [])
        got = guest_lines(lines)
        if got != len(t):
            raise IrqError(f"${a:04X} {i.text()}: {got} guest-memory lines in the lowering, the "
                           f"model says {len(t)}")
        on = [x for x in t if meets(x[1], x[2], fp)]
        if on:
            touching += 1
            rows.append((a, i.text(), len(t), len(on)))
        if len(on) > 1:
            if i.mnem in SHIFTS and masked(lines):
                nmasked += 1
                continue
            raise IrqError(f"${a:04X} {i.text()}: {len(on)} touches of the interrupt footprint "
                           f"in one instruction ({', '.join(f'${x[1]:04X}-${x[2]:04X}' for x in on)})"
                           + (" and its lowering is not masked" if i.mnem in SHIFTS else ""))
    return Proof(fp, len(prog.p[n].handlers), len(reach_h), len(reach_main), touching, rows,
                 runtime_d, nmasked)
