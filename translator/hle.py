"""The HLE rows (docs/translator-design.md T15, G3): `annotations/hle.csv`, one row per owner
authorization, and the lowering each row's service takes.

A row is `image,first,last,service,reason,oracle`. A **range** row (`first`-`last`) is guest code
the service models; a **hook** row (`last` empty) runs the service before the instruction at
`first`, which stays translated. The services are a fixed table (SERVICES): each names the
guest code it models, by its instructions' text, and generation fails unless the image holds
exactly that code there, nothing enters the range other than at `first`, and the range's exit
(the instruction after `last`) is reached only from inside the range.

The pacing rows of T16 (O10):
- `pace_alley`, the alley's delay loop `LDX $9800 / LDA VCOUNT / CMP #$41 / BNE / TXA / PHA /
  JSR $66BA / PLA / TAX / DEX / BNE`: its LDA VCOUNT lowers to `rt_hle_pace_alley`, which reads
  VCOUNT as the clock read it replaces and runs the turns after it natively until one would read
  `$41` or the last: it takes the turn's cycles in d7, adds them to a5 for each turn it runs, and
  leaves X as those turns leave it. The rest stays translated, so a turn at `$41` calls `$66BA`
  as the loop does. The wait runs at the exit.
- `pace_room`, the rooms' `TAX / DEX / BPL`: the range lowers to `rt_hle_pace_room`, which takes
  TAX's cycles in d6 and a turn's in d7, and leaves X, N and Z, and a5 as the loop does. The
  wait runs at the exit.
- `pace_fishbowl`, the fishbowl's `DEX / BNE` (room 5, its own main loop at `$8687`, after
  `LDX $8674,Y` from the game speed): the range lowers to `rt_hle_pace_fishbowl`, which takes a
  turn's cycles in d7 and runs X turns (256 for 0), and leaves X 0, Z set and N clear, and a5 as
  the loop does. The wait runs at the exit.
- `pace_title`, a hook at the title's pass head: the skip of its idle passes, then the wait.
  The title's loop polls (STRIG0, STICK0, the console keys) and takes an attract step every 81
  passes, when `DEC $9913` goes negative. Before the hook's wait check, `rt_hle_skip_title`
  (a0 the row's parameters, `{lab}_skip`) runs k idle passes at once when the coming pass is
  idle (the counter 1-$7F, no trigger edge, the stick centred, no console key): the counter
  less k, the stores a pass makes (the last trigger, the stick's value into `$4D`, CONSOL's
  latch, the second JSR's return address on the stack), A and X as the last pass leaves them,
  and a5 k passes' counted cycles. k is at most the counter, and at most the passes whose guest
  time real time has already reached: a3 less a5 (the limit the last wait left), so a skip
  never runs ahead of real time and the next pass reads the inputs as they are. The two idle
  paths (the trigger up, or held since the last pass) are verified instruction by instruction
  (TITLE_IDLE) and their counted cycles summed by the clock's rule; no 6502 flag may be live at
  the hook, since the next pass sets them.

The wait (`rt_hle_wait_<screen>`, T16 point 3) is called only when the clock reaches the limit
the last wait left in a3: `cmpa.l a3,a5` / `bcc.w` to a cold call. At a leader the flags are in
their canonical homes, none in the CCR (T6), and cmpa leaves X alone.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import image
from .clock import ENDS, base

HEADER = "image,first,last,service,reason,oracle"


class HleError(Exception):
    pass


@dataclass(frozen=True)
class Service:
    code: tuple[str, ...]           # the guest instructions it models, in order
    hook: bool = False              # a hook row: the wait before `first`
    subst: tuple = ()               # (offset in `code`, entry it replaces, the service's entry)
    turn: tuple[int, ...] = ()      # offsets of the instructions of one turn (their cycles)
    entry: str = ""                 # a whole range replaced by this entry
    wait: str = ""                  # the wait at the exit (or before `first` for a hook)
    skip: str = ""                  # a hook's skip of idle passes (TITLE_IDLE), before the wait


SERVICES = {
    "pace_alley": Service(
        code=("LDX $9800", "LDA $D40B", "CMP #$41", "BNE $560C", "TXA", "PHA", "JSR $66BA",
              "PLA", "TAX", "DEX", "BNE $55FE"),
        subst=((1, "antic_r_vcount", "rt_hle_pace_alley"),),
        turn=(1, 2, 3, 9, 10), wait="rt_hle_wait_alley"),
    "pace_room": Service(code=("TAX", "DEX", "BPL $1E41"), turn=(1, 2),
                         entry="rt_hle_pace_room", wait="rt_hle_wait_room"),
    "pace_title": Service(code=("JSR $5777",), hook=True, wait="rt_hle_wait_title",
                          skip="rt_hle_skip_title"),
    "pace_fishbowl": Service(code=("DEX", "BNE $868D"), turn=(0, 1),
                             entry="rt_hle_pace_fishbowl", wait="rt_hle_wait_fishbowl"),
}
# a wait's row in src/runtime/clock.cpp (rt_clock_wait): its K and its counts
WAIT_ROW = {"rt_hle_wait_alley": 0, "rt_hle_wait_room": 1, "rt_hle_wait_title": 2,
            "rt_hle_wait_fishbowl": 3}
ENTRIES = tuple(sorted({e for s in SERVICES.values()
                        for e in (s.entry, s.wait, s.skip, *(x[2] for x in s.subst)) if e}))

# pace_title's idle passes, in the order they run from the hook: (text, branch taken). The
# trigger up (STRIG0 not 0) branches over the edge test; held, TXA finds the last trigger held
# too (else it is an edge, a start).
_HEAD = (("JSR $5777", None), ("DEC $9913", None), ("BMI $577D", False), ("RTS", None),
         ("LDX $9917", None), ("LDA $0284", None), ("STA $9917", None))
_TAIL = (("LDA $0278", None), ("CMP #$0F", None), ("BNE $5767", False), ("STA $4D", None),
         ("JSR $7486", None), ("LDA #$08", None), ("STA $D01F", None), ("LDA $D01F", None),
         ("AND #$07", None), ("RTS", None), ("CMP #$07", None), ("BEQ $5726", True))
TITLE_IDLE = {"up": _HEAD + (("BNE $5737", True),) + _TAIL,
              "held": _HEAD + (("BNE $5737", False), ("TXA", None), ("BNE $574E", False)) + _TAIL}


@dataclass
class Plan:
    """What emit.Program does with the rows of one image."""
    subst: dict[int, tuple[str, str, int]] = field(default_factory=dict)  # addr -> old, new, d7
    replace: dict[int, tuple[str, int, int, int]] = field(default_factory=dict)
    # first -> (entry, d6, d7, exit); the other addresses of a replaced range -> skipped
    skipped: set[int] = field(default_factory=set)
    hooks: dict[int, str] = field(default_factory=dict)                   # addr -> wait entry
    skips: dict[int, tuple[str, list[str]]] = field(default_factory=dict)  # addr -> entry, params
    ranges: list[tuple[int, int, str]] = field(default_factory=list)      # first, last, service


def load(root=image.ANNOTATIONS) -> list[dict]:
    p = root / "hle.csv"
    if not p.exists():
        raise HleError("annotations/hle.csv is missing (G3: it exists, empty by default)")
    first = next(ln for ln in p.read_text().splitlines() if not ln.startswith("#"))
    if first != HEADER:
        raise HleError(f"annotations/hle.csv: header {first!r}, expected {HEADER!r}")
    return image.rows("hle.csv", root)


def plan(prog, n: str, rows: list[dict]) -> Plan:
    g = prog.cfgs[n]
    ins, fl = g.insns, prog.fl[n]
    preds: dict[int, set[int]] = {}
    for a, i in ins.items():
        if i.mnem not in ENDS and a + i.size in ins:
            preds.setdefault(a + i.size, set()).add(a)
        for t in fl.succ[a]:
            preds.setdefault(t, set()).add(a)
    out = Plan()
    for r in rows:
        if r["image"] != n:
            continue
        where = f"hle.csv {r['service']} {r['first']}"
        s = SERVICES.get(r["service"])
        if s is None:
            raise HleError(f"{where}: no such service ({', '.join(sorted(SERVICES))})")
        first = image.addr(r["first"])
        if s.hook != (not r["last"].strip()):
            raise HleError(f"{where}: a {'hook' if s.hook else 'range'} service needs "
                           f"{'no last' if s.hook else 'a last'} address")
        addrs, a = [], first
        for want in s.code:
            i = ins.get(a)
            if i is None or i.text() != want:
                raise HleError(f"{where}: ${a:04X} is {i.text() if i else 'not code'}, the "
                               f"service models {want}")
            addrs.append(a)
            a += i.size
        if any(x in prog.handler_code[n] for x in addrs):
            raise HleError(f"{where}: the range is handler code")
        if s.hook:
            if first not in prog.leaders(n):
                raise HleError(f"{where}: a hook needs a leader (the flags canonical)")
            out.hooks[first] = s.wait
            if s.skip:
                live = prog.tracked(n, first)
                if live:
                    raise HleError(f"{where}: flags {sorted(live)} are live at the hook, which "
                                   f"the skip does not leave")
                out.skips[first] = (s.skip, title_params(ins, first, where))
            continue
        last = image.addr(r["last"])
        if a - 1 != last:
            raise HleError(f"{where}: the modelled code ends at ${a - 1:04X}, the row at "
                           f"${last:04X}")
        inside = set(range(first, last + 1))
        for x in addrs[1:]:
            if not preds.get(x, set()) <= inside:
                raise HleError(f"{where}: ${x:04X} is entered from outside the range")
        ex = last + 1
        if ex not in ins or not preds.get(ex) or not preds[ex] <= inside:
            raise HleError(f"{where}: the exit ${ex:04X} is reached from outside the range")
        if ex not in prog.leaders(n):
            raise HleError(f"{where}: the exit ${ex:04X} is no leader")
        turn = sum(base(ins[addrs[k]].mnem, ins[addrs[k]].mode) for k in s.turn)
        for k, old, new in s.subst:
            out.subst[addrs[k]] = (old, new, turn)
        if s.entry:
            if prog.tracked(n, ex):
                raise HleError(f"{where}: flags {sorted(prog.tracked(n, ex))} are live at the "
                               f"exit, which the service does not leave")
            head = base(ins[first].mnem, ins[first].mode)
            out.replace[first] = (s.entry, head, turn, ex)
            out.skipped |= set(addrs[1:])
        out.hooks[ex] = s.wait
        out.ranges.append((first, last, r["service"]))
    return out


def walk(ins, first: int, path, where: str) -> list:
    """The instructions of one idle pass from `first`, checked against `path`: each its text,
    a branch taken or not as the path says, JSR and RTS followed; the pass must end back at
    `first`."""
    pc, stack, out = first, [], []
    for want, taken in path:
        i = ins.get(pc)
        if i is None or i.text() != want:
            raise HleError(f"{where}: ${pc:04X} is {i.text() if i else 'not code'}, the idle "
                           f"pass runs {want}")
        out.append(i)
        if i.mnem == "JSR":
            stack.append(pc + 2)
            pc = i.target
        elif i.mnem == "RTS":
            pc = stack.pop() + 1
        elif taken is not None:
            pc = i.target if taken else pc + i.size
        else:
            pc += i.size
    if pc != first or stack:
        raise HleError(f"{where}: the idle pass ends at ${pc:04X}, not back at ${first:04X}")
    return out


def title_params(ins, first: int, where: str) -> list[str]:
    """rt_hle_skip_title's parameters (entries.s), from the verified idle passes: the guest
    operands as d16(a6) offsets (a6 = guest + $8000), the stick's idle value (CMP), the console
    keys' mask (AND, which CMP must equal: no key), both paths' counted cycles, CONSOL's latch
    value, the second JSR's return address as it pushes it, and A as the pass leaves it."""
    up = walk(ins, first, TITLE_IDLE["up"], where)
    held = walk(ins, first, TITLE_IDLE["held"], where)
    by = {i.text(): i for i in up}
    if by["AND #$07"].operand != by["CMP #$07"].operand:
        raise HleError(f"{where}: the console poll's mask and idle value differ")
    off = [by[k].operand - 0x8000 for k in ("DEC $9913", "LDA $0284", "LDX $9917",
                                            "LDA $0278", "STA $4D")]
    cyc = [sum(base(i.mnem, i.mode) for i in p) for p in (up, held)]
    ret = by["JSR $7486"].addr + 2
    return [f"\tdc.w\t{', '.join(str(v) for v in off)}\t; counter, trigger, last, stick, $4D",
            f"\tdc.w\t${by['CMP #$0F'].operand:02x}, ${by['AND #$07'].operand:02x}"
            f"\t\t; the stick's idle value, the console keys' mask",
            f"\tdc.w\t{cyc[0]}, {cyc[1]}\t\t; a pass's counted cycles: the trigger up, held",
            f"\tdc.w\t${by['LDA #$08'].operand:02x}\t\t; CONSOL's latch",
            f"\tdc.b\t${ret >> 8:02x}, ${ret & 0xFF:02x}\t\t; the return address pushed",
            f"\tdc.w\t${by['CMP #$07'].operand:02x}\t\t; A after the pass"]
