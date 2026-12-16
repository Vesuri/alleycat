#!/usr/bin/env python3
"""The generated program against the host 6502 core, block by block (`make test-blocks`,
docs/translator-design.md "Tests").

The text of both images exactly as `make gen` emits it (program mode: real labels, the flags
flowing between instructions, the JSR/RTS protocol of T10, the compare chains of T11, the masked
shifts of T13, the cold paths and far branches) is assembled once with the runtime entries as
stubs. A block runs from a leader the survey runs executed to the next leader, or to a runtime
entry, from a random state on the image's own memory:
- 68000 side: the leader's label with its live flags in their homes (T6) and a native return
  sentinel on a7; it stops at the first leader label it reaches (the entry's only on a second
  visit), at the sentinel, or at a runtime entry. The chip entries and the checked paths' stubs
  have plain-RAM semantics, as the core's memory is plain RAM.
- 6502 side: the original bytes stepped on the host 6502 core until the PC is a leader, after
  an RTS, RTI or BRK, after a handoff, or at an OS entry, a stop site or a code-write stop (T12).

Compared: where both stopped (the guest PC of the label reached, the return address the native
return carries, the OS entry, the dispatcher's stop when the 6502's target is no table target,
a stop site, a code-write stop), A, X and Y (with X's and Y's bits 8-15 zero), S, all 64 KB of
memory, the flags live at the leader reached (D and I always), and a dirty mark for every display
byte written (T9). A handler's RTI returns to the delivery, which owns the frame: its PC and flags
are not compared.

The guest clock (T16): a5's change over the block against the NMOS base cycles of the
instructions the 6502 ran, plus, after a JSR, the return points the test finds folded (every
predecessor the JSR before it: the JSR's block counts them), less, from a folded leader, what the
JSR before it counted already; 0 in the VBI's handler code (a DLI's counts). At a clock-reading
entry and at a DLI's timed write (translator/chips.py DLI_TIMED; rt_chip_wx_t's count in d6's
upper word), a5 - d6 against the cycles the 6502 had run to the end of that instruction, on the
same terms.

The keeps (T17 point 4): in main code, every byte of the DLIs' read set or a screen range the
68000 stores must have had an rt_keep of its address (from a1) before its first store.

The DLIs' cache (T17 point 5): in a cacheable handler's code, the log the 68000 writes through
a2 against the accesses of the 6502's run, entry by entry: before each instruction that reads its
memory operand, the address and the byte; after each that stores to it, the address and the byte
stored; after a store to a POKEY sound register (chips.DLI_SOUND), its register as the latch's
byte (the harness's rt_chip_latch, m68k_diff.inline_equs) and the byte stored, or for a store of
RANDOM's value (the translator's dli_random) the byte of its AND, ORA or EOR (0 for RANDOM alone)
and its kind; the chips' timed stores and RANDOM's read not logged.

The DLIs' log bound (T17 point 5): each cacheable handler run whole on the host 6502 core,
HANDLER_RUNS times, from the image's memory with the bytes its code may read at random (half of
them small) and random registers, to its RTI: the accesses its code logs (as above, from the
core's own addresses) never pass the handler's bound, the most of them reach it, and its chip
accesses are stores to DLI_TIMED registers, an indexed one not to WSYNC, and by constant address
RANDOM's read and stores to DLI_SOUND registers (each logged).

The return protocol (T10): a block that ends at a JSR's callee then returns through the
native return address the jsr pushed, with d7 and d6 at random, and must reach the return
site's label: no return site compares the guest bytes. A native return (an RTS at depth 0)
must leave its JSR's address in the guest stack it dropped.

The stack page (T10): a store through a run-time address into $0100-$01FF must reach
rt_stop_stack with its guest address in d7; a third of the states aim the block's pointer
stores into PM memory, a sixth at page one and its edges, and a sixth at the first byte of each of
the keep set's ranges (T17 point 4). Then every block whose first
pointer store, a STA (zp),Y, comes before any change of Y runs aimed exactly at $0100 and at
$01FF.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import random
import re
import struct
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
import m68k_core as M  # noqa: E402
import m68k_diff as D  # noqa: E402
import m6502_diff as X  # noqa: E402
from translator import chips, clock as K, emit, flow, gen, hle as H, image, map as tmap  # noqa: E402
from translator import lower as L  # noqa: E402
from translator.decode import decode  # noqa: E402
from translator.flags import TRACKED  # noqa: E402
from translator.ir import FLAG_BIT  # noqa: E402
from translator.support import TEXT as SUPPORT  # noqa: E402

LABEL = re.compile(r"^([bg])_([0-9A-F]{4})(_d2)?:")
IMG = {"b": "boot", "g": "game"}
NATIVE_TOP = D.STATE + 0x90      # rt_native_top: a long holding the native stack's top
# the 6502's operand accesses, by mode and instruction (the DLI log's check, T17 point 5)
MEMORY_MODES = ("zp", "zpx", "zpy", "abs", "abx", "aby")
STORES = ("STA", "STX", "STY")
RMW = ("INC", "DEC", "ASL", "LSR", "ROL", "ROR")
SENTINELS = 4                    # native return sentinels (a PLA drop takes one, T10)
STEPS = 400
DISPATCH_RUNS = 32               # extra runs of each depth-2 RTS site's block
STACK_EDGES = (0x0100, 0x01FF)   # the stack page's edges, aimed at exactly by STACK_RUNS (T10)
STACK_RUNS = 4                   # extra runs of each such block per edge
HANDLER_RUNS = 2000              # whole runs of each cacheable DLI handler (T17 point 5)
HANDLER_STEPS = 4000             # a handler's instructions before its RTI, at most
POKE_LATCH = D.GUEST + 0xD200 - 0x20        # m68k_diff.inline_equs' stand-in chip latch


class Program:
    """The emitted program assembled with stubs, its labels and the analyses behind it."""

    def __init__(self, capdir: Path, tmp: Path, hle: bool = False, extra: str = "",
                 defined: tuple = (), calls: tuple = (), inline: dict | None = None,
                 poke: bool = False):
        """hle: the program with its HLE rows (the tests' default is without, T15). extra:
        runtime text assembled after the program, defining `defined` and calling `calls`,
        which get stubs (tests/pace_diff.py). inline: host addresses for some of the inline
        registers' bytes instead of their guest addresses (CONSOL's input apart from its latch,
        tests/pace_diff.py)."""
        self.images, self.prog, self.units, _proof, _size = gen.build(
            capdir, tmp / ("gen" if not hle else "gen-hle"), hle=hle)
        p = self.prog
        self.os_addr = {v: a for a, v in p.os.items()}
        names = [x for x in D.stub_names() if x != "rt_native_top"]
        names += sorted(set(p.os.values())) + ["T_NRET"]
        names += [x for x in H.ENTRIES if x not in defined] + list(calls)
        self.stub_at = {n: D.STUB + 4 * k for k, n in enumerate(names)}
        labels: list[str] = []
        body: list[str] = []
        for n in image.IMAGES:
            for ln in self.units[n].lines:
                m = LABEL.match(ln)
                if m:
                    labels.append(ln.split(":", 1)[0])
                body.append(ln)
        poke_labels = {h: "poke_" + emit.label("game", h) for h in p.poke_entries} if poke else {}
        if poke_labels:
            defined += tuple(poke_labels.values())
            body += p.unit("game", poke=True).lines
        src = [f"{k}\tequ\t${a:x}" for k, a in self.stub_at.items()]
        src += [f"{k}\tequ\t${a:x}" for k, a in D.G.items()]
        src += [f"rt_dirty\tequ\t${D.DIRTY:x}", f"{L.INTENA}\tequ\t${D.INTENA:x}",
                f"rt_native_top\tequ\t${NATIVE_TOP:x}"]
        for ln in D.inline_equs():
            name = ln.split("\t")[0]
            src.append(f"{name}\tequ\t${inline[name]:x}" if name in (inline or {}) else ln)
        src += [f"\torg\t${D.CODE:x}", "labels:"] + [f"\tdc.l\t{x}" for x in labels]
        src += [f"\tdc.l\t{x}" for x in defined]
        src += body + [SUPPORT, extra]
        text = "\n".join(src) + "\n"
        key = hashlib.sha256(text.encode()).hexdigest()[:16]
        out = tmp / f"program-{key}.bin"
        self.code = out.read_bytes() if out.exists() else M.assemble(text, out)
        # host -> [(image, guest, d2)]: an empty lowering (a CLC or SEC folded into the next
        # instruction) shares its address with the next label
        self.defined_at = {x: int.from_bytes(self.code[4 * (len(labels) + k):][:4], "big")
                           for k, x in enumerate(defined)}
        self.poke_at = {h: self.defined_at[lab] for h, lab in poke_labels.items()}
        self.labels_at: dict[int, list[tuple[str, int, bool]]] = {}
        self.host: dict[tuple[str, int], int] = {}
        for k, lab in enumerate(labels):
            h = int.from_bytes(self.code[4 * k:4 * k + 4], "big")
            m = LABEL.match(lab + ":")
            n, a, d2 = IMG[m.group(1)], int(m.group(2), 16), bool(m.group(3))
            self.labels_at.setdefault(h, []).append((n, a, d2))
            if not d2:
                self.host[(n, a)] = h
        self.starts = sorted(self.labels_at)
        self.leaders = {n: p.leaders(n) for n in image.IMAGES}
        self.dispatch_targets = {n: sorted({t for a in p.st[n].dispatches
                                            for t in p.p[n].dispatch.get(a, ())})
                                 for n in image.IMAGES}
        self.folded = {n: self.fold_points(n) for n in image.IMAGES}
        self.vbi_code = {n: p.handler_code[n] - p.dli_code[n] for n in image.IMAGES}
        self.stops_at = {h for h, ls in self.labels_at.items()
                         if any(d2 or a in self.leaders[n] or a in p.cfgs[n].stops
                                for n, a, d2 in ls)}

    def fold_points(self, n: str) -> set[int]:
        """The return points the clock folds into their JSR's block: main-code leaders whose
        every predecessor (fall-through or edge) is the JSR just before them (T16)."""
        p = self.prog
        g, fl = p.cfgs[n], p.fl[n]
        preds: dict[int, set[int]] = {}
        for a, i in g.insns.items():
            if i.mnem not in K.ENDS and a + i.size in g.insns:
                preds.setdefault(a + i.size, set()).add(a)
            for t in fl.succ[a]:
                preds.setdefault(t, set()).add(a)
        return {x for x in self.leaders[n] - (p.handler_code[n] - p.dli_code[n])
                if preds.get(x) and preds[x] == {x - 3} and g.insns[x - 3].mnem == "JSR"}

    def run_cycles(self, n: str, a: int) -> int:
        """The base cycles from `a` to the end of its block and of the folded points after it."""
        g, total = self.prog.cfgs[n], 0
        while True:
            i = g.insns[a]
            total += K.base(i.mnem, i.mode)
            nxt = a + i.size
            if i.mnem == "JSR" and nxt in self.folded[n]:
                a = nxt
            elif i.mnem in K.ENDS or i.mnem == "JSR" or i.mnem in L.BRANCHES \
                    or nxt in self.leaders[n] or nxt not in g.insns:
                return total
            else:
                a = nxt

    def stops(self, host: int | None, after=None) -> list[tuple[str, int]]:
        """The leaders a stop at `host` stands for (labels of empty lowerings share an address);
        with `after`, only those after it, the block's entry when the entry stops at once."""
        ls = self.labels_at.get(host, [])
        if after is not None:
            k = next(j for j, (n, a, _) in enumerate(ls) if (n, a) == after)
            ls = ls[k + 1:]
        return [(n, a) for n, a, d2 in ls
                if d2 or a in self.leaders[n] or a in self.prog.cfgs[n].stops]

    def stopped(self, host: int | None, pc: int, after=None) -> tuple[str, int] | None:
        """The leader at `host` the core's `pc` matches, or the first one."""
        ls = self.stops(host, after)
        return next((x for x in ls if x[1] == pc), ls[0] if ls else None)

    def owner(self, host: int) -> tuple[str, int]:
        """The guest instruction whose lowering holds a host address."""
        lo, hi = 0, len(self.starts)
        while lo < hi:
            mid = (lo + hi) // 2
            if self.starts[mid] < host:
                lo = mid + 1
            else:
                hi = mid
        n, a, _ = self.labels_at[self.starts[lo - 1]][-1]
        return n, a


