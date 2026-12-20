"""Program mode: the 68000 text of each resident image and of `program.s`
(docs/translator-design.md T3, T6, T10-T13).

Per image, in address order, every static instruction gets its own label (the sync build of
T13: a host run hooks the label of a guest instruction), then its lowering (translator/lower.py).
Between instructions the flags flow in the places the previous lowering left them; at a leader
they are canonical for the flags live there (translator/flags.py). A leader is a root (an
entry, a handoff or dispatch target, an interrupt handler, a callee), a branch or jump target, a
return site, any instruction reached other than by falling through from the one before it, and
one that nothing falls into.

The JSR/RTS protocol (T10): the stack analysis (translator/flow.py `Stack`) gives each RTS its
depth: 0 returns natively, 2 dispatches through a compare chain (T11), and an RTS reached at
both depths is emitted once per depth (`_d2`, entered from the predecessors at depth 2). A PLA
that pulls a pending return address drops the native frame.

`program.s` holds the state bytes, the runtime references, the includes and the dispatch table
(guest address, image, label) for the runtime: the entries, handoff targets, the traced targets
of every indirect transfer, the interrupt handlers.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from . import cfg as C
from . import chips, clock, cycles, dlipath, dlitable, flow, hle as H, image, irq, lower as L, smc, support
from .decode import BRANCHES
from .flags import TRACKED, Mover, State, effects, split

TAG = {"boot": "b", "game": "g"}
IMAGE_ID = {"boot": 0, "game": 1}
ENTRY_D = {"boot": 0, "game": None}      # game: from the game-entry capture's P (T7)
RUNTIME = ("rt_native_top", L.INTENA, chips.INDEXED_R, chips.INDEXED_W, chips.POINTER_R,
           chips.POINTER_W, L.PM_STORE, L.KEEP, chips.INDEXED_WT) + L.STOPS
STATE_BYTES = ("G_V", "G_D", "G_I")
# T17 point 5: the runtime's log entries a DLI (dlieval.cpp kDliLogMax), the operand modes that
# reach memory, and the instructions whose access the log knows
DLI_LOG_MAX = 32
MEMORY_MODES = ("zp", "zpx", "zpy", "abs", "abx", "aby")
LOGGED_READS = ("LDA", "LDX", "LDY", "AND", "ORA", "EOR", "BIT", "CMP", "CPX", "CPY", "ADC",
                "SBC")
LOGGED_RMW = ("INC", "DEC", "ASL", "LSR", "ROL", "ROR")
# T17 point 4: the screen ranges whose stores the presenter keeps as of their rows' fetch
SCREEN_RANGES = tuple((image.addr(r["first"]), image.addr(r["last"]))
                      for r in image.rows("display.csv") if r["kind"] == "screen")
DLIST_RANGES = tuple((image.addr(r["first"]), image.addr(r["last"]))
                     for r in image.rows("display.csv") if r["kind"] == "dlist")


def ranges_of(addrs: set[int]) -> list[tuple[int, int]]:
    """A set of addresses as sorted inclusive ranges."""
    out: list[list[int]] = []
    for a in sorted(addrs):
        if out and out[-1][1] == a - 1:
            out[-1][1] = a
        else:
            out.append([a, a])
    return [(a, b) for a, b in out]


# T17 point 4: an indexed read's table in a cacheable handler: its base and the next
# DLI_INDEX_MAX - 1 bytes, the most DLIs a frame has (runtime.h kPresentMaxDli), as the handlers
# index their tables by the DLI counter; the runtime checks every read such a handler's run logs
# against the set (dlieval.cpp), a cached replay reading what its run read
DLI_INDEX_MAX = 32


def read_set(g, code: set[int], logged: bool) -> set[int]:
    """T17 point 4: the guest bytes a DLI handler's code may read: each constant operand's
    address, and each indexed operand's table from its base, over DLI_INDEX_MAX values for a
    handler whose code logs its reads (checked at run time), else over the index's 256 (page
    zero's wrapped); the chips excluded. A read through a pointer has no bounded set and fails
    generation: a handler that makes one would read bytes main code's keeps cannot cover."""
    out: set[int] = set()
    n = DLI_INDEX_MAX if logged else 0x100
    for a in code:
        i = g.insns[a]
        if i.mnem in ("JMP", "JSR") or i.mnem in ("STA", "STX", "STY"):
            continue
        m, o = i.mode, i.operand
        if m in ("izx", "izy"):
            raise EmitError(f"game ${a:04X}: a DLI handler reads through a pointer: its read set "
                            f"is unbounded (T17 point 4)")
        if m in ("zp", "abs"):
            got = {o}
        elif m in ("zpx", "zpy"):
            got = {(o + k) & 0xFF for k in range(n)}
        elif m in ("abx", "aby"):
            got = {(o + k) & 0xFFFF for k in range(n)}
        else:
            continue
        out |= {x for x in got if not chips.in_chips(x)}
    return out


def dli_store(i, ea, rw: str) -> str | None:
    """A cacheable DLI handler's access on a path (T17 point 5, translator/dlipath.py): in the
    chip page only a store to a DLI_TIMED register, an indexed one not to WSYNC (the stores
    rt_present_dli_wx places), and by constant address a read of RANDOM ("random") and a store
    to a DLI_SOUND register; an indexed access whose range meets the chip page needs its index
    known."""
    if ea is None:
        if i.mode in ("abx", "aby") and chips.meets(i.operand, i.operand + 0xFF,
                                                    (chips.CHIP_PAGE,)):
            raise dlipath.Unbounded(f"${i.addr:04X}: an indexed chip store, its index unknown")
        return None
    if not chips.in_chips(ea):
        return None
    try:
        e = chips.entry(ea, rw)
    except chips.ChipError:
        raise dlipath.Unbounded(f"${i.addr:04X}: ${ea:04X} is no chip register") from None
    by_constant = i.mode in ("abs", "zp")
    if rw != "w":
        if e == chips.RANDOM and by_constant:
            return "random"
        raise dlipath.Unbounded(f"${i.addr:04X}: a chip read at ${ea:04X}")
    if e in chips.DLI_SOUND and by_constant:
        return None
    if e not in chips.DLI_TIMED or (i.mode in ("abx", "aby") and e == "antic_w_wsync"):
        raise dlipath.Unbounded(f"${i.addr:04X}: a chip store to {e}")
    return None


