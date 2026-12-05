#!/usr/bin/env python3
"""The 68000 lowering against the host 6502 core (`make test-m68k`, docs/translator-design.md
"Tests"): the original bytes on the core, the generated 68000 code on the host 68000 core
(tests/m68k_core.py: odd addresses, 68000 instructions only, exceptions).

Corpora (deterministic seeds; the states and cases of tests/m6502_diff.py):
  forms     every opcode, random states and operands; a share with a random subset of the flags
            live after it, ADC and SBC with D tested at run time, and half the memory shifts
            lowered masked (T13: INTENA's master bit cleared around them, $C000 after)
  boundary  every opcode under each boundary variant of its mode
  bcd       decimal ADC #imm and SBC #imm over every A, operand and carry, with D static and
            tested at run time
  blocks    straight-line runs of 2..8 instructions of the images, lowered in sequence in test
            mode (the flags flow between them), random states; half of them with their
            memory shifts masked

Each case is lowered in test mode (translator/lower.py): every transfer leaves through a stub
with the live flags in their homes. The two sides share only the case's bytes and state; the
68000 side never sees the core's results or the IR.

Guest memory is the case's 64 KB at GUEST (a6 = GUEST + $8000); the guest registers enter with
random bits where the contract leaves them undefined (A's bits 8-31, X's and Y's bits 16-31,
the carriers' other bits, the CCR's N, Z, V and C). The runtime entries run as stubs with plain
RAM semantics, as the core's memory is plain RAM; an inline register's byte (T8, chips.INLINE)
is the register's guest address, the same model.

Compared: A, X, Y (and that X's and Y's bits 8-15 are 0), S, the PC, the flags live after the
case (D and I always), all 64 KB of memory. Checked on the 68000 side alone: every guest byte
the generated code wrote in a display range (T9) has its dirty mark.

Refused cases: the lowering fails generation on what the contracts rule out: a base above $FF00
(T5), a store into ROM or a chip read-modify-write (T8), a chip-page address that is no
register, a fixed or indexed store that can reach the stack page (T10). A refusal of another
kind fails; refusals are counted. A store through a pointer into the stack page must end at
rt_stop_stack with the store's address in d7.w (T10). The boundary corpus's 16-bit
index wraps must be refused (T5). A stack wrap (T4: S stays in page one) must leave a4 outside
page one, which the host monitor stops on; it counts as caught.
"""

from __future__ import annotations

import argparse
import hashlib
import random
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
import m68k_core as M  # noqa: E402
import m6502_diff as X  # noqa: E402
from translator import chips, image, smc  # noqa: E402
from translator import lower as L  # noqa: E402
from translator.decode import BRANCHES, ENDS, OPCODES, SIZE, decode  # noqa: E402
from translator.flags import TRACKED, Mover, State, effects  # noqa: E402
from translator.ir import FLAG_BIT  # noqa: E402
from translator.support import TEXT as SUPPORT  # noqa: E402

GUEST = 0x100000                 # host address of guest $0000
A6 = GUEST + 0x8000
STATE = 0x0F0000                 # G_V, G_D, G_I, then rt_dirty
G = {"G_V": STATE, "G_D": STATE + 1, "G_I": STATE + 2}
DIRTY = STATE + 0x100
INTENA = STATE + 0x80            # rt_intena (T13's masked shifts): a word the case checks
NATIVE = 0x0E8000                # native stack top
DLILOG = 0x0F8000                # a2: a cacheable DLI handler's access log (T17 point 5)
STUB = 0x0D0000
CODE = 0x200000
BATCH = 800
REFUSALS = ("an indexed base above $FF00 (T5)", "a store into ROM (T8)",
            "a chip read-modify-write", "meets the chips or ROM (T8)", "is no chip register",
            "register (T8)", "a read-modify-write of the chips", "the stack page (T10)")
FLAGS6 = ("N", "V", "D", "I", "Z", "C")


def stub_names() -> list[str]:
    return (["T_EXIT", "T_RET", chips.INDEXED_R, chips.INDEXED_W, chips.POINTER_R,
             chips.POINTER_W, "rt_native_top", L.PM_STORE, L.KEEP, chips.INDEXED_WT]
            + list(L.STOPS)
            + chips.all_entries())