class Runner:
    def __init__(self, pg: Program, rng: random.Random):
        self.pg, self.rng = pg, rng
        self.aim = None              # the stack-page pass's one aim (T10), else None
        c = self.c = M.Core()
        c.map(0, 0x100000)
        c.map(D.GUEST, 0x10000)
        c.map(D.CODE, 0x400000)
        c.write(D.CODE, pg.code)
        for n, a in pg.stub_at.items():
            c.write(a, b"\x4e\x75\x4e\x71")         # rts; nop
            c.stubs[a] = self.stub_fn(n)
        c.write(NATIVE_TOP, (D.NATIVE).to_bytes(4, "big"))
        self.leader_fn = self.at_leader
        for h in pg.stops_at:
            c.stubs[h] = self.leader_fn
        c.watch = (D.GUEST, D.GUEST + 0x10000)
        self.oracle = X.Oracle()
        self.counts = Counter()
        self.bad: list[str] = []
        self.entry = None
        self.entry_guest = None
        self.chip_bad: str | None = None
        self.timed: list[tuple[int, int, str]] = []

    def at_leader(self, core) -> bool:
        pc = core.r("pc")
        if pc == self.entry:
            self.entry = None           # the entry stops only on a second visit, or at once
            # when a later leader shares its address (the entry's lowering is empty)
            self.at_once = bool(self.pg.stops(pc, self.entry_guest))
            return self.at_once
        return True

    def stub_fn(self, name: str):
        def gread(core, a):
            return core.read(D.GUEST + (a & 0xFFFF), 1)[0]

        def gwrite(core, a, v):
            core.e.write(D.GUEST + (a & 0xFFFF), bytes([v & 0xFF]))

        def setb(core, reg, v):
            core.w(reg, (core.r(reg) & ~0xFF) | (v & 0xFF))

        if name in (chips.INDEXED_R, chips.POINTER_R):
            return lambda core: (setb(core, "d7", gread(core, core.r("d6"))), False)[1]
        if name in (chips.INDEXED_W, chips.POINTER_W):
            return lambda core: (gwrite(core, core.r("d6"), core.r("d7")), False)[1]
        if name == chips.INDEXED_WT:
            def wx_t(core):
                ret = int.from_bytes(core.read(core.r("a7"), 4), "big")
                self.timed.append((self.pg.owner(ret)[1],
                                   core.r("a5") - ((core.r("d6") >> 16) & 0xFFFF),
                                   "DLI writes timed"))
                gwrite(core, core.r("d6"), core.r("d7"))
                return False
            return wx_t
        if name == L.PM_STORE:
            return lambda core: D.pm_store_stub(core, self.pm_calls)
        if name == L.KEEP:
            return lambda core: D.keep_stub(core, self.keep_calls)
        if name in chips.all_entries():
            base = chips.untimed(name)
            rw = name.split("_", 2)[1]

            def access(core):
                ret = int.from_bytes(core.read(core.r("a7"), 4), "big")
                n, a = self.pg.owner(ret)
                i = self.pg.prog.cfgs[n].insns[a]
                try:
                    ok = chips.entry(i.operand, rw) == base
                except chips.ChipError:
                    ok = False
                if not ok:
                    self.chip_bad = f"{name} called from the lowering of ${a:04X} {i.text()}"
                    return True
                if name in K.TIMED or name != base:
                    self.timed.append((a, core.r("a5") - (core.r("d6") & 0xFFFF),
                                       "clock reads timed" if name == base else "DLI writes timed"))
                if rw == "r":
                    setb(core, "d7", gread(core, i.operand))
                else:
                    gwrite(core, i.operand, core.r("d7"))
                return False
            return access
        return lambda core: True        # T_EXIT, T_RET, T_NRET, stops, OS entries

    # -- one block ---------------------------------------------------------------------
    def state(self, n: str, a: int):
        rng = self.rng
        pg = self.pg
        mem = bytearray(pg.images[n].mem)
        s = rng.randrange(0x20, 0xE0)
        for k in range(0x100, 0x200):
            if k > 0x100 + s:
                mem[k] = rng.getrandbits(8)       # what the block may pull
        a_, x, y, p = (rng.getrandbits(8) for _ in range(4))
        pick = rng.random()
        if self.aim is not None:                  # the stack-page pass: one edge, exactly
            self.pm_pointers(n, a, mem, rng, (self.aim,), x, y, exact=True)
        elif pick < 0.33:                         # the block's pointer stores into PM (T9)
            self.pm_pointers(n, a, mem, rng, (0xA300, 0xA7FF, 0xA700, 0xA6FF, None), x, y,
                             patch_aims=(0xA2FF, 0xA300, 0xA5FF, 0xA600, 0xA7FF, 0xA800, None))
        elif pick < 0.5:                          # into the stack page and its edges (T10)
            self.pm_pointers(n, a, mem, rng, (0x00FF, 0x0100, 0x01FF, 0x0200, 0x0180), x, y,
                             exact=True)
        elif pick < 0.67:                         # into the keep set's bytes (T17 point 4)
            self.pm_pointers(n, a, mem, rng, tuple(f for f, _ in pg.prog.keep_ranges), x, y,
                             exact=True)
        targets = pg.dispatch_targets[n]
        if targets and rng.random() < 0.5:        # a depth-2 RTS that finds its table (T11)
            t = rng.choice(targets) - 1
            mem[0x101 + s], mem[0x102 + s] = t & 0xFF, t >> 8 & 0xFF
        p &= 0xCF
        ds = pg.prog.d[n][a]
        if ds in ({0}, {1}):
            p = p & ~0x08 | (0x08 if ds == {1} else 0)
        return mem, (a_, x, y, s, p)

    def pm_pointers(self, n: str, a: int, mem, rng, aims, x: int, y: int, exact: bool = False,
                    patch_aims=None) -> None:
        """Point indirect and patched stores at the checks' range edges (None: a random PM byte).
        An indexed aim subtracts the state's index, which is exact while the block keeps it.
        Half the non-exact indirect samples use the base as drawn, off by up to $FF."""
        g = self.pg.prog.cfgs[n]
        while a in g.insns:
            i = g.insns[a]
            patch = self.pg.prog.forms.operand.get((n, a))
            if i.mnem == "STA" and (i.mode in ("izy", "izx") or patch):
                t = rng.choice(patch_aims if patch and patch_aims else aims)
                if t is None:
                    t = rng.randrange(0xA300, 0xA800)
                if patch:
                    lo, hi = patch
                    t -= x if i.mode == "abx" else y if i.mode == "aby" else 0
                else:
                    if i.mode == "izy" and (exact or rng.random() < 0.5):
                        t -= y
                    lo = i.operand & 0xFF
                    hi = (lo + 1) & 0xFF
                mem[lo], mem[hi] = t & 0xFF, t >> 8 & 0xFF
            nxt = a + i.size
            if i.mnem in K.ENDS or i.mnem == "JSR" or i.mnem in L.BRANCHES \
                    or nxt in self.pg.leaders[n]:
                return
            a = nxt

    def enter(self, n: str, a: int, mem, st) -> None:
        c, rng = self.c, self.rng
        a_, x, y, s, p = st
        c.e.write(D.GUEST, bytes(mem))
        c.e.write(D.STATE, bytes([rng.getrandbits(7) + 1 if p & 0x40 else 0,
                                  0xFF if p & 0x08 else 0, 0xFF if p & 0x04 else 0]))
        c.e.write(D.DIRTY, bytes(0x2000))
        c.e.write(D.INTENA, b"\xc0\x00")
        self.pm_calls = []
        self.keep_calls = []
        c.w("d0", rng.getrandbits(24) << 8 | a_)
        c.w("d1", rng.getrandbits(16) << 16 | x)
        c.w("d2", rng.getrandbits(16) << 16 | y)
        c.w("d3", (0x80 if p & 0x80 else 0) | rng.getrandbits(7))
        c.w("d4", 0 if p & 0x02 else rng.randrange(1, 256))
        for r in ("d5", "d6", "d7", "a0", "a1", "a3", "a5"):
            c.w(r, rng.getrandbits(32) & ~1)
        c.w("a2", D.DLILOG)
        c.w("a4", D.GUEST + 0x101 + s)
        c.w("a6", D.A6)
        sent = self.pg.stub_at["T_NRET"].to_bytes(4, "big") * SENTINELS
        c.e.write(D.NATIVE - 4 * SENTINELS, sent)

    def run6502(self, n: str, a: int, mem, st):
        """Step the original; returns (why, regs, last instruction, code stop)."""
        pg = self.pg
        g = pg.prog.cfgs[n]
        o = self.oracle
        o.load(mem)
        a_, x, y, s, p = st
        r = X.Regs(a, a_, x, y, s, p)
        last = None
        self.ran = []
        self.log = []                   # the accesses a logged block's 68000 must log
        logged = pg.prog.logged[n]
        for k in range(STEPS):
            pc = r.pc
            if k:
                if pc >= image.RAM_END:
                    return "os", r, last
                if pc in g.stops:
                    return "stop site", r, last
                if pc in pg.leaders[n]:
                    return "leader", r, last
            if pc not in g.insns:
                return "untranslated", r, last
            i = g.insns[pc]
            now = ctypes.string_at(o.mem + pc, i.size)
            if now != bytes(mem[pc:pc + i.size]):
                ob = pg.prog.forms.operand.get((n, pc))
                if not ob or now[0] != mem[pc]:
                    # the random state made the block store into code it then runs, which the
                    # map shows never happens (T12): the 6502 runs other bytes
                    return "self-write", r, last
            if i.mnem == "BRK":
                return "brk", r, i
            ob = pg.prog.forms.operand.get((n, pc))
            if i.mnem in STORES and (i.mode in ("izy", "izx") or ob):
                om = o.memory()
                opnd = om[pc + 1] | om[pc + 2] << 8 if ob else i.operand
                sea = X.effective(om, i.mode, opnd, r.x, r.y)
                if sea is not None and 0x0100 <= sea <= 0x01FF:
                    return "stack store", r, i
            ea = sound = None
            if i.addr in logged and i.mode in MEMORY_MODES and i.mnem not in ("JMP", "JSR"):
                ea = X.effective(None, i.mode, i.operand, r.x, r.y)
                if chips.in_chips(ea):
                    e = emit.chip_entry(ea, "w") if i.mnem in STORES else None
                    if e in chips.DLI_SOUND:
                        sound = 0xD200 + chips.DLI_SOUND[e] - 0x20
                    ea = None
                elif i.mnem not in STORES:
                    self.log.append((ea, o.memory()[ea], 0))
            if o.step(r) != X.A8_OK:
                return "core", r, i
            if ea is not None and i.mnem in STORES + RMW:
                self.log.append((ea, o.memory()[ea], 0xFF))
            if sound is not None:
                form = pg.prog.dli_random.get((n, i.addr))
                if form is None:
                    self.log.append((sound, o.memory()[sound], 0xFF))
                else:
                    kind, src = form
                    m = 0 if src is None else src[1] if src[0] == "imm" else o.memory()[src[1]]
                    self.log.append((sound, m, kind))
            last = i
            self.ran.append((i.addr, (self.ran[-1][1] if self.ran else 0)
                             + K.base(i.mnem, i.mode)))
            chk = pg.prog.forms.opcode.get((n, i.addr))
            if chk and o.memory()[chk[0]] != chk[1]:
                return "code", r, i
            if i.addr in g.handoffs:
                return "handoff", r, i
            if i.mnem in ("RTS", "RTI"):
                return i.mnem.lower(), r, i
        return "steps", r, last

    def flags68(self) -> dict[str, int]:
        c = self.c
        stb = c.read(D.STATE, 3)
        return {"C": c.r("sr") >> 4 & 1, "N": c.r("d3") >> 7 & 1,
                "Z": int(c.r("d4") & 0xFF == 0), "V": int(stb[0] != 0), "D": int(stb[1] != 0),
                "I": int(stb[2] != 0)}

    def compare(self, name: str, r, flags, mem_too: bool = True) -> list[str]:
        c = self.c
        diffs = []
        a4 = c.r("a4") - (D.GUEST + 0x101)
        for nm, want, got in (("A", r.a, c.r("d0") & 0xFF), ("X", r.x, c.r("d1") & 0xFFFF),
                              ("Y", r.y, c.r("d2") & 0xFFFF), ("S", r.s, a4)):
            if want != got:
                diffs.append(f"{nm} core ${want:02X} 68000 ${got:02X}")
        mine = self.flags68()
        for f in sorted(set(flags) | {"D", "I"}) if flags is not None else ():
            if mine[f] != r.p >> FLAG_BIT[f] & 1:
                diffs.append(f"{f} core {r.p >> FLAG_BIT[f] & 1} 68000 {mine[f]}")
        if mem_too:
            om, gm = self.oracle.memory(), c.read(D.GUEST, 0x10000)
            if om != gm:
                bad = [k for k in range(0x10000) if om[k] != gm[k]]
                diffs.append("memory " + ", ".join(f"${k:04X} core ${om[k]:02X} 68000 "
                                                   f"${gm[k]:02X}" for k in bad[:4])
                             + (f" (+{len(bad) - 4})" if len(bad) > 4 else ""))
            dirty = c.read(D.DIRTY, 0x2000)
            for w in sorted(c.written):
                gaddr = w - D.GUEST
                if L.mark_range(gaddr, gaddr):
                    if not dirty[gaddr >> L.MARK_SHIFT]:
                        diffs.append(f"display byte ${gaddr:04X} written without its mark")
                        break
                    self.counts["display bytes marked"] += 1
            pm = D.pm_unchecked(c.written, self.pm_calls)
            diffs += pm[:1]
            self.counts["PM bytes checked"] += sum(1 for w in c.written
                                                   if L.pm_range(w - D.GUEST, w - D.GUEST))
            # T17 point 4: main code's stores into the keep set, each after an rt_keep of its byte
            if self.main_code:
                kr = self.pg.prog.keep_ranges
                diffs += D.keep_unchecked(c.written, self.keep_calls, kr)[:1]
                self.counts["kept bytes checked"] += sum(
                    1 for w in c.written if D.chips.meets(w - D.GUEST, w - D.GUEST, kr))
        return diffs

    def block(self, n: str, a: int) -> None:
        pg, c = self.pg, self.c
        prog = pg.prog
        mem, st = self.state(n, a)
        self.enter(n, a, mem, st)
        self.main_code = n == "game" and a not in prog.handler_code[n]
        entry = pg.host[(n, a)]
        self.entry, self.entry_guest, self.at_once = entry, (n, a), False
        self.chip_bad = None
        self.timed = []
        a5 = c.r("a5")
        fault = c.run(entry, 0xFFFFF0, sr=0x2700 | (0x10 if st[4] & 1 else 0)
                      | self.rng.getrandbits(4), sp=D.NATIVE - 4 * SENTINELS, count=20000)
        why, r, last = self.run6502(n, a, mem, st)
        name = f"{n} ${a:04X} ({'; '.join(f'{k}={v:02X}' for k, v in zip('AXYSP', st))})"
        self.counts["blocks"] += 1
        if why == "self-write":
            self.counts["random self-writes skipped"] += 1
            return
        if fault:
            return self.fail(f"{name}: {fault}")
        if self.chip_bad:
            return self.fail(f"{name}: {self.chip_bad}")
        at = c.reached
        stub = {v: k for k, v in pg.stub_at.items()}.get(at)
        lab = pg.stopped(at, r.pc, (n, a) if self.at_once else None)
        out = None
        if why in ("leader", "handoff") or (why in ("rts", "rti") and lab):
            if lab is None or lab[1] != r.pc:
                return self.fail(f"{name}: the core is at ${r.pc:04X} ({why}), the 68000 at "
                                 f"{stub or (lab and f'{lab[0]} ${lab[1]:04X}')}")
            tn = lab[0]
            out = "leader"
            live = prog.tracked(tn, r.pc)
            if last is not None and last.mnem == "JSR":
                # a callee's live-in is the union over its callers; this caller brings home the
                # flags live at its JSR
                live &= prog.tracked(n, last.addr)
            diffs = self.compare(name, r, live)
            if last is not None and last.mnem == "RTS" and last.addr in prog.st[n].dispatches:
                self.counts["dispatched"] += 1
            if not diffs and last is not None and last.mnem == "JSR" and last.addr not in \
                    prog.cfgs[n].os_calls:
                diffs = self.protocol(n, last)
        elif why == "rts" and stub == "T_NRET":
            sp = c.r("a4")
            lo, hi = c.read(sp - 2, 2)
            pc = (hi << 8 | lo) + 1 & 0xFFFF
            out = "native return"
            diffs = [] if pc == r.pc else [f"return to ${pc:04X}, core ${r.pc:04X}"]
            diffs += self.compare(name, r, prog.live[n].live_out(last.addr) & set(TRACKED))
        elif why == "rti" and stub == "T_NRET":
            out = "handler return"            # the delivery owns the frame, D and I
            diffs = self.compare(name, r, None)
        elif why == "rts" and stub == "rt_stop_dispatch":
            out = "dispatcher stop"
            ok = r.pc not in prog.p[n].dispatch.get(last.addr, ())
            diffs = [] if ok else [f"the dispatcher stopped on table target ${r.pc:04X}"]
        elif why == "os" and stub and stub.startswith("os_"):
            out = "os entry"
            want = pg.os_addr.get(stub)
            diffs = [] if want == r.pc else [f"{stub} for the core's ${r.pc:04X}"]
            diffs += self.compare(name, r, ())
        elif why == "stop site" and stub == "rt_stop_site":
            out = "stop site"
            diffs = [] if c.r("d7") & 0xFFFF == r.pc else [f"stop site ${c.r('d7') & 0xFFFF:04X}"]
        elif why == "code" and stub == "rt_stop_code":
            out = "code-write stop"
            diffs = []
        elif why == "brk" and stub == "rt_stop_brk":
            out = "brk stop"
            diffs = []
        elif why == "stack store" and stub == "rt_stop_stack":
            out = "stack-page stop"
            diffs = [] if c.r("d7") & 0xFFFF == last.addr else [
                f"stack-page stop at ${c.r('d7') & 0xFFFF:04X}, the store at ${last.addr:04X}"]
        else:
            return self.fail(f"{name}: core {why} at ${r.pc:04X}, 68000 at "
                             f"{stub or (lab and f'{lab[0]} ${lab[1]:04X}') or hex(at or 0)}")
        if not diffs and out not in ("code-write stop", "brk stop", "stack-page stop"):
            diffs = self.clock(n, a, (c.r("a5") - a5) & 0xFFFFFFFF, a5, last)
        if not diffs:
            diffs = self.dli_log()
        self.counts[out] += 1
        if diffs:
            self.fail(f"{name} -> {out}: " + "; ".join(diffs))

    def dli_log(self) -> list[str]:
        """T17 point 5: the log a2 holds against the 6502's accesses (run6502)."""
        c = self.c
        end = c.r("a2")
        if end < D.DLILOG or (end - D.DLILOG) % 6 or end - D.DLILOG > 6 * 64:
            return [f"a2 at ${end:X}, not in the log at ${D.DLILOG:X}"]
        raw = c.read(D.DLILOG, end - D.DLILOG)
        got = [(int.from_bytes(raw[k:k + 4], "big") - D.GUEST, raw[k + 4], raw[k + 5])
               for k in range(0, len(raw), 6)]
        if got != self.log:
            k = next((k for k, (g, w) in enumerate(zip(got, self.log)) if g != w),
                     min(len(got), len(self.log)))
            show = lambda e: f"${e[0] & 0xFFFFFFFF:04X}={e[1]:02X}{'w' if e[2] else 'r'}" if e \
                else "none"
            return [f"the DLI log's entry {k}: 68000 "
                    f"{show(got[k] if k < len(got) else None)}, core "
                    f"{show(self.log[k] if k < len(self.log) else None)} "
                    f"({len(got)} entries, core {len(self.log)})"]
        self.counts["DLI log entries checked"] += len(got)
        return []

    def clock(self, n: str, a: int, delta: int, a5: int, last) -> list[str]:
        """The guest clock over the block (T16): see the module's docstring."""
        pg = self.pg
        if a in pg.vbi_code[n]:
            self.counts["clock: VBI handler blocks"] += 1
            return [] if delta == 0 else [f"a5 moved by {delta} in handler code"]
        pre = pg.run_cycles(n, a) if a in pg.folded[n] else 0
        ran = self.ran[-1][1] if self.ran else 0
        after = 0
        if last is not None and last.mnem == "JSR" and last.addr + 3 in pg.folded[n]:
            after = pg.run_cycles(n, last.addr + 3)
        want = (ran + after - pre) & 0xFFFFFFFF
        diffs = [] if delta == want else [
            f"a5 moved by {delta}, the 6502 ran {ran} cycles (+{after} folded after, -{pre} "
            f"counted before)"]
        cum = dict(self.ran)
        for at, t, what in self.timed:
            got = (t - a5) & 0xFFFFFFFF
            exp = (cum.get(at, -1) - pre) & 0xFFFFFFFF
            if got != exp:
                diffs.append(f"a clock read at ${at:04X} at {got}, the 6502 at {exp}")
            else:
                self.counts[what] += 1
        self.counts["clock: blocks counted"] += 1
        return diffs

    def protocol(self, n: str, jsr) -> list[str]:
        """Return through the native frame the jsr pushed (T10)."""
        c, pg = self.c, self.pg
        a7 = c.r("a7")
        nat = int.from_bytes(c.read(a7, 4), "big")
        diffs = []
        c.w("d7", self.rng.getrandbits(32))
        c.w("d6", self.rng.getrandbits(32))
        self.entry = None
        sr = c.r("sr")
        fault = c.run(nat, 0xFFFFF0, sr=sr, sp=a7 + 4, count=200)
        at = c.reached
        stub = {v: k for k, v in pg.stub_at.items()}.get(at)
        lab = pg.stopped(at, jsr.addr + 3)
        if fault:
            diffs.append(f"return: {fault}")
        elif lab is None or lab[:2] != (n, jsr.addr + 3):
            diffs.append(f"the return reached {stub or lab}")
        else:
            self.counts["returns resumed"] += 1
        return diffs

    def fail(self, text: str) -> None:
        self.counts["bad"] += 1
        if len(self.bad) < 30:
            self.bad.append(text)


