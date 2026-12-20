"""Table handlers (docs/translator-design.md T17 point 1, O14): a DLI handler that has, for each
value of its counter, one path, whose chip writes take constants or the byte at an address fixed by
the counter.

The handler's code is run from its entry for each counter value c in [0, COUNTERS) with the
instructions' IR (translator/dlipath.py), its entry's registers and flags unknown, every read of
memory unknown (a Mem of its address), and the counter's first read, LDX, LDY or LDA absolute of
the counter's address as the handler's first read of memory, known as c. A branch on an unknown
flag, an exit other than a fall-through, a constant jump or the RTI, a read of the chips, a store
to the chips other than to a DLI_TIMED register by constant address, a store to memory other than
a push (below main code's S) and the counter's one increment (INC of the counter), a timed write
whose value is unknown and not a Mem, a source in the OS's RAM (below OS_RAM_END, which the
runtime's OS services write outside main code's stores) or the counter's byte, and a path past
dlipath.MAX_STEPS instructions refuse the handler.

Each counter value's writes, in path order: the register's latch index (chips.LATCH), the value's
source (a constant, or the address of the byte it is), and the write's end in the handler's
counted cycles (translator/clock.py: the charges of the blocks entered, less what the block counts
after the store), as the generated handler's timed entry gives it to rt_present_dli_w (4 cycles).
"""

from __future__ import annotations

from dataclasses import dataclass

from . import chips, dlipath
from .ir import FLAGS
from .sem import lift

COUNTERS = 32           # emit.DLI_INDEX_MAX: the counter values a frame's DLIs take
OS_RAM_END = 0x0480     # the OS's RAM, $0000-$047F: the runtime's OS services write it


class NotTable(Exception):
    pass


@dataclass(frozen=True)
class Write:
    latch: int          # the register's latch index
    const: bool         # the value a constant (src the byte), else the byte at address src
    src: int
    end: int            # the store's end, in the handler's counted cycles


@dataclass(frozen=True)
class Table:
    handler: int
    counter: int                        # the counter's address
    writes: tuple[tuple[Write, ...], ...]   # by counter value

    def readers(self) -> dict[int, int]:
        """Each source address and the counter values whose writes read it, a bit each."""
        out: dict[int, int] = {}
        for c, row in enumerate(self.writes):
            for w in row:
                if not w.const:
                    out[w.src] = out.get(w.src, 0) | 1 << c
        return dict(sorted(out.items()))


LOADS = {"LDX": "X", "LDY": "Y", "LDA": "A"}
STORES = {"STA": "A", "STX": "X", "STY": "Y"}


def latch(addr: int) -> int:
    """A timed register's index in the runtime's latch (entries.s: GTIA $00-$1F, ANTIC $40-$4F)."""
    if addr >> 8 == 0xD0:
        return addr & 0x1F
    if addr >> 8 == 0xD4:
        return 0x40 | (addr & 0x0F)
    raise NotTable(f"${addr:04X}: a timed register outside GTIA and ANTIC")


def counter_of(insns: dict, h: int) -> int:
    """The counter's address: the handler's first read of memory, an absolute load before any
    branch."""
    pc = h
    for _ in range(dlipath.MAX_STEPS):
        i = insns.get(pc)
        if i is None:
            raise NotTable(f"${pc:04X} is no instruction")
        if i.mnem in LOADS and i.mode == "abs" and not chips.in_chips(i.operand):
            return i.operand
        if i.mode not in ("imp", "acc", "imm") or i.mnem in ("RTI", "JMP", "JSR") or \
                i.mnem.startswith("B"):
            raise NotTable(f"${pc:04X}: {i.text()} before the counter's read")
        pc = (pc + i.size) & 0xFFFF
    raise NotTable("no counter read")


def table(insns: dict, h: int, charge: dict, remaining: dict) -> Table:
    """The handler's table, or NotTable with the reason. charge and remaining: translator/clock.py's
    for the handler's code."""
    counter = counter_of(insns, h)
    lifted: dict = {}
    rows = []
    for c in range(COUNTERS):
        regs = {r: None for r in dlipath.REGS}
        flags = {f: None for f in FLAGS}
        pc, at, out, read_counter, incs = h, 0, [], False, 0

        def access(i, ea, rw):
            if ea is not None and chips.in_chips(ea):
                if rw != "w" or i.mode != "abs":
                    raise NotTable(f"${i.addr:04X}: a chip access other than a timed store")
                e = chips.entry(ea, "w")
                if e not in chips.DLI_TIMED:
                    raise NotTable(f"${i.addr:04X}: a store to {e}")
            elif rw == "w" and i.mnem in ("PHA", "PHP"):
                pass                # below main code's S, which no replay writes (T17 point 5)
            elif rw == "w" and ea == counter and i.mnem == "INC" and i.mode == "abs":
                pass                # c + 1: the runtime applies it
            elif rw == "w":
                raise NotTable(f"${i.addr:04X}: a store into memory other than the counter's "
                               f"INC")
            return None

        for _ in range(dlipath.MAX_STEPS):
            i = insns.get(pc)
            if i is None:
                raise NotTable(f"${pc:04X} is no instruction")
            if pc not in lifted:
                lifted[pc] = lift(i)
            at += charge.get(pc, 0)
            outs = dlipath.outcomes(i, lifted[pc], regs, flags, access)
            if i.mnem in LOADS and i.mode == "abs" and i.operand == counter and not read_counter:
                r = LOADS[i.mnem]
                outs = [({**o[0], r: c}, {**o[1], "Z": int(c == 0), "N": c >> 7}, o[2], o[3])
                        for o in outs]
                read_counter = True
            if len(outs) != 1:
                raise NotTable(f"${pc:04X}: a branch on a flag the counter does not decide "
                               f"(counter {c})")
            regs, flags, kind, target = outs[0]
            if i.mnem in STORES and i.mode == "abs" and chips.in_chips(i.operand):
                v = regs[STORES[i.mnem]]
                if isinstance(v, int):
                    w = Write(latch(i.operand), True, v, 0)
                elif isinstance(v, dlipath.Mem):
                    if v.addr < OS_RAM_END or v.addr == counter:
                        raise NotTable(f"${pc:04X}: a timed write of ${v.addr:04X}, in the OS's "
                                       f"RAM or the counter (counter {c})")
                    w = Write(latch(i.operand), False, v.addr, 0)
                else:
                    raise NotTable(f"${pc:04X}: a timed write of an unknown value (counter {c})")
                if pc not in remaining:
                    raise NotTable(f"${pc:04X}: a timed write with no count after it")
                out.append(Write(w.latch, w.const, w.src, at - remaining[pc]))
            elif i.mnem == "INC" and i.operand == counter and i.mode == "abs":
                incs += 1
            if kind == "rti":
                break
            if kind == "fallthrough":
                pc = (pc + i.size) & 0xFFFF
            elif kind == "jump" and target is not None:
                pc = target
            else:
                raise NotTable(f"${pc:04X}: {i.mnem} leaves the handler's paths ({kind})")
        else:
            raise NotTable(f"a path past {dlipath.MAX_STEPS} instructions (counter {c})")
        if not read_counter or incs != 1:
            raise NotTable(f"the counter not read, or not incremented once (counter {c})")
        rows.append(tuple(out))
    return Table(h, counter, tuple(rows))