def pm_store_stub(core, calls: list) -> bool:
    """rt_pm_store (T9): the address in d6.w, and whether the code had written it already."""
    a = core.r("d6") & 0xFFFF
    calls.append((a, GUEST + a in core.written))
    return False


def pm_unchecked(written, calls) -> list[str]:
    """PM bytes written without an rt_pm_store of their address before the first store."""
    before = {a for a, late in calls if not late}
    return [f"PM byte ${w - GUEST:04X} written without rt_pm_store before it"
            for w in sorted(written) if L.pm_range(w - GUEST, w - GUEST) and w - GUEST not in before]


def keep_stub(core, calls: list) -> bool:
    """rt_keep (T17 point 4): the store's host address in a1, and whether the code had written
    its byte already."""
    a = (core.r("a1") - GUEST) & 0xFFFF
    calls.append((a, GUEST + a in core.written))
    return False


def keep_unchecked(written, calls, ranges) -> list[str]:
    """Bytes of the keep set (ranges) written without an rt_keep of their address before the
    first store."""
    before = {a for a, late in calls if not late}
    return [f"kept byte ${w - GUEST:04X} written without rt_keep before it"
            for w in sorted(written) if chips.meets(w - GUEST, w - GUEST, ranges)
            and w - GUEST not in before]


STUBS = {n: STUB + 4 * k for k, n in enumerate(stub_names())}


def prelude() -> list[str]:
    out = [f"{n}\tequ\t${a:x}" for n, a in STUBS.items()]
    out += [f"{n}\tequ\t${a:x}" for n, a in G.items()]
    out.append(f"rt_dirty\tequ\t${DIRTY:x}")
    out.append(f"{L.INTENA}\tequ\t${INTENA:x}")
    out += inline_equs()
    return out


def inline_equs() -> list[str]:
    """The inline registers' bytes (T8, chips.INLINE) at their guest addresses: the registers'
    plain-RAM model, as the stubs give the entries; and rt_chip_latch where POKEY's latch bytes
    (chips.DLI_SOUND's indexes, $20 on) fall on its registers' (a cacheable DLI handler logs its
    sound stores as stores to the latch: T17 point 5)."""
    return [f"{n}\tequ\t${GUEST + a:x}" for n, a in chips.inline_at().items()] + \
        [f"rt_chip_latch\tequ\t${GUEST + 0xD200 - 0x20:x}"]


def ends(lw: L.Lowered, live, nxt: int) -> list[str]:
    """The fall-through exit of a test case: the live flags home, the next PC to T_EXIT."""
    st = lw.fs.copy()
    lines: list[str] = []
    Mover(st, lambda ln: (lines.append("\t" + ln), st.apply(effects("\t" + ln)))).canonical(live)
    return lines + [f"\tmove.w\t#${nxt:x},d7", "\tjmp\tT_EXIT"]


def block_lives(insns, live_end=frozenset(TRACKED)) -> list[frozenset]:
    """Tracked flags live after each instruction of a straight-line run."""
    out = [frozenset()] * len(insns)
    live = frozenset(live_end)
    for k in range(len(insns) - 1, -1, -1):
        out[k] = live
        i = insns[k]
        live = (live - L.writes(i)) | L.reads(i)
        if i.mnem in ("PHP", "BRK"):
            live |= set(TRACKED)
    return out


def static_d(insns, d0: int) -> list[int | None]:
    out, d = [], d0
    for i in insns:
        out.append(d)
        if i.mnem == "SED":
            d = 1
        elif i.mnem == "CLD":
            d = 0
        elif i.mnem in ("PLP", "RTI"):
            d = None
    return out


