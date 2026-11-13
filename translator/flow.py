"""Flow analyses over one resident image's CFG (translator/cfg.py), shared by the emitter
(translator/emit.py) and the contract measurements (`make contracts`, tools/contracts.py;
docs/translator-design.md T6, T7, T10, T13):

- `Program`: the roots (entries, handoff and RTS-dispatch targets, the interrupt handlers and
  the callees), the lifted IR and the successors within a routine;
- `Stack`: the guest stack depth after the innermost pending return address or interrupt frame,
  per instruction; the RTS sites at depth 0 and the dispatches at depth 2; the PLA PLA drops;
- `Routines`: each root's instructions and RTS sites;
- `Flags`: flag liveness with routine summaries (a callee's first reads, and what it writes on
  every path), and the leaders;
- `Live`: the liveness the emitter lowers with: as `Flags`, but an RTS has live after it the
  flags live at its routines' return sites, so a callee keeps the flags it passes through;
- `decimal`: D before each instruction.
"""

from __future__ import annotations

from collections import defaultdict

from . import cfg as C
from .decode import BRANCHES
from .ir import FLAG_KINDS, FLAGS
from .sem import lift

VBI_SITE, DLI_SITE = 0xE829, 0xE896          # the OS's JMP (VVBLKD) and JMP (VDSLST)
XITVBV = 0xE462
ALL = frozenset(FLAGS)


def h(v: int) -> str:
    return f"${v:04X}"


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

class Live:
    """The flag liveness the emitter lowers with (T6). As `Flags`, except that an RTS has live
    after it what is live at the return sites of the routines that reach it, so a callee keeps
    the flags it passes through to its callers. A JSR still takes its callee's own summary (its
    first reads, and what it writes on every path), so a flag live at one return site is not
    made live at every call of the routine."""

    def __init__(self, fl: Flags):
        self.fl = fl
        p, ins = fl.p, fl.p.g.insns
        self.ret_sites: dict[int, set[int]] = defaultdict(set)     # RTS -> return sites
        for a, roots in fl.rt.rts.items():
            for r in roots:
                for site in fl.rt.callers.get(r, []):
                    if site + 3 in ins:
                        self.ret_sites[a].add(site + 3)
        self.live_in: dict[int, frozenset] = {a: frozenset() for a in ins}
        changed = True
        while changed:
            changed = False
            for a in sorted(ins, reverse=True):
                out = self.live_out(a)
                if a in fl.call:
                    c = fl.call[a]
                    new = fl.live_in[c] | (out - fl.kill[c])
                else:
                    new = fl.r[a] | (out - fl.w[a])
                if new != self.live_in[a]:
                    self.live_in[a] = new
                    changed = True

    def live_out(self, a: int) -> frozenset:
        fl = self.fl
        if a in fl.exit_all:
            return ALL
        if a in self.ret_sites:
            return frozenset().union(*(self.live_in[s] for s in self.ret_sites[a]))
        return frozenset().union(*(self.live_in[s] for s in fl.succ[a]))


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
