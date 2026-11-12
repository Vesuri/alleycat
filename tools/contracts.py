#!/usr/bin/env python3
"""The measurements behind the contracts of docs/translator-design.md (`make contracts`).

Over the two resident images and their CFGs (translator/cfg.py), and the state dumps of the map's
survey runs (tools/map.sh):

- stack: the guest stack depth at every instruction, relative to the innermost pending return
  address or interrupt frame (T10, T13); the RTS, PLA PLA, TSX and TXS sites; each routine's
  static stack use; the lowest stack byte any run wrote (T4).
- flags: flag liveness over the CFG, with routine returns resolved per routine (T6); the carry's
  reaching setters; the V readers; live flags at leaders, calls and handler entries.
- decimal: D along the CFG from the game's entry (D clear) and the handlers (D unknown) (T7).
- temporaries: the most IR temporaries live at once in any instruction (T4).
- addressing: the indexed and indirect forms, their pointers and the ranges they may reach (T5,
  T8, T9).
- interrupts: the handlers' code, what they write, and the main code that touches it (T13).

Conflicts, call cycles and page-one accesses are checked against lists of expected ones, each
with its reason; any other fails, and so does an expected one that is gone. --sabotage clears
one list, as a control that the check fails.

usage: contracts.py CAPDIR SURVEYDIR [--sabotage conflicts|cycles|page1]
"""

from __future__ import annotations

import argparse
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from translator import cfg as C, image  # noqa: E402
from translator.decode import BRANCHES  # noqa: E402
from translator.ir import FLAG_KINDS, FLAGS, T  # noqa: E402
from translator.sem import lift  # noqa: E402

VBI_SITE, DLI_SITE = 0xE829, 0xE896          # the OS's JMP (VVBLKD) and JMP (VDSLST)
XITVBV = 0xE462
CHIPS = (0xD000, 0xD7FF)
ROM = ((0xC000, 0xCFFF), (0xD800, 0xFFFF))
DISPLAY = {   # docs/external-surface.md, "Display"; display lists are re-walked, not marked (T9)
    "screen": ((0xB800, 0xBBEF), (0xA600, 0xA6C7), (0x5C30, 0x5C57), (0x7304, 0x732B)),
    "charset": ((0x5000, 0x53FF), (0x8000, 0x83FF), (0xB800, 0xBBFF)),
    "pm": ((0xA300, 0xA7FF),),
}
ALL = frozenset(FLAGS)
# Depth conflicts the contract accepts (DERIVED from the code, docs/translator-design.md T10):
# any other conflict fails.
EXPECTED_CONFLICTS = {
    ("game", 0x7273): "the pause's push loop, three turns (X = 0..2)",
    ("game", 0x72DF): "its pull loop, three turns (X = 2..0)",
    ("game", 0x308C): "an RTS that returns at depth 0 and dispatches at depth 2 ($2E18 JMP)",
}
# Absolute or indexed reads whose range reaches page one, other than pulls (DERIVED or MEASURED,
# as each says): any other one fails, since the T13 frame contract needs page one below S dead.
EXPECTED_PAGE1 = {
    ("game", 0x4536): "LDA $01D3,Y reads BOOTAD ($0242-$0243, Y = $6F-$70; MEASURED, "
                      "docs/external-surface.md)",
}
# Call-graph cycles the static stack use cuts (DERIVED from the code): any other one fails.
EXPECTED_CYCLES = {
    ("game", 0x3A6D): "not a recursion: $3A80 BNE $3A71 is always taken (Y = 2), and its static "
                      "fall-through $3A82 is another routine, which jumps to $3A06 and calls $3A6D",
}
NEVER, OS_CLEAR = 0xFFFFFFFF, 0xF032          # writer.bin: never written; the OS's RAM clear


def h(v: int) -> str:
    return f"${v:04X}"


def hits(lo: int, hi: int, ranges) -> bool:
    return any(lo <= b and a <= hi for a, b in ranges)