class Case68:
    """One case: the guest instructions and their lowering, ready to run."""

    def __init__(self, tag, insns, lives, ds, state, mem, live_end, variant, forms=None,
                 atomic=False):
        self.atomic = atomic                # T13: memory shifts lowered masked
        self.tag, self.insns, self.lives, self.ds = tag, insns, lives, ds
        self.state, self.mem, self.live_end, self.variant = state, mem, live_end, variant
        self.lines: list[str] = []
        self.stats = Counter()
        self.starts: list[int] = []         # host address of each instruction's lowering
        self.forms = forms                  # smc.Forms of the image a block comes from

    def lower(self) -> None:
        fs = State.canonical(TRACKED)
        out, cold = [f"{self.tag}:"], []
        for k, i in enumerate(self.insns):
            ctx = L.Ctx(label=f"{self.tag}_{k}", live=self.lives[k], d=self.ds[k])
            if self.forms is not None:          # T12, as in program mode
                ctx.operand_bytes = self.forms.operand.get((self.variant, i.addr))
                ctx.opcode_check = self.forms.opcode.get((self.variant, i.addr))
            ctx.atomic = self.atomic and i.mnem in ("ASL", "LSR", "ROL", "ROR") \
                and i.mode != "acc"
            lw = L.lower(i, ctx, fs)
            out.append(f"{self.tag}_{k}:")
            out += lw.out
            cold += lw.cold
            self.stats.update(lw.stats)
            if not lw.falls:
                break
            fs = lw.fs
            if k == len(self.insns) - 1:
                out += ends(lw, self.lives[k], (i.addr + i.size) & 0xFFFF)
        self.lines = out + cold