def chip_entry(addr: int, rw: str) -> str | None:
    """chips.entry, None where the register has no such direction."""
    try:
        return chips.entry(addr, rw)
    except chips.ChipError:
        return None


# T17 point 5: a store of RANDOM's value, logged with this kind in the entry's last byte (0 a
# read, $FF a store) and the operand's byte (dlieval.cpp's LogEntry): RANDOM alone, AND, ORA, EOR
RANDOM_KIND = {None: 1, "and": 2, "or": 3, "xor": 4}


def random_form(v: dlipath.Rnd) -> tuple[int, tuple | None]:
    """A store of RANDOM's value as its code logs it: (RANDOM_KIND's kind, the operand: ("imm",
    byte), ("abs", address) or None)."""
    return RANDOM_KIND[v.op], v.src


def dli_bound(insns: dict, h: int, code: set, cost_of) -> tuple[int, dict]:
    """T17 point 5: a DLI handler's log bound on its paths from h (translator/dlipath.py, each
    instruction cost_of's), with its chip accesses as dli_store allows them and RANDOM's value
    followed: stored only to a DLI_SOUND register, combined at most once with a constant or a byte
    by constant address that no store of the handler's code (`code`) may reach, and each such
    store of RANDOM's value on every path that reaches it, in one form. Returns (the bound, each
    store of RANDOM's value as random_form gives it); raises dlipath.Unbounded."""
    stored = []                         # the bytes the handler's code may store
    for a in code:
        i = insns[a]
        if i.mode in MEMORY_MODES and (i.mnem in ("STA", "STX", "STY") or i.mnem in LOGGED_RMW):
            lo = 0 if i.mode in ("zpx", "zpy") else i.operand
            hi = 0xFF if i.mode in ("zpx", "zpy") else \
                i.operand + (0xFF if i.mode in ("abx", "aby") else 0)
            stored.append((lo, hi))
    randoms: dict[int, set] = {}        # a store of RANDOM's value: its forms
    plain: set[int] = set()             # a DLI_SOUND store of another value
    last = [None]

    def on_random(i, ea, v):
        if ea is None or not chips.in_chips(ea) or chip_entry(ea, "w") not in chips.DLI_SOUND:
            raise dlipath.Unbounded(f"${i.addr:04X}: RANDOM's value stored other than to a "
                                    f"DLI_SOUND register")
        if v.src and v.src[0] == "abs" and any(lo <= v.src[1] <= hi for lo, hi in stored):
            raise dlipath.Unbounded(f"${i.addr:04X}: RANDOM's value combined with "
                                    f"${v.src[1]:04X}, which the handler stores")
        randoms.setdefault(i.addr, set()).add(v)
        last[0] = i.addr

    def access(i, ea, rw):
        got = dli_store(i, ea, rw)
        if rw == "w" and ea is not None and chips.in_chips(ea) and \
                chip_entry(ea, "w") in chips.DLI_SOUND:
            if last[0] != i.addr:
                plain.add(i.addr)
            last[0] = None
        return got
    bound = dlipath.bound(insns, h, cost_of, access, on_random)
    for a, forms in sorted(randoms.items()):
        if len(forms) > 1 or a in plain:
            raise dlipath.Unbounded(f"${a:04X}: a DLI_SOUND store of RANDOM's value on some paths "
                                    f"only, or of two forms of it")
    return bound, {a: random_form(next(iter(f))) for a, f in randoms.items()}


class EmitError(Exception):
    pass


def label(name: str, addr: int) -> str:
    return f"{TAG[name]}_{addr:04X}"


@dataclass
class Unit:
    name: str
    lines: list[str] = field(default_factory=list)
    stats: Counter = field(default_factory=Counter)
    # (address, text, cycles, taken, cycles on the bus, taken on the bus, runtime calls, the
    # guest clock's share of the cycles, the runtime entries called, space-separated)
    cycles: list[tuple] = field(default_factory=list)
    entries: list[tuple[int, str]] = field(default_factory=list)   # dispatch table rows
    main: dict[int, list[str]] = field(default_factory=dict)       # address -> main-path lines
    sites: dict[str, list[int]] = field(default_factory=dict)      # audit counter -> addresses

    def fall_cost(self, lines: list[str]) -> None:
        """Lines the last instruction runs on its fall-through (not when its branch is taken)."""
        r = self.cycles[-1]
        self.cycles[-1] = r[:2] + (r[2] + cycles.path(lines), r[3],
                                   r[4] + cycles.path(lines, bus=True)) + r[5:]