class Program:
    """One image's CFG with the roots, routines and per-instruction successors."""

    def __init__(self, g: C.Cfg, ann: C.Annotations):
        self.g, self.ann, self.name = g, ann, g.image.name
        ins = g.insns
        self.handlers: dict[int, str] = {}
        for (img, site), (kind, targets) in ann.indirect.items():
            if img == self.name and site in (VBI_SITE, DLI_SITE):
                for t in targets:
                    self.handlers[t] = "vbi" if site == VBI_SITE else "dli"
        for a, why in ann.entries[self.name].items():
            if why.startswith("a deferred VBI"):
                self.handlers[a] = "vbi"
            elif why.startswith("a DLI handler"):
                self.handlers[a] = "dli"
        self.dispatch = {s: ts for (img, s), (k, ts) in ann.indirect.items()
                         if img == self.name and k == "rts-dispatch"}
        self.callees = sorted(set(g.calls.values()))
        # main-code roots at depth 0: the entries, handoff targets and RTS-dispatch targets
        self.mains = sorted(a for a in g.seeds if a in ins and a not in self.handlers)
        self.roots = self.mains + sorted(self.handlers) + self.callees
        self.ops = {a: lift(i) for a, i in ins.items()}

    def flow_succ(self, a: int) -> list[int]:
        """Successors within a routine: a JSR steps to its return site."""
        i, ins = self.g.insns[a], self.g.insns
        nxt = a + i.size
        m = i.mnem
        if m in BRANCHES:
            out = [nxt, i.target]
        elif m == "JSR":
            out = [] if a in self.g.handoffs else [nxt]
        elif m == "JMP" and i.mode == "abs":
            out = [] if a in self.g.handoffs or a in self.g.os_calls else [i.target]
        elif m == "JMP":
            out = list(self.g.succ.get(a, []))
        elif m in ("RTS", "RTI"):
            out = []
        else:
            out = [nxt]
        return [s for s in out if s in ins]


# ---- stack ---------------------------------------------------------------------------------

class Stack:
    """Depth after the innermost pending return address (or interrupt frame), per instruction."""

    def __init__(self, p: Program):
        self.p = p
        ins = p.g.insns
        self.depth: dict[int, int] = {}
        self.conflicts: list[int] = []
        self.seen_at: dict[int, set[int]] = {}
        self.cycles: set[int] = set()
        self.bad: list[str] = []
        self.returns, self.dispatches, self.drops = [], [], []
        self.tsx = [a for a, i in ins.items() if i.mnem == "TSX"]
        self.txs = [a for a, i in ins.items() if i.mnem == "TXS"]
        work = [(r, 0) for r in p.roots]
        while work:
            a, d = work.pop()
            if a in self.depth:
                if self.depth[a] != d:
                    self.conflicts.append(a)
                    self.seen_at.setdefault(a, {self.depth[a]}).add(d)
                    if a in p.dispatch and d == 2:      # the dispatching path of a shared RTS
                        self.step(a, d)
                continue
            self.depth[a] = d
            for s, ds in self.step(a, d):
                work.append((s, ds))
        self.drops = sorted(set(self.drops))

    def step(self, a: int, d: int):
        i = self.p.g.insns[a]
        m = i.mnem
        if m in ("PHA", "PHP"):
            d += 1
        elif m in ("PLA", "PLP"):
            d -= 1
        if m == "RTS":
            if d == 0:
                self.returns.append(a)
            elif d == 2 and a in self.p.dispatch:
                self.dispatches.append(a)
                return [(t, 0) for t in self.p.dispatch[a] if t in self.p.g.insns]
            else:
                self.bad.append(f"RTS {h(a)} at depth {d}")
            return []
        if m == "RTI" and d != 0:
            self.bad.append(f"RTI {h(a)} at depth {d}")
        if m == "JMP" and i.mode == "abs" and self.p.g.os_calls.get(a) == XITVBV and d != 0:
            self.bad.append(f"JMP XITVBV {h(a)} at depth {d}")
        if d == -2:                     # a PLA PLA has dropped the pending return address
            self.drops.append(a)
            d = 0
        elif d < -2:
            self.bad.append(f"{h(a)} pulls past the frame (depth {d})")
            return []
        if d == -1 and m != "PLA" and not (self.p.g.insns.get(a + 1) and
                                           self.p.g.insns[a + 1].mnem == "PLA"):
            self.bad.append(f"{h(a)}: one byte of the return address pulled (depth -1)")
        return [(s, d) for s in self.p.flow_succ(a)]

    def use(self) -> dict[int, int]:
        """Each root's static stack use in bytes: its own depth plus its calls' (a call
        adds its 2-byte return address)."""
        memo: dict[int, int] = {}
        active: set[int] = set()

        def walk(r: int) -> int:
            if r in memo:
                return memo[r]
            if r in active:
                self.cycles.add(r)
                return 0
            active.add(r)
            best, seen, work = 0, set(), [r]
            while work:
                a = work.pop()
                if a in seen or a not in self.depth:
                    continue
                seen.add(a)
                d = max(self.depth[a], 0)
                i = self.p.g.insns[a]
                if a in self.drops:             # the code after it runs in the outer frame
                    continue
                if i.mnem in ("PHA", "PHP"):
                    d += 1
                best = max(best, d)
                if i.mnem == "JSR" and a in self.p.g.calls:
                    best = max(best, d + 2 + walk(self.p.g.calls[a]))
                work += self.p.flow_succ(a)
            active.discard(r)
            memo[r] = best
            return best

        return {r: walk(r) for r in self.p.roots}