class Runner:
    def __init__(self, tmp: Path, rng: random.Random):
        self.tmp = tmp
        self.rng = rng
        self.c = M.Core()
        c = self.c
        c.map(0, 0x100000)
        c.map(GUEST, 0x10000)
        c.map(CODE, 0x400000)
        c.write(STUB, b"\x4e\x75" * (2 * len(STUBS)))
        for n, a in STUBS.items():
            c.write(a, b"\x4e\x75\x4e\x71")         # rts; nop
        self.pending: list[Case68] = []
        self.counts = Counter()
        self.bad: list[str] = []
        self.oracle = X.Oracle()
        names = {a: n for n, a in STUBS.items()}
        for a, n in names.items():
            c.stubs[a] = self.stub_fn(n)
        c.watch = (GUEST, GUEST + 0x10000)

    # -- the runtime stubs: plain RAM, as the 6502 core's memory -----------------------
    def stub_fn(self, name: str):
        def gread(core, a):
            return core.read(GUEST + (a & 0xFFFF), 1)[0]

        def gwrite(core, a, v):
            core.e.write(GUEST + (a & 0xFFFF), bytes([v & 0xFF]))

        def setb(core, reg, v):
            core.w(reg, (core.r(reg) & ~0xFF) | (v & 0xFF))

        if name in ("T_EXIT", "T_RET") or name.startswith("rt_stop") or name == "rt_native_top":
            return lambda core: True
        if name == L.PM_STORE:
            return lambda core: pm_store_stub(core, self.pm_calls)
        if name == L.KEEP:
            return lambda core: False
        if name in (chips.INDEXED_R, chips.POINTER_R):
            return lambda core: (setb(core, "d7", gread(core, core.r("d6"))), False)[1]
        if name in (chips.INDEXED_W, chips.POINTER_W, chips.INDEXED_WT):
            return lambda core: (gwrite(core, core.r("d6"), core.r("d7")), False)[1]
        chip, rw, reg = chips.untimed(name).split("_", 2)
        addrs = [b for b, (w, r) in chips.NAMES.items()
                 if (w if rw == "w" else r).lower() == reg and chips.CHIP[b >> 8][0] == chip]
        assert len(addrs) == 1, name
        base = addrs[0]

        def access(core):
            a = self.chip_operand(core)
            if rw == "r":
                setb(core, "d7", gread(core, a))
            else:
                gwrite(core, a, core.r("d7"))
            return False
        return access

    def assemble(self, cases: list[Case68]) -> bytes:
        src = prelude() + [f"\torg\t${CODE:x}", "entries:"]
        src += [f"\tdc.l\t{c.tag}_{k}" for c in cases for k in range(len(c.insns))]
        for c in cases:
            src += c.lines
        src.append(SUPPORT)
        text = "\n".join(src) + "\n"
        key = hashlib.sha256(text.encode()).hexdigest()[:16]
        out = self.tmp / f"batch-{key}.bin"
        if out.exists():
            return out.read_bytes()
        return M.assemble(text, out)

    def flush(self) -> None:
        cases, self.pending = self.pending, []
        if not cases:
            return
        code = self.assemble(cases)
        self.c.write(CODE, code)
        k = 0
        for case in cases:
            case.starts = [int.from_bytes(code[4 * j:4 * j + 4], "big")
                           for j in range(k, k + len(case.insns))]
            k += len(case.insns)
            self.case = case
            self.run(case, case.starts[0])

    def chip_operand(self, core) -> int:
        """The guest address of the constant chip access the stub serves: the instruction
        whose lowering holds the jsr's return address."""
        ret = int.from_bytes(core.read(core.r("a7"), 4), "big")
        case = self.case
        k = max(j for j, s in enumerate(case.starts) if s < ret)
        return case.insns[k].operand

    def add(self, case: Case68) -> None:
        self.pending.append(case)
        if len(self.pending) >= BATCH:
            self.flush()

    # -- one case ----------------------------------------------------------------------
    def run(self, case: Case68, entry: int) -> None:
        corpus = case.tag.split("_")[0]
        self.counts[corpus] += 1
        self.counts[f"{corpus}:insns"] += len(case.insns)
        a, x, y, s, p = case.state
        rng = self.rng
        c = self.c
        c.e.write(GUEST, bytes(case.mem))
        c.e.write(STATE, bytes([rng.getrandbits(7) + 1 if p & 0x40 else 0,
                                0xFF if p & 0x08 else 0, 0xFF if p & 0x04 else 0]))
        c.e.write(DIRTY, bytes(0x2000))
        c.e.write(INTENA, b"\x12\x34")
        self.pm_calls = []
        c.w("d0", rng.getrandbits(24) << 8 | a)
        c.w("d1", rng.getrandbits(16) << 16 | x)
        c.w("d2", rng.getrandbits(16) << 16 | y)
        c.w("d3", (0x80 if p & 0x80 else 0) | rng.getrandbits(7))
        c.w("d4", 0 if p & 0x02 else rng.randrange(1, 256))
        for r in ("d5", "d6", "d7", "a0", "a1", "a2", "a3", "a5"):
            c.w(r, rng.getrandbits(32) & ~1)
        c.w("a4", GUEST + 0x101 + s)
        c.w("a6", A6)
        sr = 0x2700 | (0x10 if p & 0x01 else 0) | rng.getrandbits(4)
        fault = c.run(entry, 0xFFFFF0, sr=sr, sp=NATIVE, count=4000)
        name = f"{case.tag} [{'; '.join(i.text() for i in case.insns)}] ({case.variant}; " \
               f"A={a:02X} X={x:02X} Y={y:02X} S={s:02X} P={p:02X})"
        if fault:
            self.fail(corpus, f"{name}: {fault}")
            return
        at = {v: k for k, v in STUBS.items()}.get(c.reached)
        a4 = c.r("a4") - (GUEST + 0x101)
        # the 6502 side; a writer of an opcode (T12) that writes another value must stop there
        o = self.oracle
        o.load(case.mem)
        r = X.Regs(case.insns[0].addr, a, x, y, s, p)
        code_stop = False
        stack_store = None
        for i in case.insns:
            if i.mnem in ("STA", "STX", "STY"):
                ob = case.forms.operand.get((case.variant, i.addr)) if case.forms else None
                if i.mode in ("izy", "izx") or ob:
                    om = o.memory()
                    opnd = om[i.addr + 1] | om[i.addr + 2] << 8 if ob else i.operand
                    sea = X.effective(om, i.mode, opnd, r.x, r.y)
                    if sea is not None and 0x0100 <= sea <= 0x01FF:
                        stack_store = i
                        break
            st = o.step(r)
            if st != X.A8_OK:
                self.fail(corpus, f"{name}: the 6502 core returned {st}")
                return
            chk = case.forms.opcode.get((case.variant, i.addr)) if case.forms else None
            if chk and o.memory()[chk[0]] != chk[1]:
                code_stop = True
                break
        om = o.memory()
        if not code_stop and corpus == "blocks" and any(om[(i.addr + k) & 0xFFFF] != case.mem[(i.addr + k) & 0xFFFF]
                                      for i in case.insns for k in range(i.size)):
            # the random state made the block store into its own code, which the map shows
            # never happens (T12): the 6502 then runs other bytes
            self.counts[f"{corpus}:self-write skipped"] += 1
            return
        if stack_store or at == "rt_stop_stack":
            if stack_store and at == "rt_stop_stack" and c.r("d7") & 0xFFFF == stack_store.addr:
                self.counts[f"{corpus}:stack-page stops"] += 1
            else:
                self.fail(corpus, f"{name}: stack-page stop expected at "
                          f"{stack_store and hex(stack_store.addr)}, got {at} "
                          f"d7.w ${c.r('d7') & 0xFFFF:04X}")
            return
        if code_stop or at == "rt_stop_code":
            if code_stop and at == "rt_stop_code":
                self.counts[f"{corpus}:code-write stops"] += 1
            else:
                self.fail(corpus, f"{name}: code-write stop expected {code_stop}, got {at}")
            return
        if at not in ("T_EXIT", "T_RET"):
            self.fail(corpus, f"{name}: ended at {at}")
            return
        if not 0 <= a4 <= 0xFF:
            if case.variant == "stackwrap":
                self.counts[f"{corpus}:monitor"] += 1
                return
            self.fail(corpus, f"{name}: a4 left page one (S {a4 - 1:+d})")
            return
        diffs = []
        pc = c.r("d7") & 0xFFFF
        if at == "T_RET":
            pc = ((c.r("d6") & 0xFF) << 8 | (c.r("d7") & 0xFF)) + 1 & 0xFFFF
        for nm, want, got in (("A", r.a, c.r("d0") & 0xFF), ("X", r.x, c.r("d1") & 0xFFFF),
                              ("Y", r.y, c.r("d2") & 0xFFFF), ("S", r.s, a4), ("PC", r.pc, pc)):
            if want != got:
                diffs.append(f"{nm} core ${want:02X} 68000 ${got:02X}")
        stb = c.read(STATE, 3)
        mine = {"C": c.r("sr") >> 4 & 1, "N": c.r("d3") >> 7 & 1, "Z": int(c.r("d4") & 0xFF == 0),
                "V": int(stb[0] != 0), "D": int(stb[1] != 0), "I": int(stb[2] != 0)}
        live = set(case.live_end) | {"D", "I"}
        for f in FLAGS6:
            if f in live and mine[f] != r.p >> FLAG_BIT[f] & 1:
                diffs.append(f"{f} core {r.p >> FLAG_BIT[f] & 1} 68000 {mine[f]}")
        omem = o.memory()
        gmem = c.read(GUEST, 0x10000)
        if omem != gmem:
            bad = [k for k in range(0x10000) if omem[k] != gmem[k]]
            diffs.append("memory " + ", ".join(f"${k:04X} core ${omem[k]:02X} 68000 "
                                               f"${gmem[k]:02X}" for k in bad[:4])
                         + (f" (+{len(bad) - 4})" if len(bad) > 4 else ""))
        dirty = c.read(DIRTY, 0x2000)
        for w in sorted(c.written):
            g = w - GUEST
            if L.mark_range(g, g) and not dirty[g >> L.MARK_SHIFT]:
                diffs.append(f"display byte ${g:04X} written without its mark")
                break
            if L.mark_range(g, g):
                self.counts[f"{corpus}:marks"] += 1
        pm = pm_unchecked(c.written, self.pm_calls)
        diffs += pm[:1]
        self.counts[f"{corpus}:pm checked"] += sum(1 for w in c.written if L.pm_range(w - GUEST, w - GUEST))
        intena = c.read(INTENA, 2)
        if case.atomic and any(i.mnem in ("ASL", "LSR", "ROL", "ROR") and i.mode != "acc"
                               for i in case.insns):
            if intena != b"\xc0\x00":
                diffs.append(f"INTENA ${intena.hex()} after a masked shift, not $c000")
            else:
                self.counts[f"{corpus}:masked"] += 1
        elif intena != b"\x12\x34":
            diffs.append(f"INTENA written (${intena.hex()}) outside a masked shift")
        if diffs:
            self.fail(corpus, f"{name}: " + "; ".join(diffs))

    def fail(self, corpus: str, text: str) -> None:
        self.counts[f"{corpus}:bad"] += 1
        if len(self.bad) < 30:
            self.bad.append(f"{corpus}: {text}")


