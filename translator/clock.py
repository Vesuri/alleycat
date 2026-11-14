"""The guest clock (docs/translator-design.md T16): where translated main code counts its 6502
cycles in `a5`, and how many.

- **The count** is the NMOS 6502's base timing of each instruction: no page crossing, a branch
  not taken (`base`). MEASURED by `make feasibility`: it runs 2.4-3.3% under the busy cycles
  atari800 charges, mostly the taken branches; the per-screen factor K of T16 absorbs it.
- **Where:** a `lea n(a5),a5` at every leader of main code and of the DLIs' handler code
  (translator/emit.py's leaders, which end a block at every branch, so a block runs whole once
  entered or leaves through a runtime stop), for the 6502 cycles of its block. The VBI's handler
  code (T13) does not count. A DLI's count is the presenter's: its timed writes give the
  handler's cycles at each write, a5 against a5 at its start (chips.DLI_TIMED).
- **The fold:** a leader whose every predecessor is the JSR just before it (a JSR's return
  point) has no lea; the JSR's block counts it, since the callee returns there or stops (T10).
  Chains fold: the return point's own block may end in such a JSR.
- **The offset of a read:** a runtime entry that reads the clock (TIMED) takes in d6.w the
  cycles its block, folded chain included, still counts after the instruction, so that the
  entry's guest time is `a5 - d6`, the end of the instruction's own cycles.
- **A DLI's writes:** in DLI handler code, a store to a register the presenter reads goes to its
  timed entry (`<entry>_t`, translator/chips.py DLI_TIMED), with d6.w the cycles after the
  instruction as above; an indexed store to the chips goes to rt_chip_wx_t with them in d6's
  upper word (its lower word is the address). A store to a register outside DLI_TIMED and
  DLI_UNTIMED, or a pointer store that may reach the chips, fails generation
  (translator/emit.py, dli_writes).
"""

from __future__ import annotations

from .decode import BRANCHES

RMW = {"ASL", "LSR", "ROL", "ROR", "INC", "DEC"}
IMPLIED = {"PHA": 3, "PHP": 3, "PLA": 4, "PLP": 4, "RTS": 6, "RTI": 6, "BRK": 7}
ENDS = ("JMP", "RTS", "RTI", "BRK")
# the runtime entries that read the guest clock (T16): the time of the access matters; the
# alley's pacing row reads VCOUNT as the access it replaces (translator/hle.py); the collision
# reads and HITCLR place the access among the scanlines ANTIC draws (collide.cpp)
TIMED = ("antic_r_vcount", "antic_w_wsync", "pokey_r_random", "rt_hle_pace_alley",
         "gtia_r_m0pl", "gtia_r_m1pl", "gtia_r_m2pl", "gtia_r_m3pl", "gtia_r_p0pl",
         "gtia_r_p1pl", "gtia_r_p2pl", "gtia_r_p3pl", "gtia_w_hitclr")
LEA_CYCLES = 8              # lea d16(a5),a5: 2 program reads (DERIVED, as translator/cycles.py)
MAX_CHARGE = 0x7FFF         # the lea's d16


class ClockError(Exception):
    pass


def base(mnem: str, mode: str) -> int:
    """The NMOS 6502's cycles without a page crossing or a taken branch."""
    if mode in ("imp", "acc"):
        return IMPLIED.get(mnem, 2)
    if mode == "abs":
        return {"JMP": 3, "JSR": 6}.get(mnem, 6 if mnem in RMW else 4)
    if mode in ("abx", "aby"):
        return 7 if mnem in RMW else 5 if mnem in ("STA", "STX", "STY") else 4
    if mode == "izy":
        return 6 if mnem == "STA" else 5
    return {"imm": 2, "zp": 5 if mnem in RMW else 3, "zpx": 6 if mnem in RMW else 4,
            "zpy": 4, "izx": 6, "rel": 2, "ind": 5}[mode]


class Clock:
    """The clock's plan for one image of an emit.Program."""

    def __init__(self, prog, n: str):
        g, fl = prog.cfgs[n], prog.fl[n]
        ins = g.insns
        self.lead = prog.leaders(n)
        hc = prog.handler_code[n] - prog.dli_code[n]
        preds: dict[int, list[int]] = {}
        for a, i in ins.items():
            if i.mnem not in ENDS and a + i.size in ins:
                preds.setdefault(a + i.size, []).append(a)
            for t in fl.succ[a]:
                if t in ins:
                    preds.setdefault(t, []).append(a)
        self.preds = preds
        main = self.lead - hc
        self.folded = {x for x in main if Clock.folds(x, preds, ins)}
        # each main leader's block: its instructions in order
        self.block: dict[int, list[int]] = {}
        for x in main:
            body, a = [], x
            while True:
                body.append(a)
                i = ins[a]
                nxt = a + i.size
                if i.mnem in ENDS or i.mnem in BRANCHES or i.mnem == "JSR" \
                        or nxt in self.lead or nxt not in ins:
                    break
                a = nxt
            self.block[x] = body
        self.own = {x: sum(base(ins[a].mnem, ins[a].mode) for a in b)
                    for x, b in self.block.items()}
        self.charge: dict[int, int] = {}       # leader -> its lea's count
        self.remaining: dict[int, int] = {}    # main instruction -> cycles counted after it
        for x in main:
            if x in self.folded:
                continue
            chain = self.chain(x, ins)
            total = sum(self.own[y] for y in chain)
            if total > MAX_CHARGE:
                raise ClockError(f"{n} ${x:04X}: a block of {total} cycles")
            self.charge[x] = total
            left = total
            for y in chain:
                for a in self.block[y]:
                    left -= base(ins[a].mnem, ins[a].mode)
                    self.remaining[a] = left

    @staticmethod
    def folds(x: int, preds: dict[int, list[int]], ins) -> bool:
        """A return point every predecessor of which is the JSR just before it."""
        return bool(preds.get(x)) and all(ins[p].mnem == "JSR" and p + 3 == x for p in preds[x])

    def chain(self, x: int, ins) -> list[int]:
        """The leader's block and the folded return points that follow it."""
        out, seen = [x], {x}
        while True:
            last = self.block[out[-1]][-1]
            r = last + 3
            if ins[last].mnem != "JSR" or r not in self.folded or r in seen:
                return out
            out.append(r)
            seen.add(r)