def lowest_stack_write(survey: Path) -> tuple[int, str] | None:
    """The lowest page-one byte any dump's writer map holds a writer for, other than the OS's
    RAM clear: the lowest S + 1 any run reached."""
    best = None
    for f in sorted(survey.glob("*/*/*/writer.bin")):
        w = struct.unpack("<65536I", f.read_bytes())
        for a in range(0x100, 0x200):
            if w[a] not in (NEVER, OS_CLEAR):
                if best is None or a < best[0]:
                    best = (a, f"{f.parent.parent.parent.name}/{f.parent.parent.name}/"
                               f"{f.parent.name}, writer ${w[a]:X}")
                break
    return best


# ---- routines and returns -------------------------------------------------------------------

class Routines:
    """Each root's instructions (a JSR steps over its callee), its RTS sites, and whether an RTS
    is reached after a dropped frame (it then returns to a caller's caller)."""

    def __init__(self, p: Program, st: Stack):
        self.members: dict[int, set[int]] = {}
        self.rts: dict[int, set[int]] = defaultdict(set)        # RTS -> roots that reach it
        self.after_drop: set[int] = set()
        drops = set(st.drops)
        for r in p.roots:
            seen, work = set(), [(r, False)]
            mem = set()
            while work:
                a, dropped = work.pop()
                if (a, dropped) in seen:
                    continue
                seen.add((a, dropped))
                mem.add(a)
                i = p.g.insns[a]
                if i.mnem == "RTS" and a not in p.dispatch:
                    if dropped:
                        self.after_drop.add(a)
                    else:
                        self.rts[a].add(r)
                nd = dropped or a in drops
                work += [(s, nd) for s in p.flow_succ(a)]
            self.members[r] = mem
        self.callers: dict[int, list[int]] = defaultdict(list)  # root -> JSR sites
        for site, t in p.g.calls.items():
            self.callers[t].append(site)


# ---- flags ----------------------------------------------------------------------------------

def rw(ops) -> tuple[frozenset, frozenset]:
    r, w = set(), set()
    for o in ops:
        if o.op == "flag":
            r.add(o.args[0])
        elif o.op == "setflag":
            w.add(o.args[0])
        elif o.op == "flags":
            w |= FLAG_KINDS[o.args[0]]
    return frozenset(r), frozenset(w)