def try_case(run: Runner, tag: str, insns, state, mem, live_end, variant, ds=None,
             forms=None, atomic=False) -> bool:
    """Lower and queue a case; False when the lowering refuses it (counted)."""
    i = insns[0]
    if len(insns) == 1 and i.mode in ("izx", "izy") and X.pointer_wrap(i.op, i.operand, state[1]):
        # the 6502 core's deviation (docs/cpu-oracle.md): $0000 = $0100, so both readings of
        # the pointer's high byte agree
        mem[0] = mem[0x100]
    lives = block_lives(insns, live_end)
    if ds is None:
        ds = static_d(insns, state[4] >> 3 & 1)
    case = Case68(tag, insns, lives, ds, state, mem, live_end, variant, forms, atomic)
    corpus = tag.split("_")[0]
    try:
        case.lower()
    except L.LowerError as e:
        why = next((r for r in REFUSALS if r in str(e)), None)
        if why is None:
            run.fail(corpus, f"{tag} {'; '.join(i.text() for i in insns)}: {e}")
        else:
            run.counts[f"{corpus}:refused {why}"] += 1
        return False
    run.add(case)
    return True


def random_live(rng) -> frozenset:
    return frozenset(f for f in TRACKED if rng.random() < 0.5)


def safe_s(rng, c: X.Case) -> None:
    """Forms and boundary cases other than stackwrap keep S where no wrap occurs (T4)."""
    if c.variant != "stackwrap":
        c.s = rng.randrange(0x08, 0xF8)