def first_izy_exact(pg: Program, n: str, a: int) -> bool:
    """The block's straight line reaches a STA (zp),Y before anything changes Y, so that
    pm_pointers' exact aim is the store's address."""
    g = pg.prog.cfgs[n]
    while a in g.insns:
        i = g.insns[a]
        if i.mnem == "STA" and i.mode == "izy":
            return True
        if i.mnem in ("INY", "DEY", "LDY", "TAY") or i.mnem in STORES \
                or i.mnem in K.ENDS or i.mnem == "JSR" or i.mnem in L.BRANCHES:
            return False
        a += i.size
        if a in pg.leaders[n]:
            return False
    return False


def handler_bounds(pg: Program, rng: random.Random, counts: Counter) -> list[str]:
    """T17 point 5: each cacheable DLI handler run whole on the host 6502 core (the module's
    docstring); the findings."""
    n = "game"
    g, prog = pg.prog.cfgs[n], pg.prog
    o = X.Oracle()
    bad = []
    for h, bound in sorted(prog.dli_log[n].items()):
        if not bound:
            continue
        code = flow.closure(prog.p[n], [h])
        insn_bytes = {a + k for a in code for k in range(g.insns[a].size)}
        reads = set()                       # the bytes its code may read
        for a in code:
            i = g.insns[a]
            if i.mode in MEMORY_MODES and i.mnem not in ("JMP", "JSR"):
                lo = 0 if i.mode in ("zpx", "zpy") else i.operand
                hi = 0xFF if i.mode in ("zpx", "zpy") else \
                    i.operand + (0xFF if i.mode in ("abx", "aby") else 0)
                reads |= {x for x in range(lo, min(hi, 0xFFFF) + 1)
                          if not chips.in_chips(x) and x not in insn_bytes}
        most = 0
        for _ in range(HANDLER_RUNS):
            mem = bytearray(pg.images[n].mem)
            for x in reads:
                mem[x] = rng.randrange(5) if rng.random() < 0.5 else rng.getrandbits(8)
            o.load(mem)
            a_, x_, y_, p_ = (rng.getrandbits(8) for _ in range(4))
            r = X.Regs(h, a_, x_, y_, rng.randrange(0x40, 0xF0), p_)
            logged, why = 0, None
            for _ in range(HANDLER_STEPS):
                if r.pc not in code:
                    why = f"left its code at ${r.pc:04X}"
                    break
                i = g.insns[r.pc]
                if i.mode in MEMORY_MODES and i.mnem not in ("JMP", "JSR"):
                    ea = X.effective(None, i.mode, i.operand, r.x, r.y)
                    if chips.in_chips(ea):
                        const = i.mode in ("abs", "zp")
                        e = emit.chip_entry(ea, "w" if i.mnem in STORES else "r")
                        if i.mnem in STORES and const and e in chips.DLI_SOUND:
                            logged += 1
                        elif i.mnem == "LDA" and const and e == chips.RANDOM:
                            pass
                        elif i.mnem not in STORES or e not in chips.DLI_TIMED or \
                                (i.mode in ("abx", "aby") and e == "antic_w_wsync"):
                            why = f"${i.addr:04X} {i.text()} at ${ea:04X}: not a DLI_TIMED or " \
                                f"DLI_SOUND store or a RANDOM read"
                            break
                    else:
                        logged += (i.mnem not in STORES) + (i.mnem in STORES + RMW)
                if o.step(r) != X.A8_OK:
                    why = f"the core stopped at ${i.addr:04X}"
                    break
                if i.mnem == "RTI":
                    break
            else:
                why = f"no RTI in {HANDLER_STEPS} instructions"
            if why is None and logged > bound:
                why = f"{logged} accesses logged, past its bound {bound}"
            if why:
                bad.append(f"the DLI handler ${h:04X}: {why}")
                break
            most = max(most, logged)
            counts["DLI handler runs"] += 1
        else:
            if most != bound:
                bad.append(f"the DLI handler ${h:04X}: at most {most} accesses logged in "
                           f"{HANDLER_RUNS} runs, its bound {bound}")
            else:
                counts["DLI handler bounds reached"] += 1
            print(f"blocks: the DLI handler ${h:04X}: bound {bound}, at most {most} accesses "
                  f"logged in {HANDLER_RUNS} runs")
    return bad