class Flags:
    """Flag liveness with routine summaries: a JSR's live-in is what its callee reads first plus
    what is live at its return site and not written on every path through the callee. Inside a
    routine an RTS has nothing live after it; that is what makes the callee's live-in its first
    reads."""

    def __init__(self, p: Program, rt: Routines):
        self.p, self.rt = p, rt
        ins = p.g.insns
        self.r, self.w = {}, {}
        for a in ins:
            self.r[a], self.w[a] = rw(p.ops[a])
        self.succ: dict[int, list[int]] = {}
        self.exit_all: set[int] = set()         # live-out is every flag (unknown continuation)
        self.call: dict[int, int] = {}          # JSR site -> callee
        for a, i in ins.items():
            m = i.mnem
            if m == "JSR" and a in p.g.calls and p.g.calls[a] in ins:
                self.call[a] = p.g.calls[a]
                s = [a + 3] if a + 3 in ins else []
            elif m == "RTS" and a in p.dispatch:
                s = [t for t in p.dispatch[a] if t in ins]
            elif m == "RTS":
                s = []
                if a in rt.after_drop:
                    self.exit_all.add(a)
            elif m == "RTI" or (m == "JMP" and p.g.os_calls.get(a) == XITVBV):
                s = []                          # P comes back from the stack: nothing live
            elif a in p.g.handoffs:
                s = []
                self.exit_all.add(a)
            else:
                s = p.flow_succ(a)
            self.succ[a] = s
        self.kill = self.must_write()
        self.live_in: dict[int, frozenset] = {a: frozenset() for a in ins}
        changed = True
        while changed:
            changed = False
            for a in sorted(ins, reverse=True):
                out = self.live_out(a)
                if a in self.call:
                    c = self.call[a]
                    new = self.live_in[c] | (out - self.kill[c])
                else:
                    new = self.r[a] | (out - self.w[a])
                if new != self.live_in[a]:
                    self.live_in[a] = new
                    changed = True
        self.preds: dict[int, list[int]] = defaultdict(list)
        for a, ss in self.succ.items():
            for s in ss:
                self.preds[s].append(a)
        for a, c in self.call.items():
            self.preds[c].append(a)

    def must_write(self) -> dict[int, frozenset]:
        """Per callee: the flags written on every path from its entry to each of its RTS
        (greatest fixpoint, nested calls by their own summaries)."""
        ins = self.p.g.insns
        kill = {c: ALL for c in self.p.callees if c in ins}
        changed = True
        while changed:
            changed = False
            for c in kill:
                w_in: dict[int, frozenset] = {c: frozenset()}
                order = [c]
                k = 0
                ends = []
                while k < len(order):
                    a = order[k]
                    k += 1
                    cur = w_in[a]
                    out = cur | (kill.get(self.call[a], ALL) if a in self.call else self.w[a])
                    if ins[a].mnem == "RTS" and a not in self.p.dispatch:
                        ends.append(out)
                    for s in self.succ[a]:
                        if s not in w_in:
                            w_in[s] = out
                            order.append(s)
                        elif not w_in[s] <= out:
                            w_in[s] = w_in[s] & out
                            order.append(s)
                new = frozenset.intersection(*ends) if ends else ALL
                if new != kill[c]:
                    kill[c] = new
                    changed = True
        return kill

    def live_out(self, a: int) -> frozenset:
        if a in self.exit_all:
            return ALL
        return frozenset().union(*(self.live_in[s] for s in self.succ[a]))

    def leaders(self) -> set[int]:
        g, ins = self.p.g, self.p.g.insns
        out = set(self.p.roots) | {i.target for i in ins.values() if i.mnem in BRANCHES}
        out |= g.return_sites() & set(ins)
        out |= {t for ts in self.p.dispatch.values() for t in ts}
        out |= {a for a in ins if len(self.preds[a]) > 1}
        return out & set(ins)

    def carry_setters(self) -> dict[int, set[int | str]]:
        """For each C reader, the instructions whose C reaches it ('entry' for a root, 'call'
        for a callee that may leave C as it found it is not distinguished: a callee that
        writes C on every path counts as the setter)."""
        ins = self.p.g.insns
        reach: dict[int, frozenset] = {a: frozenset() for a in ins}
        for r in self.p.roots:
            reach[r] = reach[r] | {"entry"}
        changed = True
        while changed:
            changed = False
            for a in sorted(ins):
                cur = reach[a]
                if a in self.call:
                    c = self.call[a]
                    out = frozenset({a}) if "C" in self.kill[c] else cur | {a}
                    targets = self.succ[a]
                else:
                    out = frozenset({a}) if "C" in self.w[a] else cur
                    targets = self.succ[a]
                for s in targets:
                    if not out <= reach[s]:
                        reach[s] = reach[s] | out
                        changed = True
        return {a: set(reach[a]) for a in ins if "C" in self.r[a]}


# ---- decimal mode ---------------------------------------------------------------------------

def decimal(p: Program, fl: Flags, entry_d: int | None) -> dict[int, set]:
    """D before each instruction: a set of 0, 1 and None (unknown). A call passes D into its
    callee; its return site gets D from the callee's RTS sites."""
    ins = p.g.insns
    d: dict[int, set] = {a: set() for a in ins}
    for r in p.mains:
        d[r].add(entry_d)
    for r in p.handlers:
        d[r].add(None)
    rts_of: dict[int, list[int]] = defaultdict(list)
    for a, roots in fl.rt.rts.items():
        for r in roots:
            rts_of[r].append(a)
    changed = True
    while changed:
        changed = False
        for a in sorted(ins):
            m = ins[a].mnem
            cur = d[a]
            if m == "PLP":
                php = matching_php(p, fl, a)
                out = set(d[php]) if php is not None else {None}
            else:
                out = {0} if m == "CLD" else {1} if m == "SED" else {None} if m == "RTI" \
                    else set(cur)
            pushes = [(s, out) for s in fl.succ[a]]
            if a in fl.call:
                c = fl.call[a]
                back = set().union(*(d[x] for x in rts_of[c])) if rts_of[c] else set()
                pushes = [(c, out)] + [(s, back) for s in fl.succ[a]]
            for s, v in pushes:
                if not v <= d[s]:
                    d[s] |= v
                    changed = True
    return d