def run_forms(run: Runner, n: int) -> None:
    rng = run.rng
    k = 0
    for op in sorted(OPCODES):
        mn = OPCODES[op][0]
        for j in range(n):
            for _ in range(20):
                c = X.make_case(rng, op, None)
                safe_s(rng, c)
                live = frozenset(TRACKED) if j % 4 else random_live(rng)
                tag = f"forms_{k}"
                ds = None
                if mn in ("ADC", "SBC") and j % 3 == 0:
                    ds = [None]                     # D tested at run time
                k += 1
                atomic = j % 2 == 1                 # T13: half the memory shifts masked
                if try_case(run, tag, [decode(c.mem, c.pc)], (c.a, c.x, c.y, c.s, c.p), c.mem,
                            live, "random" if ds is None else "run-time D", ds, atomic=atomic):
                    break


def run_boundary(run: Runner, n: int) -> None:
    rng = run.rng
    k = 0
    for op in sorted(OPCODES):
        for v in X.variants(op):
            for j in range(n):
                c = X.make_case(rng, op, v, j)
                safe_s(rng, c)
                ok = try_case(run, f"boundary_{k}", [decode(c.mem, c.pc)],
                              (c.a, c.x, c.y, c.s, c.p), c.mem, frozenset(TRACKED), v)
                k += 1
                mode = OPCODES[op][1]
                if v == "wrap16" and mode in ("abx", "aby"):
                    run.counts["boundary:wrap16 cases"] += 1
                    if ok:
                        run.fail("boundary", f"${op:02X} {v}: a base above $FF00 was lowered")


def run_bcd(run: Runner, step: int) -> None:
    rng = run.rng
    k = 0
    for op in (0x69, 0xE9):
        base = X.make_case(rng, op, None)
        base.s = 0x80
        for d in (1, None):
            for m in range(0, 256, step):
                mem = bytearray(base.mem)
                mem[base.pc + 1] = m
                for av in range(0, 256, step):
                    for carry in (0, 1):
                        p = (base.p & ~0x01 | 0x08 | carry) & 0xCF
                        try_case(run, f"bcd_{k}", [decode(mem, base.pc)],
                                 (av, base.x, base.y, base.s, p), mem, frozenset(TRACKED),
                                 "bcd" if d else "bcd run-time D", [d])
                        k += 1