def poke_handlers(pg: Program, rng: random.Random, counts: Counter) -> list[str]:
    """The store stream, latch and guest stores versus the original handler on the 6502 core."""
    c, o = M.Core(), X.Oracle()
    for address, size in ((0, 0x100000), (D.GUEST, 0x10000), (D.CODE, 0x400000)):
        c.map(address, size)
    c.write(D.CODE, pg.code)
    end, stack = D.NATIVE, D.NATIVE - 4
    c.write(stack, end.to_bytes(4, "big") + b"\x4e\x71")
    c.stubs[end] = lambda _c: True
    stop = pg.stub_at["rt_dli_read_stop"]
    c.write(stop, b"\x4e\x71")
    c.stubs[stop] = lambda _c: True
    random_byte = 0xA6
    random_addr = 0xD20A

    def random_read(core):
        core.w("d7", (core.r("d7") & ~0xFF) | random_byte)
        return False

    def sound_write(reg):
        def write(core):
            core.write(POKE_LATCH + reg, bytes((core.r("d7") & 0xFF,)))
            return False
        return write

    for name, stub in {chips.RANDOM: random_read,
                       **{e: sound_write(reg) for e, reg in chips.DLI_SOUND.items()}}.items():
        addr = pg.stub_at[name]
        c.write(addr, b"\x4e\x75")
        c.stubs[addr] = stub
    g = pg.prog.cfgs["game"]
    initial = pg.images["game"].mem
    for h, entry in sorted(pg.poke_at.items()):
        code = flow.closure(pg.prog.p["game"], [h])
        instruction_bytes = {a + j for a in code for j in range(g.insns[a].size)}
        for case in range(64):
            mem = bytearray(initial)
            for a in pg.prog.dli_reads - instruction_bytes:
                mem[a] = rng.getrandbits(8)
            mem[random_addr] = random_byte
            # Include each small counter value to cover every title branch, plus high bytes.
            mem[0x02A8] = case if case < 32 else rng.getrandbits(8)
            o.load(mem)
            r = X.Regs(h, 0, 0, 0, 0xEF, 0xA6)
            expected = bytearray()
            latch = bytearray(0x50)
            timed = set()
            cycle = 0
            expected_pc = end
            for _ in range(HANDLER_STEPS):
                i = g.insns.get(r.pc)
                if r.pc not in code or i is None:
                    return [f"Copper generator ${h:04X}: the 6502 left its code at ${r.pc:04X}"]
                length = K.base(i.mnem, i.mode)
                cycle += length
                if i.mode in MEMORY_MODES and i.mnem != "JMP":
                    ea = X.effective(None, i.mode, i.operand, r.x, r.y)
                    if i.mnem not in STORES and not chips.in_chips(ea) and ea not in pg.prog.dli_reads:
                        expected_pc = stop
                        break
                    if i.mnem in STORES and chips.in_chips(ea):
                        e = emit.chip_entry(ea, "w")
                        byte = getattr(r, i.mnem[-1].lower())
                        timed.add(ea)
                        if e in chips.DLI_SOUND:
                            latch[chips.DLI_SOUND[e]] = byte
                        else:
                            reg = (ea & 31) if ea >> 8 == 0xD0 else (ea & 15) | 0x40
                            expected += struct.pack(">HBB", cycle | 0x8000, byte,
                                                    reg | (0x80 if length == 5 else 0))
                            if reg != 0x4A:
                                latch[reg] = byte
                if o.step(r) != X.A8_OK:
                    return [f"Copper generator ${h:04X}: 6502 fault at ${i.addr:04X}"]
                if i.mnem == "RTI":
                    break
            else:
                return [f"Copper generator ${h:04X}: the 6502 never reached RTI"]
            wanted_mem = bytearray(o.memory())
            for ea in timed:
                wanted_mem[ea] = mem[ea]       # the target writes the separate chip latch
            at = POKE_LATCH - D.GUEST
            wanted_mem[at:at + len(latch)] = latch
            c.write(D.GUEST, bytes(mem))
            c.write(D.STATE, bytes([0, 0, 0xFF]))
            c.write(POKE_LATCH, bytes(0x50))
            c.write(D.DLILOG, bytes(128))
            for reg, v in (("d0", 0), ("d1", 0), ("d2", 0), ("d3", 0x9F), ("d4", 0),
                           ("d5", 0), ("a2", D.DLILOG), ("a4", D.GUEST + 0x101 + 0xEF),
                           ("a5", 0), ("a6", D.A6)):
                c.w(reg, v)
            fault = c.run(entry, 0xFFFFF0, sr=0x2000, sp=stack, count=20000)
            want_regs = (r.a, r.x, r.y, r.s)
            got_regs = (*(c.r(reg) & 255 for reg in ("d0", "d1", "d2")),
                        c.r("a4") - D.GUEST - 0x101)
            if fault or c.r("pc") != expected_pc:
                exit_name = "indexed read stop" if expected_pc == stop else "RTI"
                return [f"Copper generator ${h:04X} case {case}: {fault or f'no {exit_name}'}"]
            if c.r("a2") != D.DLILOG + len(expected) or c.read(D.DLILOG, len(expected)) != expected:
                return [f"Copper generator ${h:04X} case {case}: timed store stream differs"]
            if (c.read(POKE_LATCH, 0x50) != latch or c.read(D.GUEST, 0x10000) != wanted_mem or
                    got_regs != want_regs):
                return [f"Copper generator ${h:04X} case {case}: registers, latch or memory differ"]
            counts["Copper generator runs"] += 1
            if expected_pc == stop:
                counts["Copper generator read stops"] += 1
    return []