def matching_php(p: Program, fl: Flags, a: int) -> int | None:
    """The PHP whose byte the PLP at `a` pulls: in straight-line code before it, with as many
    pushes as pulls between (no leader between)."""
    ins = p.g.insns
    by_end = {b + i.size: b for b, i in ins.items()}
    lead = fl.leaders()
    k, bal = a, 0
    for _ in range(16):
        if k in lead:
            return None
        b = by_end.get(k)
        if b is None:
            return None
        m = ins[b].mnem
        if m in ("PHA", "PHP"):
            if bal == 0:
                return b if m == "PHP" else None
            bal -= 1
        elif m in ("PLA", "PLP"):
            bal += 1
        elif m in ("JSR", "RTS", "RTI", "JMP") or m in BRANCHES:
            return None
        k = b
    return None


def first_readers(fl: Flags, root: int, flag: str) -> list[int]:
    """Instructions that read `flag` with no write of it between `root` and them."""
    seen, work, out = set(), [root], []
    while work:
        a = work.pop()
        if a in seen:
            continue
        seen.add(a)
        if flag in fl.r[a]:
            out.append(a)
        if a in fl.call:
            work.append(fl.call[a])
            if flag in fl.kill[fl.call[a]]:
                continue
        elif flag in fl.w[a]:
            continue
        work += fl.succ[a]
    return sorted(out)


# ---- temporaries ----------------------------------------------------------------------------

def max_live_temps(ops) -> int:
    """The most temporaries live at once in one instruction's IR (definition to last use, in
    op order; local branches only skip forward or loop within the instruction)."""
    last: dict[T, int] = {}
    first: dict[T, int] = {}
    for k, o in enumerate(ops):
        if o.dst is not None:
            first.setdefault(o.dst, k)
        for x in o.args:
            if isinstance(x, T):
                last[x] = k
    best = 0
    for k in range(len(ops)):
        best = max(best, sum(1 for t, f in first.items() if f <= k < last.get(t, f)))
    return best


# ---- report ---------------------------------------------------------------------------------