def run_blocks(run: Runner, images: dict, per: int, limit: int | None) -> None:
    rng = run.rng
    blocks = X.blocks_of(images)
    forms = smc.load(images)
    if limit:
        blocks = blocks[::max(1, len(blocks) // limit)]
    k = 0
    for name, insns in blocks:
        for _ in range(per):
            mem = bytearray(rng.randbytes(0x10000))
            for i in insns:
                for b in range(i.size):
                    mem[(i.addr + b) & 0xFFFF] = images[name].mem[(i.addr + b) & 0xFFFF]
            a, x, y, p = (rng.getrandbits(8) for _ in range(4))
            s = rng.randrange(0x10, 0xF0)
            live = frozenset(TRACKED) if k % 3 else random_live(rng)
            for (img, w), (byte, op) in forms.opcode.items():
                if img == name and any(i.addr == w for i in insns):
                    mem[byte] = op      # the opcode the writer's check compares with
            try_case(run, f"blocks_{k}", insns, (a, x, y, s, p & 0xCF), mem, live, name,
                     forms=forms, atomic=k % 2 == 1)
            k += 1


def summary(run: Runner, corpora) -> tuple[bool, list[str]]:
    ok, lines = True, []
    for c in corpora:
        n = run.counts[c]
        refused = {k.split(":", 1)[1]: v for k, v in run.counts.items()
                   if k.startswith(f"{c}:refused")}
        line = f"{c}: {n} cases, {run.counts[f'{c}:insns']} instructions, " \
               f"{run.counts[f'{c}:bad']} mismatches"
        if run.counts[f"{c}:monitor"]:
            line += f", {run.counts[f'{c}:monitor']} stack wraps stopped by the monitor"
        if run.counts[f"{c}:self-write skipped"]:
            line += f", {run.counts[f'{c}:self-write skipped']} random self-writes skipped"
        if run.counts[f"{c}:code-write stops"]:
            line += f", {run.counts[f'{c}:code-write stops']} code-write stops (T12)"
        if run.counts[f"{c}:stack-page stops"]:
            line += f", {run.counts[f'{c}:stack-page stops']} stack-page stops (T10)"
        if run.counts[f"{c}:masked"]:
            line += f", {run.counts[f'{c}:masked']} masked shifts (T13)"
        if run.counts[f"{c}:marks"]:
            line += f", {run.counts[f'{c}:marks']} display bytes marked"
        if run.counts[f"{c}:pm checked"]:
            line += f", {run.counts[f'{c}:pm checked']} PM bytes with rt_pm_store first"
        if refused:
            line += "; " + ", ".join(f"{k} {v}" for k, v in sorted(refused.items()))
        if c == "boundary":
            line += f"; wrap16 abs,X/abs,Y refused: {run.counts['boundary:wrap16 cases']}"
        if n == 0 or run.counts[f"{c}:bad"] or (c == "forms" and not run.counts["forms:masked"]):
            ok = False
        lines.append(line)
    return ok, lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("images", nargs="?", type=Path, help="capture directory (blocks corpus)")
    ap.add_argument("--corpus", action="append", choices=("forms", "boundary", "bcd", "blocks"))
    ap.add_argument("--forms", type=int, default=60)
    ap.add_argument("--boundary", type=int, default=12)
    ap.add_argument("--bcd-step", type=int, default=1)
    ap.add_argument("--blocks", type=int, default=1)
    ap.add_argument("--blocks-limit", type=int, default=0)
    ap.add_argument("--seed", type=int, default=68000)
    ap.add_argument("--tmp", type=Path, default=REPO / "tmp/m68k-diff")
    a = ap.parse_args(argv)
    bad = M.verify_tools()
    if bad:
        print("\n".join(f"m68k: FAIL {b}" for b in bad))
        return 1
    a.tmp.mkdir(parents=True, exist_ok=True)
    corpora = a.corpus or ["forms", "boundary", "bcd", "blocks"]
    run = Runner(a.tmp, random.Random(a.seed))
    if "forms" in corpora:
        run_forms(run, a.forms)
    if "boundary" in corpora:
        run_boundary(run, a.boundary)
    if "bcd" in corpora:
        run_bcd(run, a.bcd_step)
    if "blocks" in corpora:
        if not a.images:
            raise SystemExit("the blocks corpus needs the capture directory")
        run_blocks(run, image.load(a.images), a.blocks, a.blocks_limit or None)
    run.flush()
    ok, lines = summary(run, corpora)
    for b in run.bad:
        print("MISMATCH " + b)
    for line in lines:
        print("m68k: " + line)
    print(f"m68k: {'clean' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
