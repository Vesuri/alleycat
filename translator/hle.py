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
- `pace_title`, a hook at the title's pass head: the wait.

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


SERVICES = {
    "pace_alley": Service(
        code=("LDX $9800", "LDA $D40B", "CMP #$41", "BNE $560C", "TXA", "PHA", "JSR $66BA",
              "PLA", "TAX", "DEX", "BNE $55FE"),
        subst=((1, "antic_r_vcount", "rt_hle_pace_alley"),),
        turn=(1, 2, 3, 9, 10), wait="rt_hle_wait_alley"),
    "pace_room": Service(code=("TAX", "DEX", "BPL $1E41"), turn=(1, 2),
                         entry="rt_hle_pace_room", wait="rt_hle_wait_room"),
    "pace_title": Service(code=("JSR $5777",), hook=True, wait="rt_hle_wait_title"),
    "pace_fishbowl": Service(code=("DEX", "BNE $868D"), turn=(0, 1),
                             entry="rt_hle_pace_fishbowl", wait="rt_hle_wait_fishbowl"),
}
# a wait's row in src/runtime/clock.cpp (rt_clock_wait): its K and its counts
WAIT_ROW = {"rt_hle_wait_alley": 0, "rt_hle_wait_room": 1, "rt_hle_wait_title": 2,
            "rt_hle_wait_fishbowl": 3}
ENTRIES = tuple(sorted({e for s in SERVICES.values()
                        for e in (s.entry, s.wait, *(x[2] for x in s.subst)) if e}))


@dataclass
class Plan:
    """What emit.Program does with the rows of one image."""
    subst: dict[int, tuple[str, str, int]] = field(default_factory=dict)  # addr -> old, new, d7
    replace: dict[int, tuple[str, int, int, int]] = field(default_factory=dict)
    # first -> (entry, d6, d7, exit); the other addresses of a replaced range -> skipped
    skipped: set[int] = field(default_factory=set)
    hooks: dict[int, str] = field(default_factory=dict)                   # addr -> wait entry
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
