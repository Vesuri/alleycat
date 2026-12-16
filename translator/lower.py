"""Lower one decoded 6502 instruction to plain 68000 (Motorola syntax, vasm `-m68000`) under the
contracts of docs/translator-design.md (T4-T14).

Registers (T4): d0 A (low byte), d1 X and d2 Y (zero-extended words, written only by byte
operations), a4 the guest stack pointer (base + $0100 + S + 1), a6 guest memory (base + $8000,
so every zero-page and absolute operand is d16(a6)); d6, d7, a0, a1 scratch; d3, d4, d5 the
flag carriers (translator/flags.py); a7 the native stack.

The flags follow translator/flags.py: each instruction starts from the places its predecessor
left the flags in (or the canonical form at a leader) and leaves the flags it writes, and those
it keeps, in places named for the next instruction. Before the body, a flag that is live after
the instruction, or read by it, and whose every place the body clobbers is saved to its carrier.

Two modes:
- test: every transfer leaves through a stub (T_EXIT with the guest PC in d7.w; T_RET with the
  pulled bytes in d7.b and d6.b), with the live flags canonical; RTI and BRK run their full
  semantics. `make test-m68k` runs these against the host 6502 core.
- program: transfers go to the labels of translator/emit.py: the JSR/RTS protocol (T10), the
  compare chains of T11, OS entries (T8), loud stops.

Semantics follow translator/sem.py; the tests compare the output with the host 6502 core,
not with the IR.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Callable

from . import chips, image, smc
from .decode import BRANCHES, Insn
from .flags import (HOME, TRACKED, Effect, FlagError, Mover, State, effects, survives)
from .ir import FLAG_KINDS
from .sem import BRANCH_FLAG, lift
from .support import HELPERS

# T9: the display, character-set and PM ranges a store marks (annotations/display.csv)
DISPLAY_RANGES = tuple((image.addr(r["first"]), image.addr(r["last"]))
                       for r in image.rows("display.csv"))
MARK_SHIFT = 3        # one dirty mark per 8 guest bytes (rt_dirty, T9)
# T9: PM memory, whose stores the collision model sees before they land (rt_pm_store)
PM_RANGES = tuple((image.addr(r["first"]), image.addr(r["last"]))
                  for r in image.rows("display.csv") if r["kind"] == "pm")
PM_STORE = "rt_pm_store"
PM_STORE_EFFECT = Effect(frozenset(), False, False, frozenset(), True)   # keeps everything
# T17 point 4: main code's stores that may reach the DLIs' read set or a screen range, which the
# runtime keeps before they land (rt_keep)
KEEP = "rt_keep"
REG = {"A": "d0", "X": "d1", "Y": "d2"}
INDEX = {"abx": "d1", "aby": "d2", "zpx": "d1", "zpy": "d2"}
INTENA = "rt_intena"  # T13: the runtime's INTENA address (Amiga $DFF09A), writable in user mode
MASK, UNMASK = f"move.w\t#$4000,{INTENA}", f"move.w\t#$c000,{INTENA}"
STOPS = ("rt_stop_brk", "rt_stop_site", "rt_stop_dispatch", "rt_stop_stack", "rt_stop_code",
         "rt_dli_read_stop")
# page one: the guest stack, whose pending return addresses no return site checks (T10)
STACK_PAGE = (0x0100, 0x01FF)
OS_EFFECT = Effect(frozenset({"d0", "d1", "d2", "d6", "d7", "a0", "a1"}), True, True,
                   frozenset({"G_V", "G_D", "G_I"}), True)


class LowerError(Exception):
    pass


def hx(v: int) -> str:
    return f"${v:x}" if v > 9 else str(v)


def sx(v: int) -> str:
    return f"-${-v:x}" if v < 0 else f"${v:x}"


def guest(a: int) -> str:
    """The d16(a6) operand of a guest address."""
    return f"{sx(a - 0x8000)}(a6)"


def mark_range(lo: int, hi: int) -> bool:
    return chips.meets(lo, hi, DISPLAY_RANGES)


def pm_range(lo: int, hi: int) -> bool:
    return chips.meets(lo, hi, PM_RANGES)


def writes(i: Insn) -> frozenset:
    out = set()
    for o in lift(i):
        if o.op == "flags":
            out |= FLAG_KINDS[o.args[0]]
        elif o.op == "setflag":
            out.add(o.args[0])
    return frozenset(out) & set(TRACKED)


def reads(i: Insn) -> frozenset:
    return frozenset(o.args[0] for o in lift(i) if o.op == "flag") & set(TRACKED)


@dataclass
class Ctx:
    """What the lowering of one instruction needs from the program (or a test)."""
    label: str
    live: frozenset = frozenset(TRACKED)       # tracked flags live after the instruction
    mode: str = "test"                         # test | program
    d: int | None = 0                          # D: 0, 1 or None (a run-time test of G_D)
    # program mode
    target: Callable[[int], tuple[str, frozenset]] | None = None   # guest -> label, live at it
    os_entry: str | None = None                # a JSR or JMP into the OS: the runtime entry
    handoff: str | None = None                 # a JMP into the other image: its label
    depth: int = 0                             # RTS: 0 returns natively, 2 dispatches
    dispatch: tuple = ()                       # targets of a compare chain
    drop: bool = False                         # a PLA that drops the pending native frame
    handler: bool = False                      # RTI returns to the interrupt delivery
    operand_bytes: tuple | None = None         # T12: (lo, hi) guest addresses of the operand
    opcode_check: tuple | None = None          # T12: (address, opcode) checked after the store
    stop: str | None = None                    # a stops.csv site
    atomic: bool = False                       # T13: a shift that touches the interrupt
                                               # footprint twice runs with interrupts masked
    log: bool = False                          # T17 point 5: a cacheable DLI handler's code
                                               # logs its operand accesses through a2
    poke: int | None = None                    # Copper generator: cycles after a timed write
    poke_read: tuple[tuple[int, int], ...] | None = None  # allowed index intervals for a read
    inline_chips: bool = True                  # T8: chips.INLINE registers as moves (not in
                                               # DLI code, whose chip accesses go by entry)
    random_store: tuple | None = None          # T17 point 5: a logged store of RANDOM's value,
                                               # (kind, operand) (emit.random_form)
    keep: Callable[[int, int], bool] | None = None     # T17 point 4: main code's, whether a
                                               # store into [lo, hi] may reach the keep set


@dataclass
class Lowered:
    out: list[str]
    cold: list[str]
    fs: State                                  # the flags after, on fall-through
    stats: Counter = field(default_factory=Counter)
    falls: bool = True


class Body:
    """One instruction's lines. In a dry run a flag read never fails; it records what the
    lines before it clobbered, so the saves can protect it."""

    def __init__(self, i: Insn, ctx: Ctx, fs: State, strict: bool):
        self.i, self.ctx, self.fs, self.strict = i, ctx, fs, strict
        self.out: list[str] = []
        self.cold: list[str] = []
        self.k = Effect()
        self.reads: list[tuple[str, Effect]] = []
        self.n = 0
        self.mv = Mover(self.fs, self.emit)
        self.stats = Counter()
        self.falls = True
        self.defined: set[str] = set()

    def define(self, f: str, *places) -> None:
        self.fs.set(f, *places)
        self.defined.add(f)

    # -- emission ----------------------------------------------------------------------
    def calls(self) -> dict:
        t = dict(HELPERS)
        t[PM_STORE] = PM_STORE_EFFECT
        t[KEEP] = PM_STORE_EFFECT
        if self.ctx.os_entry:
            t[self.ctx.os_entry] = OS_EFFECT
        return t

    def emit(self, line: str) -> None:
        self.out.append("\t" + line)
        e = effects("\t" + line, self.calls())
        self.fs.apply(e)
        self.k = union(self.k, e)

    def at(self, lab: str) -> None:
        self.out.append(f"{lab}:")

    def local(self) -> str:
        self.n += 1
        return f"{self.ctx.label}_{self.n}"

    def cold_path(self, lines: list[str]) -> None:
        """Out-of-line lines that rejoin here: their effects apply at this point."""
        for ln in lines:
            self.cold.append(ln)
            if ln.startswith("\t"):
                e = effects(ln, self.calls())
                self.fs.apply(e)
                self.k = union(self.k, e)

    def need(self, f: str) -> bool:
        """Record a read of f here (the first: later reads follow the conversions this body
        made); False in a dry run when f has no place."""
        if f not in {g for g, _ in self.reads}:
            self.reads.append((f, self.k))
        if not self.fs.has(f):
            if self.strict:
                raise FlagError(f"{f} is read and is nowhere")
            return False
        return True

    def x_carry(self, want: bool = True, tmp: str = "d7") -> None:
        """C into X, 6502 polarity (ADC) or inverted (SBC's borrow)."""
        if self.need("C"):
            self.mv.c_to_x(want, tmp)

    def cond(self, f: str, want: int) -> str:
        if not self.need(f):
            return "t"
        return self.mv.cond(f, want)

    def exit_canonical(self, flags) -> list[str]:
        """Lines that bring `flags` home on a path that leaves here (the state is copied)."""
        st = self.fs.copy()
        lines: list[str] = []
        mv = Mover(st, lambda ln: (lines.append("\t" + ln), st.apply(effects("\t" + ln))))
        mv.canonical(flags)
        return lines

    def canonical(self, flags) -> None:
        self.mv.canonical(flags)

    def stop(self, entry: str, site: int | None = None) -> None:
        self.emit(f"move.w\t#{hx(self.i.addr if site is None else site)},d7")
        self.emit(f"jmp\t{entry}")
        self.falls = False

    # -- transfers ---------------------------------------------------------------------
    def goto(self, addr: int, cc: str | None = None) -> None:
        """A transfer to a guest address: taken when cc holds (None: always)."""
        ctx = self.ctx
        if ctx.mode == "test":
            lines = self.exit_canonical(TRACKED) + [f"\tmove.w\t#{hx(addr)},d7", "\tjmp\tT_EXIT"]
            if cc is None:
                self.out += lines
                self.falls = False
                return
            if cc == "f":
                return
            if cc == "t":
                self.out += lines
                self.falls = False
                return
            lab = self.local()
            self.emit(f"b{cc}.w\t{lab}")
            self.cold += [f"{lab}:"] + lines
            return
        lab, live = ctx.target(addr)
        lines = self.exit_canonical(live)
        if cc is None or cc == "t":
            self.out += lines + [f"\tbra.w\t{lab}"]
            self.falls = False
            return
        if cc == "f":
            return
        if not lines:
            self.emit(f"b{cc}.w\t{lab}")
            return
        tramp = self.local()
        self.emit(f"b{cc}.w\t{tramp}")
        self.cold += [f"{tramp}:"] + lines + [f"\tbra.w\t{lab}"]

    def chain(self, targets) -> None:
        """T11: compare d7.w with each target's guest address, jump to its label; a miss is a
        loud stop. Every target's live flags are brought home first."""
        live = set()
        labs = []
        for t in targets:
            lab, lv = self.ctx.target(t)
            labs.append((t, lab))
            live |= lv
        self.out += self.exit_canonical(live & set(TRACKED))
        for t, lab in labs:
            self.out.append(f"\tcmp.w\t#{hx(t)},d7")
            self.out.append(f"\tbeq.w\t{lab}")
        self.out.append(f"\tmove.w\t#{hx(self.i.addr)},d7")
        self.out.append("\tjmp\trt_stop_dispatch")
        self.stats["dispatcher exit"] += 1
        self.falls = False

    # -- operands ----------------------------------------------------------------------
    def dynamic_address(self) -> None:
        """The effective address of a pointer, a zero-page-indexed or a run-time operand into
        d7.w (T5, T12)."""
        i, ctx = self.i, self.ctx
        m, o = i.mode, i.operand
        if ctx.operand_bytes:                  # T12: the operand read from guest memory
            lo, hi = ctx.operand_bytes
            if smc.operand_word(lo, hi):
                self.emit(f"move.w\t{guest(lo)},d7")
                self.emit("ror.w\t#8,d7")
            else:
                self.emit(f"move.b\t{guest(hi)},d7")
                self.emit("rol.w\t#8,d7")
                self.emit(f"move.b\t{guest(lo)},d7")
            if m in ("abx", "aby"):
                self.emit(f"add.w\t{INDEX[m]},d7")
            elif m != "abs":
                raise LowerError(f"${i.addr:04X}: a run-time operand in mode {m}")
            return
        if m in ("abx", "aby"):                 # a range that meets the chip page
            self.emit(f"move.w\t{INDEX[m]},d7")
            self.emit(f"addi.w\t#{hx(o)},d7")
            return
        if m == "izy":
            if o & 1 or o == 0xFF:
                self.emit(f"move.b\t{guest((o + 1) & 0xFF)},d7")
                self.emit("rol.w\t#8,d7")
                self.emit(f"move.b\t{guest(o)},d7")
            else:
                self.emit(f"move.w\t{guest(o)},d7")
                self.emit("ror.w\t#8,d7")
            self.emit("add.w\td2,d7")
            return
        if m == "izx":
            self.emit("move.w\td1,d7")
            self.emit(f"addi.b\t#{hx(o)},d7")
            self.emit("lea\t-$8000(a6),a0")
            self.emit("move.b\t(0,a0,d7.w),d6")
            self.emit("addq.b\t#1,d7")
            self.emit("move.b\t(0,a0,d7.w),d7")
            self.emit("lsl.w\t#8,d7")
            self.emit("move.b\td6,d7")
            return
        raise LowerError(f"${i.addr:04X}: no dynamic address in mode {m}")

    def kind(self, rw: str) -> str:
        """How the operand is reached: const, chip, index, chipx, zpi, checked."""
        i, ctx = self.i, self.ctx
        m, o = i.mode, i.operand
        if ctx.operand_bytes or m in ("izy", "izx"):
            return "checked"
        if m in ("zp", "abs"):
            if chips.in_chips(o):
                return "chip"
            if chips.in_rom(o) and rw != "r":
                raise LowerError(f"${i.addr:04X}: {i.text()}: a store into ROM (T8)")
            if rw != "r" and STACK_PAGE[0] <= o <= STACK_PAGE[1]:
                raise LowerError(f"${i.addr:04X}: {i.text()}: a store into the stack page (T10)")
            return "const"
        if m in ("zpx", "zpy"):
            return "zpi"
        if m in ("abx", "aby"):
            if o > 0xFF00:
                raise LowerError(f"${i.addr:04X}: {i.text()}: an indexed base above $FF00 (T5)")
            hi = o + 0xFF
            if rw != "r" and o <= STACK_PAGE[1] and hi >= STACK_PAGE[0]:
                raise LowerError(f"${i.addr:04X}: {i.text()}: a store whose range meets the stack "
                                 f"page (T10)")
            if chips.in_chips(o):
                if rw == "rmw":
                    raise LowerError(f"${i.addr:04X}: {i.text()}: a chip read-modify-write")
                return "chipx"
            if chips.meets(o, hi, (chips.CHIP_PAGE,)) or (rw != "r" and
                                                          chips.meets(o, hi, chips.ROM)):
                if rw != "r":
                    raise LowerError(f"${i.addr:04X}: {i.text()}: a store whose range meets the "
                                     f"chips or ROM (T8)")
                return "checked"
            return "index"
        raise LowerError(f"${i.addr:04X}: {i.text()}: no memory operand")

    def prepare(self, rw: str) -> tuple[str, str]:
        """Emit the address lines; returns (kind, operand) where operand is the 68000 operand
        of the main path ('' for chip entries)."""
        i = self.i
        k = self.kind(rw)
        m, o = i.mode, i.operand
        if rw != "w" and self.ctx.poke_read is not None:
            self.guard_poke_read(INDEX[m])
        if k == "const":
            return k, guest(o)
        if k == "chip":
            return k, ""
        if k == "index":
            self.emit(f"lea\t{guest(o)},a0")
            return k, f"(0,a0,{INDEX[m]}.w)"
        if k == "chipx":
            self.emit(f"move.w\t{INDEX[m]},d6")
            self.emit(f"addi.w\t#{hx(o)},d6")
            return k, ""
        if k == "zpi":
            self.emit(f"move.w\t{INDEX[m]},d7")
            self.emit(f"addi.b\t#{hx(o)},d7")
            self.emit("eori.w\t#$8000,d7")
            return k, "(0,a6,d7.w)"
        # checked: the address in d7.w; $C000 and up take the runtime path
        self.dynamic_address()
        return k, "(0,a6,d7.w)"

    def read(self, use: Callable[[Callable, str], None]) -> None:
        """Read the operand: use(emit, src) emits the instruction that consumes it, on each
        path (immediate operands come as #imm)."""
        i = self.i
        if i.mode == "imm":
            use(self.emit, f"#{hx(i.operand)}")
            return
        if i.mode == "acc":
            use(self.emit, "d0")
            return
        k, op = self.prepare("r")
        if k == "chip":
            sym = chips.inline(i.operand, "r") if self.ctx.inline_chips else None
            if sym:
                use(self.emit, sym)
                self.stats["chip access inline"] += 1
                return
            self.emit(f"jsr\t{chips.entry(i.operand, 'r')}")
            self.stats["chip access"] += 1
            use(self.emit, "d7")
            return
        if k == "chipx":
            self.emit(f"jsr\t{chips.INDEXED_R}")
            self.stats["chip access"] += 1
            use(self.emit, "d7")
            return
        if k != "checked":
            self.log(k, op, False)
            use(self.emit, op)
            return
        hit, back = self.local(), self.local()
        self.emit("cmpi.w\t#$c000,d7")
        self.emit(f"bcc.w\t{hit}")
        self.emit("eori.w\t#$8000,d7")
        use(self.emit, op)
        self.at(back)
        cold: list[str] = []
        cold += [f"{hit}:", "\tmove.w\td7,d6", f"\tjsr\t{chips.POINTER_R}"]
        use(lambda ln: cold.append("\t" + ln), "d7")
        cold.append(f"\tbra.w\t{back}")
        self.cold_path(cold)
        self.stats["pointer check"] += 1

    def write(self, src: str) -> None:
        """Store the byte in register src to the operand (STA, STX, STY)."""
        i = self.i
        k, op = self.prepare("w")
        if self.ctx.poke is not None and (k == "chipx" or
                                        (k == "chip" and chips.entry(i.operand, "w") in chips.DLI_TIMED)):
            self.poke_write(src, k == "chipx")
            return
        if k == "chip":
            sym = chips.inline(i.operand, "w") if self.ctx.inline_chips else None
            if sym:
                self.emit(f"move.b\t{src},{sym}")
                self.stats["chip access inline"] += 1
                return
            if src != "d7":
                self.emit(f"move.b\t{src},d7")
            e = chips.entry(i.operand, 'w')
            self.emit(f"jsr\t{e}")
            self.stats["chip access"] += 1
            if self.ctx.log and e in chips.DLI_SOUND:
                self.log_sound(chips.DLI_SOUND[e])
            return
        if k == "chipx":
            self.emit(f"move.b\t{src},d7")
            self.emit(f"jsr\t{chips.INDEXED_W}")
            self.stats["chip access"] += 1
            return
        if k != "checked":
            self.pm_store(k)
            self.keep(k)
            self.emit(f"move.b\t{src},{op}")
            self.marks(k)
            return
        self.checked_write(src, op)

    def patched_pm_span(self, lo: int, hi: int) -> tuple[int, int] | None:
        """Whole PM pages around the decoded base whose bytes cannot need a keep (T9, T12)."""
        keep = self.ctx.keep
        if not self.ctx.operand_bytes or not keep:
            return None
        first = self.i.operand & 0xFF00
        last = first + 0xFF
        if first < lo or last > hi or keep(first, last):
            return None
        while first - 0x100 >= lo and not keep(first - 0x100, first - 1):
            first -= 0x100
        while last + 0x100 <= hi and not keep(last + 1, last + 0x100):
            last += 0x100
        return first, last

    def checked_write(self, src: str, op: str) -> None:
        # two tests on the way to RAM: below PM memory's start, and above the stack page. At or
        # above PM memory, out of line: the chips and ROM ($C000 on), PM memory (rt_pm_store
        # first, T9), and RAM after it. Below $0200, out of line: page zero is stored, page one
        # stops (T10).
        i = self.i
        if len(PM_RANGES) != 1 or not PM_RANGES[0][1] < 0xC000:
            raise LowerError(f"${i.addr:04X}: the pointer store's test takes one PM range below "
                             f"$C000, not {PM_RANGES}")
        lo, hi = PM_RANGES[0]
        high, store, chip, back = self.local(), self.local(), self.local(), self.local()
        low = self.local()
        checks = [f"cmpi.w\t#{hx(lo)},d7", f"bcc.w\t{high}",
                  f"cmpi.w\t#{hx(STACK_PAGE[1] + 1)},d7", f"bcs.w\t{low}"]
        ram = ["eori.w\t#$8000,d7"]
        if self.ctx.keep:
            ram += [f"lea\t{op},a1", f"jsr\t{KEEP}"]
            self.stats["keep"] += 1
        span = self.patched_pm_span(lo, hi)
        if span is None:
            for ln in checks:
                self.emit(ln)
            self.at(store)
            for ln in ram:
                self.emit(ln)
        else:
            first, last = span
            checked, write = self.local(), self.local()
            self.emit("move.w\td7,d6")
            self.emit(f"subi.w\t#{hx(first)},d6")
            self.emit(f"cmpi.w\t#{hx(last - first + 1)},d6")
            self.emit(f"bcc.w\t{checked}")
            self.emit("move.w\td7,d6")
            self.emit(f"jsr\t{PM_STORE}")
            self.emit(ram[0])
            self.at(write)
            self.cold_path([f"{checked}:"] + ["\t" + ln for ln in checks] +
                           [f"{store}:"] + ["\t" + ln for ln in ram] + [f"\tbra.w\t{write}"])
            self.stats["patched PM fast path"] += 1
        self.emit(f"move.b\t{src},{op}")
        self.marks("checked")
        self.at(back)
        self.cold_path([f"{high}:", "\tcmpi.w\t#$c000,d7", f"\tbcc.s\t{chip}",
                        f"\tcmpi.w\t#{hx(hi + 1)},d7", f"\tbcc.w\t{store}",
                        "\tmove.w\td7,d6", f"\tjsr\t{PM_STORE}", f"\tbra.w\t{store}",
                        f"{chip}:", "\tmove.w\td7,d6", f"\tmove.b\t{src},d7",
                        f"\tjsr\t{chips.POINTER_W}", f"\tbra.w\t{back}"])
        self.cold_path([f"{low}:", f"\tcmpi.w\t#{hx(STACK_PAGE[0])},d7", f"\tbcs.w\t{store}",
                        f"\tmove.w\t#{hx(i.addr)},d7", "\tjmp\trt_stop_stack"])
        self.stats["pointer check"] += 1
        self.stats["PM store check"] += 1
        self.stats["stack page check"] += 1

    def guard_poke_read(self, index: str) -> None:
        """Reject accesses outside the same kept set the original access log checks."""
        ok, bad = self.local(), self.local()
        for first, last in self.ctx.poke_read:
            if first:
                self.emit(f"cmpi.b\t#{hx(first)},{index}")
                self.emit(f"bcs.w\t{bad}")
            self.emit(f"cmpi.b\t#{hx(last)},{index}")
            self.emit(f"bls.w\t{ok}")
        self.emit(f"bra.w\t{bad}")
        self.at(ok)
        self.cold += [f"{bad}:", "\tjmp\trt_dli_read_stop"]

    def poke_write(self, src: str, indexed: bool) -> None:
        """The template's timed store (T17): tagged end cycle, byte, register.

        The path proof restricts indexed writes here to GTIA. WSYNC has a slot but no latch.
        """
        self.emit("move.w\ta5,d7")
        self.emit(f"subi.w\t#{hx(self.ctx.poke + 0x8000)},d7")
        self.emit("move.w\td7,(a2)+")
        if indexed:
            self.emit("andi.w\t#$1f,d6")
            self.emit("lea\trt_chip_latch,a0")
            self.emit(f"move.b\t{src},(0,a0,d6.w)")
            self.emit("ori.b\t#$80,d6")
            self.emit(f"move.b\t{src},(a2)+")
            self.emit("move.b\td6,(a2)+")
        else:
            addr = self.i.operand
            reg = (addr & 0x1F) if addr < 0xD100 else (0x40 | (addr & 0x0F))
            if reg != 0x4A:
                self.emit(f"move.b\t{src},rt_chip_latch+{hx(reg)}")
            self.emit(f"move.b\t{src},(a2)+")
            self.emit(f"move.b\t#{hx(reg)},(a2)+")

    def rmw(self, op: Callable[[str], None]) -> str:
        """A read-modify-write of the operand (INC, DEC, the memory shifts); returns the kind
        for the marks, which the caller emits after defining the flags."""
        k, ea = self.prepare("rmw")
        if k in ("chip", "chipx", "checked"):
            raise LowerError(f"${self.i.addr:04X}: {self.i.text()}: a read-modify-write of the "
                             f"chips or through a run-time address")
        self.pm_store(k)
        self.keep(k)
        self.log(k, ea, False)
        op(ea)
        return k

    def log(self, k: str, op: str, store: bool) -> None:
        """T17 point 5: a cacheable DLI handler's access logged through a2, 6 bytes: the host
        address, the byte (before a read, after a store) and 0 for a read, $FF for a store."""
        if not self.ctx.log:
            return
        if k not in ("const", "index", "zpi"):
            raise LowerError(f"${self.i.addr:04X}: {self.i.text()}: a logged access by a "
                             f"{k} operand (T17 point 5)")
        lines = [f"lea\t{op},a1", "move.l\ta1,(a2)+", "move.b\t(a1),(a2)+",
                 f"{'st' if store else 'sf'}\t(a2)+"]
        if store:
            e = Effect()
            for ln in lines:
                e = union(e, effects("\t" + ln))
            preserve(self.fs, {f: e for f in self.defined & set(self.ctx.live)}, self.emit)
        for ln in lines:
            self.emit(ln)
        self.stats["DLI access logged"] += 1

    def log_sound(self, latch: int) -> None:
        """T17 point 5: a cacheable DLI handler's store to a POKEY sound register logged after
        it, as a store to the runtime's latch byte (rt_chip_latch + latch): the byte stored and
        $FF; one of RANDOM's value (ctx.random_store) with the operand's byte (0 for RANDOM
        alone) and the form's kind."""
        lines = [f"lea\trt_chip_latch+{hx(latch)},a1", "move.l\ta1,(a2)+"]
        form = self.ctx.random_store
        if form is None:
            lines += ["move.b\t(a1),(a2)+", "st\t(a2)+"]
        else:
            kind, src = form
            if src is None:
                lines.append("sf\t(a2)+")
            elif src[0] == "imm":
                lines.append(f"move.b\t#{hx(src[1])},(a2)+")
            else:
                lines.append(f"move.b\t{guest(src[1])},(a2)+")
            lines.append(f"move.b\t#{kind},(a2)+")
        e = Effect()
        for ln in lines:
            e = union(e, effects("\t" + ln))
        preserve(self.fs, {f: e for f in self.defined & set(self.ctx.live)}, self.emit)
        for ln in lines:
            self.emit(ln)
        self.stats["DLI access logged"] += 1

    def pm_store(self, k: str) -> None:
        """T9: before a store that may hit PM memory, rt_pm_store with its address in d6.w, so
        the collision model keeps a byte ANTIC has already fetched this frame (docs/runtime.md,
        "Collisions"). It keeps every register and the CCR. A pointer store's test is in
        write()."""
        i = self.i
        m, o = i.mode, i.operand
        if k == "const" and pm_range(o, o):
            lines = [f"move.w\t#{hx(o)},d6", f"jsr\t{PM_STORE}"]
        elif k == "index" and pm_range(o, o + 0xFF):
            lines = [f"move.w\t{INDEX[m]},d6", f"addi.w\t#{hx(o)},d6", f"jsr\t{PM_STORE}"]
        else:
            return
        for ln in lines:
            self.emit(ln)
        self.stats["PM store check"] += 1

    def keep(self, k: str) -> None:
        """T17 point 4: before main code's store that may reach the DLIs' read set or a screen
        range (ctx.keep), rt_keep with the store's host address in a1 (by LEA, which keeps the
        CCR), so the runtime keeps the byte it replaces for the DLIs and the presenter
        (docs/runtime.md, "The keeps"). It keeps every register and the CCR. A pointer store's
        call is in write()."""
        i = self.i
        if not self.ctx.keep:
            return
        m, o = i.mode, i.operand
        if k == "const" and self.ctx.keep(o, o):
            lines = [f"lea\t{guest(o)},a1"]
        elif k == "index" and self.ctx.keep(o, o + 0xFF):
            lines = [f"lea\t(0,a0,{INDEX[m]}.w),a1"]
        elif k == "zpi" and self.ctx.keep(0, 0xFF):
            lines = ["lea\t(0,a6,d7.w),a1"]
        else:
            return
        for ln in lines + [f"jsr\t{KEEP}"]:
            self.emit(ln)
        self.stats["keep"] += 1

    def marks(self, k: str) -> None:
        """T9: mark the dirty lines of a store that may hit display memory, after the store.
        A flag this instruction defined and the mark would clobber is saved first. A logged
        store (T17 point 5) is logged first."""
        i = self.i
        m, o = i.mode, i.operand
        if self.ctx.log and k != "chip":
            self.log(k, {"const": guest(o), "index": f"(0,a0,{INDEX.get(m, '')}.w)",
                         "zpi": "(0,a6,d7.w)"}.get(k, ""), True)
        lines = []
        if k == "const" and mark_range(o, o):
            lines = [f"st\trt_dirty+{hx(o >> MARK_SHIFT)}"]
            self.stats["static mark"] += 1
        elif k == "index" and mark_range(o, o + 0xFF):
            lines = [f"move.w\t{INDEX[m]},d6", f"addi.w\t#{hx(o)},d6",
                     f"lsr.w\t#{MARK_SHIFT},d6", "lea\trt_dirty,a1", "st\t(0,a1,d6.w)"]
            self.stats["computed mark"] += 1
        elif k == "checked":                   # d7.w = address - $8000, signed
            lines = ["move.w\td7,d6", f"asr.w\t#{MARK_SHIFT},d6",
                     f"lea\trt_dirty+{hx(0x8000 >> MARK_SHIFT)},a1", "st\t(0,a1,d6.w)"]
            self.stats["computed mark"] += 1
        if not lines:
            return
        e = Effect()
        for ln in lines:
            e = union(e, effects("\t" + ln))
        preserve(self.fs, {f: e for f in self.defined & set(self.ctx.live)}, self.emit)
        for ln in lines:
            self.emit(ln)

    # -- the instructions --------------------------------------------------------------
    def nz(self, reg: str, ccr: bool = True) -> None:
        self.define("N", ("r", reg), *((("n",),) if ccr else ()))
        self.define("Z", ("r", reg), *((("z",),) if ccr else ()))

    def run(self) -> None:
        i, ctx = self.i, self.ctx
        mn = i.mnem
        if ctx.stop:
            self.stop("rt_stop_site")
            self.stats["stop site"] += 1
            return
        if mn in ("LDA", "LDX", "LDY", "LAX"):
            r = REG[mn[2]] if mn != "LAX" else "d0"
            if i.mode == "imm" and r == "d0":
                v = i.operand
                self.emit(f"moveq\t#{v - 256 if v & 0x80 else v},d0")
            else:
                self.read(lambda e, s: e(f"move.b\t{s},{r}"))
            if mn == "LAX":
                self.emit("move.b\td0,d1")
            self.nz("d1" if mn == "LAX" else r)
        elif mn in ("STA", "STX", "STY"):
            self.write(REG[mn[2]])
            if ctx.opcode_check:
                a, v = ctx.opcode_check
                self.emit(f"cmpi.b\t#{hx(v)},{guest(a)}")
                self.emit(f"bne.w\t{self.ctx.label}_code")
                self.cold += [f"{self.ctx.label}_code:", f"\tmove.w\t#{hx(a)},d7",
                              "\tjmp\trt_stop_code"]
                self.stats["code-write check"] += 1
        elif mn in ("TAX", "TAY", "TXA", "TYA"):
            s, d = REG[mn[1]], REG[mn[2]]
            self.emit(f"move.b\t{s},{d}")
            self.nz(d)
        elif mn == "TXS":
            self.emit("lea\t-$7eff(a6),a4")          # base + $0101
            self.emit("adda.w\td1,a4")
        elif mn == "TSX":
            self.emit("move.l\ta4,d7")
            self.emit("sub.l\ta6,d7")
            self.emit("subq.b\t#1,d7")
            self.emit("move.b\td7,d1")
            self.nz("d1")
        elif mn in ("INX", "INY", "DEX", "DEY"):
            r = REG[mn[2]]
            self.emit(f"{'addq' if mn[0] == 'I' else 'subq'}.b\t#1,{r}")
            self.nz(r)
        elif mn in ("INC", "DEC"):
            op = "addq" if mn == "INC" else "subq"
            k = self.rmw(lambda ea: self.emit(f"{op}.b\t#1,{ea}"))
            self.define("N", ("n",))
            self.define("Z", ("z",))
            self.marks(k)
        elif mn in ("ASL", "LSR", "ROL", "ROR"):
            ins = {"ASL": "lsl", "LSR": "lsr", "ROL": "roxl", "ROR": "roxr"}[mn]
            rot = mn in ("ROL", "ROR")
            if i.mode == "acc":
                if rot:
                    self.x_carry(True)
                self.emit(f"{ins}.b\t#1,d0")
                self.nz("d0")
                self.define("C", ("x",), ("cc",))
            else:
                def op(ea):     # the address is ready: the carry next, then the value in d6
                    if rot:
                        self.x_carry(True, "d6")
                    if ctx.atomic:          # T13: no interrupt between the load and the store
                        self.emit(MASK)
                        self.stats["masked shift"] += 1
                    self.emit(f"move.b\t{ea},d6")
                    self.emit(f"{ins}.b\t#1,d6")
                    self.emit(f"move.b\td6,{ea}")
                    if ctx.atomic:
                        self.emit(UNMASK)
                k = self.rmw(op)
                self.nz("d6", ccr=not ctx.atomic)
                self.define("C", ("x",))
                self.marks(k)
        elif mn in ("AND", "ORA"):
            ins = "and" if mn == "AND" else "or"
            self.read(lambda e, s: e(f"{ins}{'i' if s[0] == '#' else ''}.b\t{s},d0"))
            self.nz("d0")
        elif mn == "EOR":
            def use(e, s):
                if s[0] == "#":
                    e(f"eori.b\t{s},d0")
                elif s.startswith("d"):
                    e(f"eor.b\t{s},d0")
                else:
                    e(f"move.b\t{s},d7")
                    e("eor.b\td7,d0")
            self.read(use)
            self.nz("d0")
        elif mn == "BIT":
            self.read(lambda e, s: e(f"move.b\t{s},d7") if s != "d7" else None)
            if "V" in ctx.live:
                self.emit("btst\t#6,d7")
                self.emit("sne\tG_V")
            if "N" in ctx.live:
                self.emit("move.b\td7,d3")
            self.emit("and.b\td0,d7")
            self.define("N", ("r", "d3"))
            self.define("Z", ("z",), ("r", "d7"))
            self.define("V", ("m", "G_V"))
        elif mn in ("CMP", "CPX", "CPY"):
            r = REG[{"CMP": "A", "CPX": "X", "CPY": "Y"}[mn]]
            self.read(lambda e, s: e(f"cmp{'i' if s[0] == '#' else ''}.b\t{s},{r}"))
            self.define("N", ("n",))
            self.define("Z", ("z",))
            self.define("C", ("cci",))
        elif mn in ("ADC", "SBC"):
            self.arith(mn == "ADC")
        elif mn in BRANCHES:
            f, want = BRANCH_FLAG[mn]
            cc = self.cond(f, want)
            self.goto(i.target, cc)
        elif mn == "JMP":
            if i.mode == "ind":
                a = i.operand
                self.emit(f"move.b\t{guest((a & 0xFF00) | ((a + 1) & 0xFF))},d7")
                self.emit("rol.w\t#8,d7")
                self.emit(f"move.b\t{guest(a)},d7")
                if ctx.mode == "test":
                    self.out += self.exit_canonical(TRACKED) + ["\tjmp\tT_EXIT"]
                    self.falls = False
                else:
                    self.chain(ctx.dispatch)
            elif ctx.mode == "program" and ctx.os_entry:
                self.canonical(TRACKED)
                self.emit(f"jmp\t{ctx.os_entry}")
                self.falls = False
            elif ctx.mode == "program" and ctx.handoff:
                lab, live = ctx.handoff, ctx.target(i.target)[1]
                self.canonical(live)
                self.emit("movea.l\trt_native_top,a7")
                self.emit(f"jmp\t{lab}")
                self.falls = False
            else:
                self.goto(i.target)
        elif mn == "JSR":
            ret = (i.addr + 2) & 0xFFFF
            self.emit(f"move.b\t#{hx(ret >> 8)},-(a4)")
            self.emit(f"move.b\t#{hx(ret & 0xFF)},-(a4)")
            if ctx.mode == "test":
                self.goto(i.target)
            elif ctx.os_entry:
                self.canonical(TRACKED)
                self.emit(f"jsr\t{ctx.os_entry}")
                self.fs = State.canonical(TRACKED)
                self.mv = Mover(self.fs, self.emit)
            else:
                lab, live = ctx.target(i.target)
                self.canonical(set(live) | set(ctx.live))
                self.emit(f"jsr\t{lab}")
                self.fs = State.canonical(ctx.live)
                self.mv = Mover(self.fs, self.emit)
        elif mn == "RTS":
            if ctx.mode == "test":
                self.out += self.exit_canonical(TRACKED)
                self.out += ["\tmove.b\t(a4)+,d7", "\tmove.b\t(a4)+,d6", "\tjmp\tT_RET"]
                self.falls = False
            elif ctx.depth == 2:
                self.emit("move.b\t(a4)+,d6")
                self.emit("move.b\t(a4)+,d7")
                self.emit("rol.w\t#8,d7")
                self.emit("move.b\td6,d7")
                self.emit("addq.w\t#1,d7")
                self.chain(ctx.dispatch)
            else:
                self.canonical(ctx.live)
                self.emit("lea\t2(a4),a4")          # its JSR's address, not compared (T10)
                self.emit("rts")
                self.falls = False
        elif mn == "RTI":
            if ctx.mode == "program":
                self.emit("addq.l\t#3,a4")
                self.emit("rts")
                self.falls = False
            else:
                self.plp()
                self.emit("move.b\t(a4)+,d6")
                self.emit("move.b\t(a4)+,d7")
                self.emit("rol.w\t#8,d7")
                self.emit("move.b\td6,d7")
                self.out += self.exit_canonical(TRACKED) + ["\tjmp\tT_EXIT"]
                self.falls = False
        elif mn == "BRK":
            if ctx.mode == "program":
                self.stop("rt_stop_brk")
                self.stats["stop site"] += 1
                return
            ret = (i.addr + 2) & 0xFFFF
            self.emit(f"move.b\t#{hx(ret >> 8)},-(a4)")
            self.emit(f"move.b\t#{hx(ret & 0xFF)},-(a4)")
            self.php()
            self.emit("st\tG_I")
            self.emit(f"move.b\t{guest(0xFFFF)},d7")
            self.emit("rol.w\t#8,d7")
            self.emit(f"move.b\t{guest(0xFFFE)},d7")
            self.out += self.exit_canonical(TRACKED) + ["\tjmp\tT_EXIT"]
            self.falls = False
        elif mn == "PHA":
            self.emit("move.b\td0,-(a4)")
        elif mn == "PHP":
            self.php()
        elif mn == "PLA":
            self.emit("move.b\t(a4)+,d0")
            self.nz("d0")
            if ctx.drop:
                self.emit("addq.l\t#4,a7")
                self.stats["frame drop"] += 1
        elif mn == "PLP":
            self.plp()
        elif mn in ("CLC", "SEC"):
            self.define("C", ("k", int(mn == "SEC")))
        elif mn == "CLV":
            self.define("V", ("k", 0))
        elif mn in ("CLI", "SEI"):
            self.emit(f"{'st' if mn == 'SEI' else 'sf'}\tG_I")
        elif mn in ("CLD", "SED"):
            self.emit(f"{'st' if mn == 'SED' else 'sf'}\tG_D")
        elif mn == "NOP":
            pass
        else:
            raise LowerError(f"${i.addr:04X}: {i.text()}: no lowering")

    def arith(self, add: bool) -> None:
        """ADC and SBC (T6, T7): binary with addx/subx (add/sub when the carry is constant),
        decimal through the support helpers; a run-time D tests G_D. The operand is fetched
        into d6 before the carry is read, since its address or runtime path may clobber X."""
        ctx = self.ctx
        c = self.fs.loc["C"]
        const = next((p[1] for p in c if p[0] == "k"), None)
        if ctx.d == 0 and const is not None and const == (0 if add else 1):
            self.need("C")
            ins = "add" if add else "sub"
            self.read(lambda e, s: e(f"{ins}{'i' if s[0] == '#' else ''}.b\t{s},d0"))
            self.define("N", ("n",), ("r", "d0"))
            self.define("Z", ("z",), ("r", "d0"))
            self.define("V", ("v",))
            self.define("C", *((("x",), ("cc",)) if add else (("xi",), ("cci",))))
            return
        self.fetch6()
        if ctx.d == 1:
            self.x_carry(True)
            self.helper(add)
            return
        if ctx.d is None:
            dec, end = self.local(), self.local()
            self.x_carry(True)
            self.emit("tst.b\tG_D")
            self.emit(f"bne.w\t{dec}")
            self.binary(add)
            self.canonical(set(ctx.live) & {"N", "V", "Z", "C"})
            self.at(end)
            self.cold_path([f"{dec}:", f"\tjsr\t{'rt_adc_d' if add else 'rt_sbc_d'}",
                            f"\tbra.w\t{end}"])
            self.define("C", ("x",))
            self.define("N", ("r", "d3"))
            self.define("Z", ("r", "d4"))
            self.define("V", ("m", "G_V"))
            self.stats["run-time D"] += 1
            return
        if add:
            self.x_carry(True)
        self.binary(add)

    def fetch6(self) -> None:
        """The operand into d6."""
        def use(e, s):
            if s[0] == "#":
                v = int(s[2:], 16) if s.startswith("#$") else int(s[1:])
                e(f"moveq\t#{v - 256 if v & 0x80 else v},d6")
            elif s != "d6":
                e(f"move.b\t{s},d6")
        self.read(use)

    def binary(self, add: bool) -> None:
        """addx or subx of d6 into A; the carry is in X (inverted for SBC)."""
        if not add:
            self.x_carry(False)
        self.emit(f"{'addx' if add else 'subx'}.b\td6,d0")
        self.define("N", ("n",), ("r", "d0"))
        self.define("Z", ("r", "d0"))
        self.define("V", ("v",))
        self.define("C", *((("x",), ("cc",)) if add else (("xi",), ("cci",))))

    def helper(self, add: bool) -> None:
        self.emit(f"jsr\t{'rt_adc_d' if add else 'rt_sbc_d'}")
        self.define("C", ("x",))
        self.define("N", ("r", "d3"))
        self.define("Z", ("r", "d4"))
        self.define("V", ("m", "G_V"))
        self.stats["decimal helper"] += 1

    def php(self) -> None:
        """P as PHP and BRK push it, from the flags' homes; the flags stay there."""
        for f in TRACKED:
            self.need(f)
        self.canonical(TRACKED)
        z, v, dd, ii = (self.local() for _ in range(4))
        for ln in ("moveq\t#$30,d7", "subx.b\td6,d6", "andi.b\t#1,d6", "or.b\td6,d7",
                   "move.b\td3,d6", "andi.b\t#$80,d6", "or.b\td6,d7",
                   "tst.b\td4", f"bne.s\t{z}", "ori.b\t#2,d7"):
            self.emit(ln)
        self.at(z)
        for flag, bit, lab in (("G_V", 0x40, v), ("G_D", 0x08, dd), ("G_I", 0x04, ii)):
            self.emit(f"tst.b\t{flag}")
            self.emit(f"beq.s\t{lab}")
            self.emit(f"ori.b\t#{hx(bit)},d7")
            self.at(lab)
        self.emit("move.b\td7,-(a4)")
        for f in TRACKED:
            self.fs.set(f, HOME[f])
        self.stats["full-flag materialization"] += 1

    def plp(self) -> None:
        for ln in ("move.b\t(a4)+,d7", "move.b\td7,d3",
                   "move.b\td7,d4", "andi.b\t#2,d4", "eori.b\t#2,d4",
                   "move.b\td7,d6", "andi.b\t#$40,d6", "move.b\td6,G_V",
                   "move.b\td7,d6", "andi.b\t#8,d6", "move.b\td6,G_D",
                   "move.b\td7,d6", "andi.b\t#4,d6", "move.b\td6,G_I",
                   "lsr.b\t#1,d7"):
            self.emit(ln)
        self.define("C", ("x",), ("cc",))
        self.define("N", ("r", "d3"))
        self.define("Z", ("r", "d4"))
        self.define("V", ("m", "G_V"))
        self.stats["full-flag materialization"] += 1


def union(a: Effect, b: Effect) -> Effect:
    return Effect(a.regs | b.regs, a.ccr or b.ccr, a.x or b.x, a.state | b.state,
                  a.calls or b.calls)


def preserve(fs: State, protect: dict[str, Effect], emit) -> None:
    """Save every flag of `protect` whose places the effect named with it would all clobber:
    CCR-held ones first, by Scc, which keeps the CCR; then the rest."""
    mv = Mover(fs, emit)
    todo = [f for f in TRACKED if f in protect and fs.has(f)
            and not any(survives(p, protect[f]) for p in fs.loc[f])]
    if not todo:
        return
    # a save by a register move or subx clobbers the CCR: protect CCR-held flags against it
    ccr_held = [f for f in TRACKED if f in protect and fs.has(f)
                and all(p[0] in ("n", "z", "v", "cc", "cci") for p in fs.loc[f])]
    order = [f for f in TRACKED if f in todo or f in ccr_held]
    order.sort(key=lambda f: 0 if f in ccr_held else 1)
    worst = Effect(frozenset(), True, False)
    for f in order:
        mv.save(f, union(protect.get(f, Effect()), worst) if f in ccr_held else protect[f])


def lower(i: Insn, ctx: Ctx, fs_in: State | None = None) -> Lowered:
    """The 68000 lines of one instruction from the flag state fs_in (canonical for every
    flag when None)."""
    try:
        return _lower(i, ctx, fs_in)
    except chips.ChipError as e:
        raise LowerError(f"${i.addr:04X}: {i.text()}: {e}") from None


def _lower(i: Insn, ctx: Ctx, fs_in: State | None) -> Lowered:
    fs_in = fs_in if fs_in is not None else State.canonical(TRACKED)
    keep = (ctx.live - writes(i)) & set(TRACKED)
    if ctx.os_entry and ctx.mode == "program":
        keep = frozenset()          # an OS service returns every flag as the OS leaves it (T8)
    extra: dict[str, Effect] = {}
    last_err = None
    for _ in range(4):
        dry = Body(i, ctx, fs_in.copy(), strict=False)
        try:
            dry.run()
        except FlagError:
            pass
        protect = dict(extra)
        for f in keep:
            protect[f] = union(protect.get(f, Effect()), dry.k)
        for f, k in dry.reads:
            protect[f] = union(protect.get(f, Effect()), k)
        fs = fs_in.copy()
        saves: list[str] = []
        preserve(fs, protect, lambda ln: (saves.append("\t" + ln), fs.apply(effects("\t" + ln))))
        real = Body(i, ctx, fs, strict=True)
        try:
            real.run()
        except FlagError as e:
            last_err = e
            for f, k in real.reads:
                extra[f] = union(extra.get(f, Effect()), k)
            for f in keep:
                extra[f] = union(extra.get(f, Effect()), real.k)
            continue
        missing = [f for f in keep if not real.fs.has(f)]
        if missing and real.falls:
            last_err = FlagError(f"{'/'.join(missing)} lost")
            for f in missing:
                extra[f] = union(extra.get(f, Effect()), real.k)
            continue
        if real.falls and not writes(i) <= real.defined and not ctx.os_entry:
            raise LowerError(f"${i.addr:04X}: {i.text()}: the lowering leaves "
                             f"{'/'.join(sorted(writes(i) - real.defined))} undefined")
        real.fs.keep_only(ctx.live)
        if real.falls:
            gone = [f for f in ctx.live if not real.fs.has(f)]
            if gone:
                raise LowerError(f"${i.addr:04X}: {i.text()}: {'/'.join(gone)} live after it "
                                 f"and nowhere ({real.fs.text()})")
        st = Counter(real.stats)
        st["flag save"] += sum(1 for s in saves if s.strip())
        return Lowered(saves + real.out, real.cold, real.fs, st, real.falls)
    raise LowerError(f"${i.addr:04X}: {i.text()}: the flags do not settle ({last_err})")