class Program:
    def __init__(self, images: dict[str, image.Image], entry_p: int | None = None,
                 ann: C.Annotations | None = None, root=image.ANNOTATIONS, hle: bool = True):
        self.images = images
        self.ann = ann or C.Annotations.load(root)
        self.cfgs = C.build_all(images, self.ann, C.load_stops(root))
        for n, g in self.cfgs.items():
            if g.errors:
                raise EmitError(f"{n}: the descent has errors: {g.errors[:3]}")
        self.forms = smc.load(images, root)
        # the HLE rows (T15); hle=False lowers their guest code as translated, for the host
        # tests, which hold each row against that code separately
        self.hle_rows = H.load(root) if hle else []
        self.os = {a: "os_" + n.lower() for a, (n, _) in self.ann.os.items()}
        self.p, self.st, self.rt, self.fl, self.live, self.d = {}, {}, {}, {}, {}, {}
        for n in image.IMAGES:
            g = self.cfgs[n]
            p = self.p[n] = flow.Program(g, self.ann)
            st = self.st[n] = flow.Stack(p)
            rt = self.rt[n] = flow.Routines(p, st)
            fl = self.fl[n] = flow.Flags(p, rt)
            self.live[n] = flow.Live(fl)
            ed = ENTRY_D[n] if ENTRY_D[n] is not None else (entry_p >> 3 & 1 if entry_p is not None
                                                            else 0)
            self.d[n] = flow.decimal(p, fl, ed)
            if st.bad:
                raise EmitError(f"{n}: the stack analysis fails: {st.bad[:3]}")
        self.handler_code = {n: flow.closure(self.p[n], sorted(self.p[n].handlers))
                             for n in image.IMAGES}
        # the DLIs' handler code, which counts on the guest clock for the presenter (T16)
        self.dli_code = {n: flow.closure(self.p[n], sorted(a for a, k in self.p[n].handlers.items()
                                                            if k == "dli"))
                         for n in image.IMAGES}
        for n in image.IMAGES:
            vbi = flow.closure(self.p[n], sorted(a for a, k in self.p[n].handlers.items()
                                                 if k == "vbi"))
            both = vbi & self.dli_code[n]
            if both:
                raise EmitError(f"{n}: code both the VBI and a DLI run: "
                                f"{', '.join(f'${x:04X}' for x in sorted(both)[:4])} (T16)")
        # T17 point 5: each DLI handler's log bound (0: not cacheable), and the code that logs;
        # the game image's only, as the runtime evaluates those (dli_eval_table)
        self.dli_log = {n: self.dli_cacheable(n) if n == "game" else {} for n in image.IMAGES}
        # T17 point 4: the DLIs' read set, and the bytes main code's stores keep (it and the
        # screen ranges), the game image's only
        self.dli_reads = set().union(*[
            read_set(self.cfgs["game"], flow.closure(self.p["game"], [h]), bool(b))
            for h, b in self.dli_log["game"].items()] or [set()])
        self.poke_entries, self.poke_code, self.poke_guards, self.poke_notes = self.dli_pokes()
        rest = self.dli_code["game"] - set().union(*[flow.closure(self.p["game"], [h])
                                                     for h in self.dli_log["game"]] or [set()])
        if rest:
            raise EmitError(f"game: DLI code no handler's closure holds: ${min(rest):04X}")
        self.keep_ranges = ranges_of(self.dli_reads | {x for a, b in SCREEN_RANGES
                                                      for x in range(a, b + 1)})
        self.logged = {n: set().union(*[flow.closure(self.p[n], [h])
                                        for h, b in self.dli_log[n].items() if b] or [set()])
                       for n in image.IMAGES}
        self.atomic = {n: irq.atomic(self, n) for n in image.IMAGES}
        self.clock = {n: clock.Clock(self, n) for n in image.IMAGES}       # T16
        # T17 point 1: the game image's table handlers, and why each other handler is not one
        self.dli_tables, self.dli_not_table = self.dli_table_proofs()
        try:
            self.hle = {n: H.plan(self, n, self.hle_rows) for n in image.IMAGES}
        except H.HleError as e:
            raise EmitError(str(e)) from None
        self.far: set[tuple[str, int, str, str]] = set()    # (image, guest, mnemonic, target)
        self.far_labels: list[str] = []
        self.widened = 0

    # -- per image ---------------------------------------------------------------------
    def leaders(self, n: str) -> set[int]:
        g, p, fl = self.cfgs[n], self.p[n], self.fl[n]
        ins = g.insns
        preds: dict[int, list[tuple[int, str]]] = {a: [] for a in ins}
        for a, i in ins.items():
            nxt = a + i.size
            falls = i.mnem not in ("JMP", "RTS", "RTI", "BRK")
            if falls and nxt in ins:
                preds[nxt].append((a, "fall"))
            for s in fl.succ[a]:
                if s in ins and not (falls and s == nxt and i.mnem not in BRANCHES):
                    preds[s].append((a, "edge"))
        out = set(p.roots) | (g.return_sites() & set(ins))
        for a, ps in preds.items():
            if len(ps) != 1 or ps[0][1] != "fall":
                out.add(a)
        for i in ins.values():
            if i.mnem in BRANCHES or (i.mnem == "JMP" and i.mode == "abs"):
                if i.target in ins:
                    out.add(i.target)
        return out & set(ins)

    def tracked(self, n: str, a: int) -> frozenset:
        return frozenset(self.live[n].live_in.get(a, frozenset()) & set(TRACKED))

    def static_d(self, n: str, a: int) -> int | None:
        ds = self.d[n][a]
        if ds == {0}:
            return 0
        if ds == {1}:
            return 1
        if a in self.handler_code[n] or not ds:
            return None
        raise EmitError(f"{n} ${a:04X}: D is not static ({ds}) outside handler code (T7)")

    def depth_after(self, n: str, a: int) -> int | None:
        d = self.st[n].depth.get(a)
        if d is None:
            return None
        m = self.cfgs[n].insns[a].mnem
        return d + (1 if m in ("PHA", "PHP") else -1 if m in ("PLA", "PLP") else 0)

    def copies(self, n: str, a: int) -> bool:
        """An RTS reached at depth 0 and at depth 2 (T10)."""
        st, p = self.st[n], self.p[n]
        return a in p.dispatch and a in st.seen_at and {0, 2} <= st.seen_at[a]

    def target(self, n: str, site: int, t: int) -> tuple[str, frozenset]:
        g = self.cfgs[n]
        if t in g.stops:
            return f"{label(n, t)}", frozenset()
        if t not in g.insns:
            raise EmitError(f"{n} ${site:04X}: a transfer to ${t:04X}, which is not translated")
        lab = label(n, t)
        if self.copies(n, t) and self.depth_after(n, site) == 2:
            lab += "_d2"
        return lab, self.tracked(n, t)

    def ctx(self, n: str, a: int, lab: str, depth: int | None = None) -> L.Ctx:
        g, p, st = self.cfgs[n], self.p[n], self.st[n]
        i = g.insns[a]
        live = frozenset(self.live[n].live_out(a) & set(TRACKED))
        c = L.Ctx(label=lab, live=live, mode="program", target=lambda t: self.target(n, a, t))
        if i.mnem in ("ADC", "SBC"):
            c.d = self.static_d(n, a)
        if a in g.os_calls:
            c.os_entry = self.os[g.os_calls[a]]
        if a in g.handoffs:
            tn, t = g.handoffs[a]
            c.handoff = label(tn, t)
            c.target = lambda _t, tn=tn: (label(tn, t), self.tracked(tn, t))
        if i.mnem == "RTS":
            c.depth = depth if depth is not None else (2 if a in st.dispatches
                                                        and a not in st.returns else 0)
            if c.depth == 2:
                c.dispatch = tuple(p.dispatch[a])
                c.target = lambda t: (label(n, t), self.tracked(n, t))
            else:
                if a not in st.returns:
                    raise EmitError(f"{n} ${a:04X}: an RTS with no depth-0 path (T10)")
        if i.mnem == "JMP" and i.mode == "ind":
            c.dispatch = tuple(self.ann.indirect.get((n, a), ("", []))[1])
            if not c.dispatch:
                raise EmitError(f"{n} ${a:04X}: JMP (abs) with no traced target (T11)")
        c.drop = a in st.drops
        c.handler = a in self.handler_code[n]
        c.operand_bytes = self.forms.operand.get((n, a))
        c.opcode_check = self.forms.opcode.get((n, a))
        c.atomic = a in self.atomic[n]
        c.log = a in self.logged[n]
        c.random_store = self.dli_random.get((n, a))
        c.inline_chips = a not in self.dli_code[n]
        if n == "game" and a not in self.handler_code[n]:
            c.keep = lambda lo, hi: chips.meets(lo, hi, self.keep_ranges)
        return c

    def dli_cacheable(self, n: str) -> dict[int, int]:
        """T17 point 5: each DLI handler's log bound, or 0 when it is not cacheable: code another
        handler runs too or other code transfers into, a JSR, a pointer operand or a T12 form, a
        chip access other than a store to a DLI_TIMED register (an indexed one's register fixed on
        every path, not WSYNC), a read of RANDOM and a store to a DLI_SOUND register by constant
        address, a use of RANDOM's value other than one AND, ORA or EOR with a constant or a byte
        the handler never stores (by constant address) and a store to a DLI_SOUND register, the
        same on every path, a store into display or PM memory, a path that does not reach the RTI
        within dlipath.MAX_STEPS instructions, or a bound above DLI_LOG_MAX. The bound: the most
        logged accesses on a path (translator/dlipath.py), a DLI_SOUND store one. The stores of
        RANDOM's value, by instruction, go to self.dli_random (RANDOM_KIND's kind and the
        operand)."""
        p, g = self.p[n], self.cfgs[n]
        out = {}
        self.dli_why = getattr(self, "dli_why", {})
        self.dli_random = getattr(self, "dli_random", {})
        for h in sorted(a for a, k in p.handlers.items() if k == "dli"):
            code = flow.closure(p, [h])
            others = set().union(*[flow.closure(p, [o]) for o in p.handlers if o != h] or [set()])
            # entered only as the handler: no other instruction transfers into its code
            into = any(t in code for a in g.insns if a not in code
                       for t in p.flow_succ(a) + ([g.calls[a]] if a in g.calls else []))
            why = "code another handler runs" if code & others else \
                "code other code transfers into" if into else ""
            cost: dict[int, int] = {}
            for a in sorted(code):
                i = g.insns[a]
                m, o = i.mnem, i.operand
                cost[a] = 0
                if m in ("JSR", "BRK") or (m == "JMP" and i.mode != "abs"):
                    why = why or f"${a:04X}: {m} {i.mode}"
                if (n, a) in self.forms.operand or (n, a) in self.forms.opcode:
                    why = why or f"${a:04X}: a T12 form"
                if i.mode in ("izx", "izy", "ind"):
                    why = why or f"${a:04X}: a pointer operand"
                if i.mode in MEMORY_MODES and m != "JMP":
                    lo, hi = o, o + (0xFF if i.mode in ("abx", "aby") else 0)
                    if i.mode in ("zpx", "zpy"):
                        lo, hi = 0, 0xFF
                    store = m in ("STA", "STX", "STY")
                    if chips.meets(lo, hi, (chips.CHIP_PAGE,)):
                        # a store: by constant address to a DLI_TIMED register or a DLI_SOUND one
                        # (logged), or indexed, its register checked on every path (dli_store);
                        # LDA RANDOM by constant address
                        const = i.mode in ("abs", "zp")
                        e = chip_entry(o, "w" if store else "r") if const else None
                        if store and e in chips.DLI_SOUND:
                            cost[a] = 1
                        elif not (store and (i.mode in ("abx", "aby") or e in chips.DLI_TIMED)) \
                                and not (m == "LDA" and e == chips.RANDOM):
                            why = why or f"${a:04X}: a chip access other than a DLI_TIMED or " \
                                f"DLI_SOUND store or a RANDOM read"
                        continue
                    if m not in LOGGED_READS and not store and m not in LOGGED_RMW:
                        why = why or f"${a:04X}: {m} not logged"
                    if store or m in LOGGED_RMW:
                        if L.mark_range(lo, hi) or L.pm_range(lo, hi):
                            why = why or f"${a:04X}: a store into display or PM memory"
                    cost[a] = 2 if m in LOGGED_RMW else 1
            bound, forms = 0, {}
            if not why:
                try:
                    def cost_of(i, cost=cost):
                        if i.addr not in cost:
                            raise dlipath.Unbounded(f"${i.addr:04X}: outside the handler's code")
                        return cost[i.addr]
                    bound, forms = dli_bound(g.insns, h, code, cost_of)
                except dlipath.Unbounded as e:
                    why = str(e)
            if not why and bound > DLI_LOG_MAX:
                why = f"a bound of {bound}, above DLI_LOG_MAX"
            out[h] = 0 if why else bound
            self.dli_why[(n, h)] = why
            if not why:
                for a, form in forms.items():
                    self.dli_random[(n, a)] = form
        return out

    def dli_table_proofs(self) -> tuple[dict[int, dlitable.Table], dict[int, str]]:
        """T17 point 1, O14: each game DLI handler that translator/dlitable.py proves a table,
        and the reason for each other one. A table's source outside the DLIs' read set, which
        the keeps and the table's marks cover, fails generation."""
        n = "game"
        g, ck = self.cfgs[n], self.clock[n]
        tables, why = {}, {}
        for h in sorted(self.dli_log[n]):
            try:
                t = dlitable.table(g.insns, h, ck.charge, ck.remaining)
            except dlitable.NotTable as e:
                why[h] = str(e)
                continue
            out = sorted(a for a in t.readers() if a not in self.dli_reads)
            if out:
                raise EmitError(f"game: table handler ${h:04X} reads ${out[0]:04X}, outside the "
                                f"DLIs' read set (T17 point 1)")
            tables[h] = t
        return tables, why

    def dli_table_text(self, ev: list[int]) -> list[str]:
        """dli_table_index, parallel to dli_eval_table: each table handler's table (dlieval.cpp's
        DliTable), else 0. A table: the counter's address, its reader map's size, and its rows
        (by counter value: the first write's index and their count), writes (the end in the
        handler's counted cycles, the latch index, 1 for a constant, and the constant or the
        source's address) and reader map (each source address and its counter values' bits)."""
        out = ["", "; the table handlers (T17 point 1): each one's counter, rows, writes and reader",
               "; map, else 0", "\teven", "dli_table_index:"]
        out += [f"\tdc.l\t{f'dli_table_{a:04x}' if a in self.dli_tables else '0'}" for a in ev]
        for a in ev:
            t = self.dli_tables.get(a)
            if t is None:
                continue
            rd = t.readers()
            lab = f"dli_table_{a:04x}"
            out += [f"{lab}:", f"\tdc.w\t${t.counter:04x},{len(rd)}",
                    f"\tdc.l\t{lab}_rows,{lab}_writes,{lab}_readers", f"{lab}_rows:"]
            k = 0
            for row in t.writes:
                out.append(f"\tdc.w\t{k}\n\tdc.b\t{len(row)},0")
                k += len(row)
            out.append(f"{lab}_writes:")
            for row in t.writes:
                for w in row:
                    out.append(f"\tdc.w\t{w.end}\n\tdc.b\t${w.latch:02x},{int(w.const)}\n"
                               f"\tdc.w\t${w.src:04x}")
            out.append(f"{lab}_readers:")
            out += [f"\tdc.w\t${addr:04x},0\n\tdc.l\t${m:08x}" for addr, m in rd.items()]
        return [x for ln in out for x in ln.split("\n")]

    def dli_pokes(self) -> tuple[set[int], set[int], dict, set[int]]:
        """Bounded streams, guards for indexed reads, and handlers with collision notes."""
        n = "game"
        g = self.cfgs[n]
        entries, code, guards, notes = set(), set(), {}, set()
        guarded, collision = set(), set()
        indexed = ("abx", "aby", "zpx", "zpy")

        def access(i, ea, rw):
            dli_store(i, ea, rw)
            if rw == "r" and i.mode in indexed and (ea is None or ea not in self.dli_reads):
                guarded.add(i.addr)
            if ea is None or not chips.in_chips(ea):
                return None
            e = chip_entry(ea, rw)
            if (rw == "r" and e == chips.RANDOM) or (rw == "w" and e in chips.DLI_SOUND):
                return None         # dli_cacheable already proved the RANDOM and sound accesses
            if rw != "w" or e not in chips.DLI_TIMED or (i.mode in indexed and ea >> 8 != 0xD0):
                raise dlipath.Unbounded("chip access outside the Copper store stream")
            if 0xD000 <= ea <= 0xD00C or ea in (0xD01D, 0xD400, 0xD407):
                collision.add(i.addr)
            return None

        def cost(i):
            return int(i.mnem in ("STA", "STX", "STY") and chips.in_chips(i.operand))

        for h, log_bound in self.dli_log[n].items():
            if not log_bound:
                continue
            closure = flow.closure(self.p[n], [h])
            guarded.clear()
            collision.clear()
            try:
                bound = dlipath.bound(g.insns, h, cost, access)
            except dlipath.Unbounded:
                continue
            if 0 < bound <= DLI_LOG_MAX:
                entries.add(h)
                code.update(closure)
                if collision:
                    notes.add(h)
                for a in guarded:
                    i = g.insns[a]
                    mask = 0xFF if i.mode in ("zpx", "zpy") else 0xFFFF
                    valid = {x for x in range(256) if ((i.operand + x) & mask) in self.dli_reads}
                    if len(valid) != 256:
                        guards[a] = tuple(ranges_of(valid))
        return entries, code, guards, notes

    def unit(self, n: str, poke: bool = False) -> Unit:
        g = self.cfgs[n]
        ins = g.insns
        u = Unit(n)
        self.far_labels, self.widened = [], 0
        lead = self.leaders(n)
        order = sorted(self.poke_code if poke else set(ins) | set(g.stops))
        prefix = "poke_" if poke else ""
        cold: list[str] = []
        fs: State | None = None
        prev_falls_to: int | None = None
        out = u.lines
        for k, a in enumerate(order):
            lab = prefix + label(n, a)
            nxt_emitted = order[k + 1] if k + 1 < len(order) else None
            if a in g.stops:
                out += [f"{lab}:", f"\tmove.w\t#${a:x},d7", "\tjmp\trt_stop_site"]
                u.stats["stop site"] += 1
                u.sites.setdefault("stop site", []).append(a)
                u.cycles.append((a, "stop", 0, 0, 0, 0, 0, 0, ""))
                fs, prev_falls_to = None, None
                out += cold
                cold = []
                continue
            i = ins[a]
            pl = self.hle[n]
            if a in pl.skipped:                 # inside a replaced range (T15)
                u.cycles.append((a, i.text(), 0, 0, 0, 0, 0, 0, ""))
                continue
            if a in pl.replace:
                entry, head, turn, ex = pl.replace[a]
                lines = [f"\tmoveq\t#{head},d6", f"\tmoveq\t#{turn},d7", f"\tjsr\t{entry}"]
                out.append(f"{lab}:\t\t\t\t; HLE {entry}: ${a:04X}-${ex - 1:04X}")
                out += lines
                u.main.setdefault(a, []).extend(lines)
                u.stats["hle range"] += 1
                u.sites.setdefault("hle range", []).append(a)
                u.cycles.append((a, i.text(), cycles.path(lines), 0,
                                 cycles.path(lines, bus=True), 0, 1, 0, entry))
                fs = State.canonical(self.tracked(n, ex))
                if min((x for x in order if x > a and x not in pl.skipped), default=None) == ex:
                    prev_falls_to = ex
                else:
                    out += self.wide(n, a, [f"\tbra.w\t{label(n, ex)}"])[0]
                    prev_falls_to = None
                continue
            if a in lead or prev_falls_to != a or fs is None:
                fs = State.canonical(self.tracked(n, a))
            for depth in ((0, 2) if self.copies(n, a) else (None,)):
                dl = lab if depth != 2 else lab + "_d2"
                c = self.ctx(n, a, dl, depth)
                if poke:
                    c.log = False
                    c.poke = self.clock[n].remaining.get(a)
                    c.poke_read = self.poke_guards.get(a)
                    c.target = lambda t: (prefix + label(n, t), self.tracked(n, t))
                try:
                    lw = L.lower(i, c, fs if depth != 2 else State.canonical(self.tracked(n, a)))
                except L.LowerError as e:
                    raise EmitError(f"{n}: {e}") from None
                lw.out, hook = self.timed(n, a, lw.out, dl)
                if a in self.dli_code[n] and any(split(x)[0] == "jsr" and split(x)[2]
                                                 and split(x)[2][0] == chips.POINTER_W
                                                 for x in lw.cold):
                    raise EmitError(f"{n} ${a:04X}: a DLI's store through a pointer that may "
                                    f"reach the chips, which the presenter does not place (T16)")
                lw.cold += hook
                if not poke:
                    lw.out, tr = self.wide(n, a, lw.out)
                    lw.cold, tr2 = self.wide(n, a, lw.cold)
                    lw.cold += tr + tr2
                out.append(f"{dl}:\t\t\t\t; {i.text()}")
                out += lw.out
                u.main.setdefault(a, []).extend(lw.out)
                cold += lw.cold
                u.stats.update(lw.stats)
                for c_, v in lw.stats.items():
                    u.sites.setdefault(c_, []).extend([a] * v)
                runtime = [x.split()[-1] for x in lw.out if x.strip().startswith("jsr")
                           and not x.split()[-1].startswith(("b_", "g_", "rt_adc", "rt_sbc"))]
                taken = taken_bus = 0
                if i.mnem in BRANCHES:
                    taken, taken_bus = self.taken_cost(lw), self.taken_cost(lw, bus=True)
                u.cycles.append((a, i.text(), cycles.path(lw.out) + self.helper_cost(lw.out),
                                 taken, cycles.path(lw.out, bus=True)
                                 + self.helper_cost(lw.out, bus=True), taken_bus, len(runtime),
                                 clock.LEA_CYCLES if a in self.clock[n].charge else 0,
                                 " ".join(runtime)))
                if depth == 0:
                    keep = lw
            if self.copies(n, a):
                lw = keep
            # fall-through
            nxt = a + i.size
            prev_falls_to = None
            if lw.falls and i.mnem not in ("JMP", "RTS", "RTI", "BRK"):
                if nxt not in ins and nxt not in g.stops:
                    raise EmitError(f"{n} ${a:04X}: falls through to ${nxt:04X}, which is not "
                                    f"translated")
                fs = lw.fs
                if nxt in lead or nxt in g.stops:
                    live = self.tracked(n, nxt) if nxt in ins else frozenset()
                    st = fs.copy()
                    lines: list[str] = []
                    Mover(st, lambda ln: (lines.append("\t" + ln),
                                          st.apply(effects("\t" + ln)))).canonical(live)
                    out += lines
                    u.fall_cost(lines)
                    fs = State.canonical(live)
                    if self.copies(n, nxt) and self.depth_after(n, a) == 2:
                        lines = self.wide(n, a, [f"\tbra.w\t{label(n, nxt)}_d2"])[0]
                        out += lines
                        u.fall_cost(lines)
                        continue
                if nxt_emitted != nxt:
                    branch = [f"\tbra.w\t{prefix}{label(n, nxt)}"]
                    lines = branch if poke else self.wide(n, a, branch)[0]
                    out += lines
                    u.fall_cost(lines)
                else:
                    prev_falls_to = nxt
            if prev_falls_to is None and cold:
                out += cold         # nothing falls in here: the cold paths stay within a .w
                cold = []           # branch of their sites
        u.lines = [f"; {n} image: {len(ins)} instructions"] + out + ["", "; out of line"] + cold
        # the dispatch table: entries, handoff and indirect targets, handlers
        p = self.p[n]
        rows = set(p.mains) | set(p.handlers)
        for (img, site), (kind, ts) in self.ann.indirect.items():
            if img == n:
                rows |= {t for t in ts if t in ins}
        u.entries = [(a, label(n, a)) for a in sorted(rows)]
        return u

    def timed(self, n: str, a: int, lines: list[str], lab: str) -> tuple[list[str], list[str]]:
        """The guest clock and the HLE rows at one instruction (T15, T16; translator/clock.py,
        translator/hle.py): a hook's wait check first, then the leader's lea; an entry an HLE
        row substitutes; before a runtime entry that reads the clock, d6.w = the cycles its
        block counts after this instruction (0 in handler code, which does not count). Returns
        the lines and the cold lines of the wait's call."""
        ck, pl = self.clock[n], self.hle[n]
        out, cold = [], []
        if a in pl.skips:
            entry, params = pl.skips[a]
            out += [f"\tlea\t{lab}_skip(pc),a0", f"\tjsr\t{entry}"]
        if a in pl.hooks:
            out += ["\tcmpa.l\ta3,a5", f"\tbcc.w\t{lab}_wait", f"{lab}_back:"]
            cold += [f"{lab}_wait:", f"\tjsr\t{pl.hooks[a]}", f"\tbra.w\t{lab}_back"]
        if a in pl.skips:
            cold += ["\teven", f"{lab}_skip:"] + pl.skips[a][1]
        if a in ck.charge:
            out.append(f"\tlea\t{ck.charge[a]}(a5),a5")
        sub = pl.subst.get(a)
        if sub:
            old, new, turn = sub
            if not any(ln == f"\tjsr\t{old}" for ln in lines):
                raise EmitError(f"{n} ${a:04X}: the HLE row's {old} is not in the lowering")
            lines = [f"\tmoveq\t#{turn},d7\n\tjsr\t{new}" if ln == f"\tjsr\t{old}" else ln
                     for ln in lines]
            lines = [x for ln in lines for x in ln.split("\n")]
        if a in self.dli_code[n]:
            return out + self.dli_writes(n, a, lines), cold
        calls = [ln for ln in lines if split(ln)[0] == "jsr" and split(ln)[2]
                 and split(ln)[2][0] in clock.TIMED]
        if calls and any("d6" in ln for ln in lines):
            raise EmitError(f"{n} ${a:04X}: a clock read in a lowering that uses d6")
        for ln in lines:
            if ln in calls:
                out.append(f"\tmove.w\t#{ck.remaining.get(a, 0)},d6")
            out.append(ln)
        return out, cold

    def dli_writes(self, n: str, a: int, lines: list[str]) -> list[str]:
        """A DLI's instruction (T16, translator/clock.py): a store the presenter places goes to
        its timed entry with d6.w the cycles its block counts after it, an indexed chip store to
        rt_chip_wx_t with them in d6's upper word; a clock read as in main code. A store to
        another chip register, or one through a pointer that may reach the chips, fails."""
        rem = self.clock[n].remaining.get(a)
        i = self.cfgs[n].insns[a]
        out = []
        for ln in lines:
            mn, _, ops = split(ln)
            t = ops[0] if mn == "jsr" and ops else None
            if t is None or (t not in chips.all_entries() and t not in RUNTIME):
                out.append(ln)
                continue
            if t in chips.DLI_TIMED or t == chips.INDEXED_W or t in clock.TIMED:
                if rem is None:
                    raise EmitError(f"{n} ${a:04X}: a DLI's {t} with no count after it (T16)")
                if t != chips.INDEXED_W and any("d6" in x for x in lines if x != ln):
                    raise EmitError(f"{n} ${a:04X}: a DLI's {t} in a lowering that uses d6")
            if t in chips.DLI_TIMED:
                if not (i.mnem in ("STA", "STX", "STY") and i.mode == "abs"):
                    raise EmitError(f"{n} ${a:04X}: a DLI's {t} by {i.text()}, not a 4-cycle "
                                    f"absolute store (T16)")
                out += [f"\tmove.w\t#{rem},d6", f"\tjsr\t{chips.timed(t)}"]
            elif t == chips.INDEXED_W:
                if not (i.mnem == "STA" and i.mode in ("abx", "aby")):
                    raise EmitError(f"{n} ${a:04X}: a DLI's {t} by {i.text()}, not a 5-cycle "
                                    f"indexed store (T16)")
                out += ["\tswap\td6", f"\tmove.w\t#{rem},d6", "\tswap\td6",
                        f"\tjsr\t{chips.INDEXED_WT}"]
            elif t in clock.TIMED:
                out += [f"\tmove.w\t#{rem},d6", ln]
            elif "_w_" in t and t not in chips.DLI_UNTIMED or t == chips.POINTER_W:
                raise EmitError(f"{n} ${a:04X}: a DLI's {t}, which the presenter does not place "
                                f"(T16)")
            else:
                out.append(ln)
        return out

    def wide(self, n: str, a: int, lines: list[str]) -> tuple[list[str], list[str]]:
        """The far branches of `self.far` (out of a .w branch's range, found by translator/
        gen.py from vasm): a bra becomes a jmp, a conditional branch goes through a jmp in the
        cold lines (its not-taken path is unchanged). Returns the lines and the trampolines."""
        if not self.far:
            return lines, []
        out, tramp = [], []
        for ln in lines:
            mn, _, ops = split(ln)
            key = (n, a, mn, ops[0] if ops else "")
            if key not in self.far:
                out.append(ln)
            elif mn == "bra":
                out.append(f"\tjmp\t{ops[0]}")
                self.widened += 1
            else:
                t = f"{label(n, a)}_far{len(self.far_labels)}"
                self.far_labels.append(t)
                out.append(f"\t{mn}.w\t{t}")
                tramp += [f"{t}:", f"\tjmp\t{ops[0]}"]
                self.widened += 1
        return out, tramp

    def helper_cost(self, lines: list[str], bus: bool = False) -> int:
        out = 0
        for ln in lines:
            s = ln.split()
            if len(s) == 2 and s[0] == "jsr" and s[1] in support.HELPERS:
                out += self.helper_path(s[1], bus)
        return out

    def helper_path(self, name: str, bus: bool = False) -> int:
        body, on = [], False
        for ln in support.TEXT.splitlines():
            if ln.startswith(f"{name}:"):
                on = True
                continue
            if on and ln and not ln[0].isspace() and not ln.startswith("."):
                break
            if on:
                body.append(ln)
        return cycles.path(body, bus)

    def taken_cost(self, lw: L.Lowered, bus: bool = False) -> int:
        """A branch's cost when taken: its lines up to the branch, the branch taken, and the
        trampoline that brings the target's flags home, if any."""
        def cost(ln, taken=False):
            c = cycles.cost(ln, taken)
            return cycles.on_bus(c) if bus else c
        total = 0
        for ln in lw.out:
            mn = ln.split()[0] if ln.strip() else ""
            if mn.startswith("b") and mn.split(".")[0] in cycles.BCC:
                total += cost(ln, taken=True)
                dest = ln.split()[-1]
                if any(c.startswith(f"{dest}:") for c in lw.cold):
                    k = next(j for j, c in enumerate(lw.cold) if c.startswith(f"{dest}:"))
                    for c in lw.cold[k + 1:]:
                        if not c.startswith("\t"):
                            break
                        total += cost(c, taken=True)
                return total
            total += cost(ln)
        return total

    # -- the program -------------------------------------------------------------------
    def program_text(self, units: dict[str, Unit]) -> list[str]:
        """The sections are the linker's standard names, so the Amiga link merges them into its
        own .text, .data and .bss, the three a debugger relocates (docs/amiga-build.md)."""
        refs = set(RUNTIME) | set(self.os.values()) | set(chips.all_entries()) | set(H.ENTRIES)
        if self.poke_entries:
            refs.add("rt_chip_latch")
        out = ["; the assembly root (docs/translator-design.md T3)", ""]
        out += [f"\txref\t{r}" for r in sorted(refs)]
        out += ["\txdef\tG_V,G_D,G_I,rt_dirty,dispatch_table,dispatch_count", ""]
        out += ["\txdef\tdli_eval_table,dli_eval_count,dli_poke_table,dli_poke_notes", ""]
        out += ["\txdef\tdli_table_index", ""]
        out += ["\txdef\tdlist_mark_ranges,dlist_mark_count", ""]
        out += ["\txdef\tkeep_read_ranges,keep_read_count,keep_screen_ranges,keep_screen_count",
                ""]
        out += ["\tsection\t.text,code", "\tinclude\t\"support.s\""]
        out += [f"\tinclude\t\"{n}.s\"" for n in image.IMAGES]
        out += self.unit("game", poke=True).lines
        out += ["", "\tsection\t.bss,bss", "G_V:\tds.b\t1", "G_D:\tds.b\t1", "G_I:\tds.b\t1",
                "\teven", f"rt_dirty:\tds.b\t${0x10000 >> L.MARK_SHIFT:x}", "",
                "\tsection\t.data,data", "; guest address, image (0 boot, 1 game), label",
                "dispatch_table:"]
        n_rows = 0
        for n in image.IMAGES:
            for a, lab in units[n].entries:
                out += [f"\tdc.w\t${a:04x},{IMAGE_ID[n]}", f"\tdc.l\t{lab}"]
                n_rows += 1
        out += [f"dispatch_count:\tdc.w\t{n_rows}"]
        # the DLI handlers that run as band generators (T17): their guest addresses, game image,
        # and their log bounds (T17 point 5: 0, not cacheable)
        ev = self.dli_evaluable(units)
        logged = [h for h, b in self.dli_log["game"].items() if b]
        if not set(logged) <= set(ev):
            raise EmitError(f"game: a cacheable DLI handler is not evaluable: "
                            f"{', '.join(f'${h:04X}' for h in sorted(set(logged) - set(ev)))}")
        out += ["", "; the DLI handlers the runtime evaluates as band generators (T17), and the",
                "; log bound of each (T17 point 5: 0, not cacheable)", "\teven",
                "dli_eval_table:"]
        out += [f"\tdc.w\t${a:04x},{self.dli_log['game'][a]}" for a in ev]
        out += [f"dli_eval_count:\tdc.w\t{len(ev)}"]
        out += ["\teven", "dli_poke_table:"]
        out += [f"\tdc.l\t{'poke_' + label('game', a) if a in self.poke_entries else '0'}"
                for a in ev]
        out += ["dli_poke_notes:"] + [f"\tdc.b\t{int(a in self.poke_notes)}" for a in ev] + ["\teven"]
        out += self.dli_table_text(ev)
        # T17 point 4: the DLIs' read set and the screen ranges, each range first and last
        reads = ranges_of(self.dli_reads)
        out += ["", "; the DLIs' read set and the screen ranges, whose stores by main code the",
                "; runtime keeps (T17 point 4): first, last", "keep_read_ranges:"]
        out += [f"\tdc.w\t${a:04x},${b:04x}" for a, b in reads]
        out += [f"keep_read_count:\tdc.w\t{len(reads)}", "keep_screen_ranges:"]
        out += [f"\tdc.w\t${a:04x},${b:04x}" for a, b in SCREEN_RANGES]
        out += [f"keep_screen_count:\tdc.w\t{len(SCREEN_RANGES)}"]
        out += ["dlist_mark_ranges:"]
        out += [f"\tdc.w\t${a:04x},${b:04x}" for a, b in DLIST_RANGES]
        out += [f"dlist_mark_count:\tdc.w\t{len(DLIST_RANGES)}"]
        return out

    def dli_evaluable(self, units: dict[str, Unit]) -> list[int]:
        """The game image's DLI handlers that can run outside their DLI (T17): no chip read in
        their code but RANDOM's, which reads the guest clock. A handler that reads another chip
        register keeps the copper interrupt's delivery."""
        n = "game"
        p, u = self.p[n], units[n]
        reads = {e for e in chips.all_entries() if "_r_" in e} - {"pokey_r_random"}
        reads |= {chips.INDEXED_R, chips.POINTER_R}
        out = []
        for h in sorted(a for a, k in p.handlers.items() if k == "dli"):
            code = flow.closure(p, [h])
            bad = [a for a in sorted(code) for ln in u.main.get(a, [])
                   if split(ln)[0] == "jsr" and split(ln)[2] and split(ln)[2][0] in reads]
            if not bad:
                out.append(h)
        return out