def report(images, ann, survey: Path, capdir: Path) -> list[str]:
    out = []
    say = out.append
    cfgs = C.build_all(images, ann, C.load_stops())
    for name in image.IMAGES:
        g = cfgs[name]
        if g.errors:
            say(f"{name}: FAIL the CFG has errors: {g.errors[:3]}")
            return out
    p = {n: Program(cfgs[n], ann) for n in image.IMAGES}
    st = {n: Stack(p[n]) for n in image.IMAGES}
    rt = {n: Routines(p[n], st[n]) for n in image.IMAGES}
    fl = {n: Flags(p[n], rt[n]) for n in image.IMAGES}

    # stack
    for n in image.IMAGES:
        s = st[n]
        use = s.use()
        main_use = max((use[r] for r in p[n].mains), default=0)
        hv = [use[r] for r, k in p[n].handlers.items() if k == "vbi"]
        hd = [use[r] for r, k in p[n].handlers.items() if k == "dli"]
        say(f"stack {n}: {len(s.depth)} instructions with a depth, {len(set(s.conflicts))} conflicts, "
            f"{len(s.bad)} unbalanced; {len(s.returns)} RTS at depth 0, {len(s.dispatches)} "
            f"RTS dispatches, {len(s.drops)} PLA PLA drops, TSX {len(s.tsx)}, TXS {len(s.txs)}")
        say(f"stack {n}: static use in bytes: main {main_use}, deepest callee "
            f"{max((use[r] for r in p[n].callees), default=0)}, VBI handlers {max(hv, default=0)},"
            f" DLI handlers {max(hd, default=0)}")
        for a in sorted(set(s.conflicts)):
            why = EXPECTED_CONFLICTS.get((n, a))
            at = "/".join(str(x) for x in sorted(s.seen_at[a]))
            say(f"stack {n}:   depth {at} at {h(a)}: " + (why or "FAIL an unexpected conflict"))
        for (img, a), why in EXPECTED_CONFLICTS.items():
            if img == n and a not in s.conflicts:
                say(f"stack {n}:   FAIL the expected conflict at {h(a)} is gone ({why})")
        for x in s.bad[:12]:
            say(f"stack {n}:   FAIL {x}")
        for a in sorted(s.cycles):
            why = EXPECTED_CYCLES.get((n, a))
            say(f"stack {n}:   call cycle through {h(a)}: " + (why or "FAIL an unexpected cycle"))
        if s.drops:
            say(f"stack {n}: drop sites (the second PLA): {' '.join(h(a) for a in s.drops)}")
        after = sorted(rt[n].after_drop)
        say(f"stack {n}: RTS reached after a drop: {' '.join(h(a) for a in after) or 'none'}")
    low = lowest_stack_write(survey)
    if low:
        say(f"stack: MEASURED lowest page-one byte written after the OS's RAM clear: "
            f"{h(low[0])} ({low[1]}), so S never went below ${low[0] - 0x101:02X}")
    else:
        say("stack: FAIL no writer maps under the survey directory")
    say(f"stack: S at the game's entry ${cpu(capdir / 'game-entry')['S']:02X}")

    for n in image.IMAGES:
        for i in sorted(p[n].g.insns.values(), key=lambda i: i.addr):
            if i.mode in ("abs", "abx", "aby"):
                top = i.operand + (0 if i.mode == "abs" else 0xFF)
                if hits(i.operand, top, ((0x100, 0x1FF),)):
                    why = EXPECTED_PAGE1.get((n, i.addr))
                    say(f"stack {n}: page-one access {h(i.addr)} {i.text()}: "
                        + (why or "FAIL an access to the stack page outside pushes and pulls"))
        ind = [i for i in p[n].g.insns.values() if i.mode in ("izy", "izx")]
        say(f"stack {n}: indirect accesses that may reach page one: {len(ind)} (pointer values "
            "are not bounded statically; the host monitor checks them, T13)")

    # temporaries
    worst, where = 0, None
    for n in image.IMAGES:
        for a, ops in p[n].ops.items():
            k = max_live_temps(ops)
            if k > worst:
                worst, where = k, (n, a, p[n].g.insns[a].text())
    dist = Counter(max_live_temps(o) for n in image.IMAGES for o in p[n].ops.values())
    say(f"temporaries: at most {worst} live at once ({where[0]} {h(where[1])} {where[2]}); "
        f"instructions by maximum: {dict(sorted(dist.items()))}")

    # flags
    for n in image.IMAGES:
        f = fl[n]
        ins = p[n].g.insns
        lead = f.leaders()
        by_flag = {x: sum(1 for a in lead if x in f.live_in[a]) for x in FLAGS}
        say(f"flags {n}: {len(lead)} leaders; live at leaders: "
            + ", ".join(f"{x} {by_flag[x]}" for x in FLAGS))
        readers = {x: sorted(a for a in ins if x in f.r[a]) for x in FLAGS}
        say(f"flags {n}: readers: " + ", ".join(f"{x} {len(readers[x])}" for x in FLAGS))
        v = [f"{h(a)} {ins[a].mnem}" for a in readers["V"]]
        say(f"flags {n}: V readers: {' '.join(v) or 'none'}")
        produced = Counter()
        dead = Counter()
        for a in ins:
            lo = f.live_out(a)
            for x in f.w[a]:
                (produced if x in lo else dead)[x] += 1
        vlive = [f"{h(a)} {ins[a].mnem}" for a in ins if "V" in f.w[a] and "V" in f.live_out(a)]
        say(f"flags {n}: V setters with V live after them: {' '.join(vlive) or 'none'}")
        say(f"flags {n}: writes live after the setter: "
            + ", ".join(f"{x} {produced[x]} of {produced[x] + dead[x]}" for x in FLAGS))
        calls_in = Counter()
        for site, t in p[n].g.calls.items():
            if t in ins:
                for x in f.live_in[t]:
                    calls_in[x] += 1
        rets = Counter()
        for site in p[n].g.calls:
            r = site + 3
            if r in ins:
                for x in f.live_in[r]:
                    rets[x] += 1
        say(f"flags {n}: JSRs with a flag live into the callee: {dict(calls_in) or 'none'}; "
            f"return sites with a flag live: {dict(rets) or 'none'}")
        roots = {r: sorted(f.live_in[r]) for r in p[n].handlers}
        say(f"flags {n}: live at handler entries: "
            + (" ".join(f"{h(r)} {''.join(v) or '-'}" for r, v in sorted(roots.items()))
               or "no handlers"))
        for r in sorted(p[n].handlers):
            for x in sorted(f.live_in[r]):
                rd = first_readers(f, r, x)
                say(f"flags {n}:   {h(r)} reads {x} from the interrupted code at "
                    + " ".join(f"{h(a)} {ins[a].text()}" for a in rd))
        say(f"flags {n}: live at the main entries: "
            + " ".join(f"{h(r)} {''.join(sorted(f.live_in[r])) or '-'}" for r in p[n].mains))
        cs = f.carry_setters()
        pairs = Counter()
        crossing = 0
        for rd, setters in cs.items():
            for s in setters:
                sm = "entry" if s == "entry" else ins[s].mnem
                pairs[(sm, ins[rd].mnem)] += 1
                if s == "entry" or not same_run(f, s, rd):
                    crossing += 1
        top = ", ".join(f"{a}->{b} {k}" for (a, b), k in pairs.most_common(14))
        say(f"flags {n}: carry setter->reader pairs ({sum(pairs.values())}, {crossing} across a "
            f"leader or call): {top}")

    # decimal
    entry_p = {"game": cpu(capdir / "game-entry")["P"]}
    for n in image.IMAGES:
        ed = (entry_p[n] >> 3 & 1) if n in entry_p else 0
        d = decimal(p[n], fl[n], ed)
        ins = p[n].g.insns
        arith = [a for a, i in ins.items() if i.mnem in ("ADC", "SBC")]
        by = Counter(frozenset(d[a]) for a in arith)
        txt = ", ".join(f"D {'/'.join(sorted('?' if x is None else str(x) for x in k)) or 'unreached'}"
                        f" {v}" for k, v in sorted(by.items(), key=lambda kv: str(kv[0])))
        say(f"decimal {n}: D at entry {ed}; {len(arith)} ADC/SBC: {txt}")
        odd = [f"{h(a)} D={'/'.join(sorted('?' if x is None else str(x) for x in d[a]))}"
               for a in sorted(arith) if d[a] != {0}]
        say(f"decimal {n}: ADC/SBC not statically binary: {' '.join(odd) or 'none'}")
        plp = [h(a) for a, i in ins.items() if i.mnem in ("PLP", "PHP")]
        say(f"decimal {n}: PHP/PLP sites: {' '.join(plp) or 'none'}")

    # addressing
    for n in image.IMAGES:
        ins = p[n].g.insns
        modes = Counter(i.mode for i in ins.values())
        ab = [i for i in ins.values() if i.mode in ("abx", "aby")]
        wrap = [i for i in ab if i.operand > 0xFF00]
        chip = [i for i in ab if hits(i.operand, i.operand + 0xFF, (CHIPS,))]
        rom = [i for i in ab if hits(i.operand, i.operand + 0xFF, ROM)]
        say(f"addressing {n}: abs,X/abs,Y {len(ab)} sites, {len(wrap)} with base > $FF00, "
            f"{len(chip)} that may reach the chips ({' '.join(h(i.addr) for i in chip)}), "
            f"{len(rom)} that may reach ROM")
        zx = [i for i in ins.values() if i.mode in ("zpx", "zpy")]
        say(f"addressing {n}: zp,X/zp,Y {len(zx)} sites: "
            + " ".join(f"{h(i.addr)} {i.text()}" for i in zx[:12]))
        ind = [i for i in ins.values() if i.mode in ("izy", "izx")]
        par = Counter("odd" if i.operand & 1 else "even" for i in ind)
        ff = [h(i.addr) for i in ind if i.operand == 0xFF]
        ptrs = Counter(i.operand for i in ind)
        say(f"addressing {n}: (zp),Y {modes['izy']} and (zp,X) {modes['izx']} sites; pointers "
            f"at even {par['even']}, odd {par['odd']}; at $FF: {' '.join(ff) or 'none'}; "
            f"{len(ptrs)} distinct pointers")
        jind = [i for i in ins.values() if i.mode == "ind"]
        say(f"addressing {n}: JMP (abs) {len(jind)}: "
            + (" ".join(f"{h(i.addr)} {i.text()}" for i in jind) or "none"))
        stores = [i for i in ins.values() if i.writes_memory()]
        const = Counter()
        for i in stores:
            if i.mode in ("zp", "abs"):
                a = i.operand
                kind = "chip" if hits(a, a, (CHIPS,)) else "rom" if hits(a, a, ROM) else next(
                    (k for k, r in DISPLAY.items() if hits(a, a, r)), "plain")
                const[kind] += 1
        idx = Counter()
        for i in stores:
            if i.mode in ("abx", "aby", "zpx", "zpy"):
                lo = i.operand
                hi = lo + 0xFF
                kind = next((k for k, r in DISPLAY.items() if hits(lo, hi, r)), "plain")
                idx[kind] += 1
            elif i.mode in ("izy", "izx"):
                idx["indirect"] += 1
        say(f"addressing {n}: stores {len(stores)}: constant address {dict(const)}; "
            f"indexed or indirect {dict(idx)}")

    # interrupts
    n = "game"
    pg, ins = p[n], p[n].g.insns
    reach_h = closure(pg, sorted(pg.handlers))
    reach_m = closure(pg, pg.mains)
    shared = reach_h & reach_m
    wr = set()
    for a in reach_h:
        i = ins[a]
        if i.writes_memory() and i.mode in ("zp", "abs") and not hits(i.operand, i.operand, (CHIPS,)):
            wr.add(i.operand)
    idxw = sorted(h(a) for a in reach_h if ins[a].writes_memory() and
                  ins[a].mode not in ("zp", "abs"))
    touch = Counter()
    rmw_shift = []
    for a in reach_m - reach_h:
        i = ins[a]
        if i.mode in ("zp", "abs") and i.operand in wr:
            k = "rmw" if i.writes_memory() and i.mnem not in ("STA", "STX", "STY") else \
                "store" if i.writes_memory() else "read"
            touch[k] += 1
            if i.mnem in ("ASL", "LSR", "ROL", "ROR"):
                rmw_shift.append(f"{h(a)} {i.text()}")
    say(f"interrupts: {len(pg.handlers)} handlers, {len(reach_h)} instructions reachable from "
        f"them, {len(shared)} also reachable from main code")
    say(f"interrupts: handlers write {len(wr)} constant non-chip addresses; indexed or indirect "
        f"handler stores: {' '.join(idxw) or 'none'}")
    say(f"interrupts: main-only instructions on those addresses: {dict(touch)}; shift RMWs: "
        f"{' '.join(rmw_shift) or 'none'}")
    hs = [f"{h(r)} {k}" for r, k in sorted(pg.handlers.items())]
    say(f"interrupts: handlers: {' '.join(hs)}")
    return out