def blocks(pg: Program, survey: Path) -> list[tuple[str, int]]:
    tr = tmap.Traces(survey)
    out = []
    for n in image.IMAGES:
        ex = set(tr.exec.get(image.PHASE[n], {}))
        out += [(n, a) for a in sorted(pg.leaders[n] & ex) if (n, a) in pg.host]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capdir", type=Path)
    ap.add_argument("survey", type=Path)
    ap.add_argument("--per", type=int, default=3, help="random states per leader")
    ap.add_argument("--limit", type=int, default=0, help="at most this many leaders")
    ap.add_argument("--seed", type=int, default=6502)
    ap.add_argument("--tmp", type=Path, default=REPO / "tmp/m68k-blocks")
    a = ap.parse_args(argv)
    bad = M.verify_tools()
    if bad:
        print("\n".join(f"blocks: FAIL {b}" for b in bad))
        return 1
    a.tmp.mkdir(parents=True, exist_ok=True)
    pg = Program(a.capdir, a.tmp, poke=True)
    todo = blocks(pg, a.survey)
    if a.limit:
        # a sample, and every block of the cacheable DLI handlers' code (T17 point 5)
        logged = [x for x in todo if x[1] in pg.prog.logged[x[0]]]
        todo = todo[::max(1, len(todo) // a.limit)]
        todo += [x for x in logged if x not in todo]
    run = Runner(pg, random.Random(a.seed))
    for n, addr in todo:
        for _ in range(a.per):
            run.block(n, addr)
    # the depth-2 RTS sites (T10, T11): their blocks again, half of them finding their table
    focus = sorted({(n, max(x for x in pg.leaders[n] if x <= s))
                    for n in image.IMAGES for s in pg.prog.st[n].dispatches})
    for n, addr in focus:
        for _ in range(DISPATCH_RUNS):
            run.block(n, addr)
    # the stack page's edges (T10): every block whose first pointer store comes before any
    # change of Y, its pointer aimed at each edge exactly
    edge = [(n, x) for n, x in todo if first_izy_exact(pg, n, x)]
    for t in STACK_EDGES:
        run.aim = t
        for n, addr in edge:
            for _ in range(STACK_RUNS):
                run.block(n, addr)
    run.aim = None
    found = handler_bounds(pg, random.Random(a.seed + 1), run.counts)
    found += poke_handlers(pg, random.Random(a.seed + 2), run.counts)
    run.bad += found
    run.counts["bad"] += len(found)
    for b in run.bad:
        print("MISMATCH " + b)
    k = run.counts
    print(f"blocks: {k['Copper generator runs']} Copper generator runs against the 6502, "
          f"{k['Copper generator read stops']} indexed read stops")
    print(f"blocks: {len(todo)} executed leaders x {a.per} and {len(focus)} depth-2 RTS blocks x "
          f"{DISPATCH_RUNS} and {len(edge)} pointer-store blocks x {len(STACK_EDGES)} stack-page "
          f"edges x {STACK_RUNS}: {k['blocks']} blocks, {k['bad']} mismatches")
    print("blocks: ended at " + ", ".join(f"{x} {k[x]}" for x in (
        "leader", "native return", "handler return", "dispatcher stop", "os entry",
        "stop site", "code-write stop", "brk stop", "stack-page stop") if k[x]))
    print(f"blocks: {k['dispatched']} depth-2 returns dispatched through their table; "
          f"{k['random self-writes skipped']} random self-writes skipped")
    print(f"blocks: guest clock: {k['clock: blocks counted']} main blocks counted, "
          f"{k['clock: VBI handler blocks']} VBI handler blocks, {k['clock reads timed']} clock "
          f"reads and {k['DLI writes timed']} DLI writes timed")
    print(f"blocks: return protocol: {k['returns resumed']} resumed; "
          f"{k['stack-page stop']} stack-page stores stopped; "
          f"{k['display bytes marked']} display bytes marked, {k['PM bytes checked']} PM bytes "
          f"with rt_pm_store first; {k['kept bytes checked']} kept bytes with rt_keep first; "
          f"{k['DLI log entries checked']} DLI log entries checked; "
          f"{k['DLI handler runs']} DLI handler runs, {k['DLI handler bounds reached']} bounds "
          f"reached")
    need = ("leader", "native return", "os entry", "returns resumed", "stack-page stop",
            "dispatched", "dispatcher stop", "clock: blocks counted",
            "clock: VBI handler blocks", "clock reads timed", "DLI writes timed", "PM bytes checked",
            "kept bytes checked",
            "DLI log entries checked", "DLI handler runs", "DLI handler bounds reached",
            "Copper generator runs", "Copper generator read stops")
    missing = [x for x in need if not k[x]]
    ok = k["blocks"] and not k["bad"] and not missing
    if missing:
        print(f"blocks: FAIL no {', '.join(missing)}")
    print(f"blocks: {'clean' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