def closure(p: Program, roots) -> set[int]:
    seen, work = set(), list(roots)
    while work:
        a = work.pop()
        if a in seen or a not in p.g.insns:
            continue
        seen.add(a)
        work += p.flow_succ(a)
        if a in p.g.calls:
            work.append(p.g.calls[a])
    return seen


def same_run(f: Flags, s: int, r: int) -> bool:
    """r follows s in straight-line code with no leader or call between (s before r)."""
    lead = f._lead if hasattr(f, "_lead") else None
    if lead is None:
        lead = f._lead = f.leaders()
    ins = f.p.g.insns
    a = s
    for _ in range(64):
        i = ins[a]
        if i.mnem in ("JSR", "RTS", "RTI", "JMP") or (i.mnem in BRANCHES and a != s):
            return False
        a = a + i.size
        if a == r:
            return True
        if a in lead or a not in ins:
            return False
    return False


def cpu(state: Path) -> dict[str, int]:
    out = {}
    for line in (state / "cpu.txt").read_text().splitlines():
        k, v = line.split()
        out[k] = int(v.lstrip("$"), 16)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capdir", type=Path)
    ap.add_argument("survey", type=Path)
    ap.add_argument("--sabotage", choices=("conflicts", "cycles", "page1"),
                    help="a control: forget one list of expected exceptions, so the check fails")
    a = ap.parse_args(argv)
    if a.sabotage:
        {"conflicts": EXPECTED_CONFLICTS, "cycles": EXPECTED_CYCLES,
         "page1": EXPECTED_PAGE1}[a.sabotage].clear()
    images = image.load(a.capdir)
    ann = C.Annotations.load()
    lines = report(images, ann, a.survey, a.capdir)
    for ln in lines:
        print(f"contracts: {ln}")
    return 1 if any("FAIL" in ln for ln in lines) else 0


if __name__ == "__main__":
    sys.exit(main())
