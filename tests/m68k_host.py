#!/usr/bin/env python3
"""The whole generated program on the host 68000 core (`make test-host`,
docs/translator-design.md "Tests", T13 "Sync points").

One tape's reference run with `--trace host` (docs/reference-loop.md) gives the sync log,
`host-sync.txt` (every interrupt and dumped state, as a guest PC and the ordinal of its execution
since the previous event, with the registers and the CRC-32 of each 4 KB block of RAM), and the
chip accesses in order, `host-io.bin`. From a dumped state (`boot-loader` or `game-entry`) the run
goes on to the last dumped state of the log:

- **Guest code** runs only as the generated program: both images exactly as `make gen` emits
  them, assembled with the runtime entries as stubs (tests/m68k_blocks.py `Program`), on the host
  68000 core in its program mode (tests/m68k_core.py: odd addresses, 68000 instructions only,
  exceptions, no write into the code).
- **The runtime stub** is the OS ROM itself, run on the host 6502 core (docs/cpu-oracle.md), which
  shares the 64 KB of guest memory with the 68000 side: the OS entries (`os_siov`, `os_setvbv`,
  `os_xitvbv`), the NMI and IRQ entries and everything the ROM runs from them. Control passes to
  the generated program where the ROM transfers into RAM: an RTS returns from an OS call (to the
  JSR's next instruction, checked), an RTI to the interrupted 68000 context (its PC, A, X, Y and S
  checked), a JMP (abs) enters a handler, which returns natively to the delivery (T13).
- **The chips** are the reference's accesses replayed: every chip read of either side takes the
  next access of `host-io.bin`, and every write is checked against it, with its address, its
  direction, the instruction it belongs to and, on the 68000 side's per-register entries, its PC.
  An inline register (T8, chips.INLINE), which the program has at its guest address, is
  replayed from the memory hook the same way, with the PC of the lowering it is in, and a read's
  value put in the byte before the read. At each event every access before it must have been
  made. A mismatch is a loud stop.
- **Interrupts** are delivered at the reference's points: the hook at the label of the
  interrupted guest instruction fires on the given visit (or the 6502 core reaches the PC on it).
  The delivery runs inside that hook (`Host`): it saves the CPU context whole and the state
  bytes, pushes the guest frame (the PC exactly; P is the reference's, after D and I are
  checked, since the dead flags have no place, T6), runs the ROM's entry and what follows as
  nested runs, and restores the context when the interrupted context is returned to. A guest
  instruction that emits no code shares the next one's label (a CLC before an RTS): one run of
  the label is a visit of each, and an event at the later one is taken there only if the ones
  folded before it change nothing but C or V.
- **The monitor** (T13, "The host monitor") checks every 68000 access to guest memory: in main
  code no second touch of the interrupt footprint after an interruptible boundary in one guest
  instruction's lowering, inside a handler no store outside the footprint and page one, and
  nowhere a read of page one an interrupt's frame or pushes may have written below its S. An
  RTS at depth 0 reads no guest memory on the 68000 (T10), but the 6502's reads S+1 and S+2 and
  the native return is right only while they hold what the JSR pushed: the monitor checks them
  as read at the lowering's `lea`, after any interrupt delivered there. One code hook, on every
  instruction, runs it and dispatches the stubs and the labels the events watch
  (docs/m68k-core.md).
- **The stress run** (`--stress SEED`, T13, "The stress run") delivers each NMI the reference
  takes in translated code after a drawn number of 68000 instructions, or before the first cut
  (a guest-memory operand, a write of rt_intena, a stub, a watched label), with the stub given
  the recorded point's A, X and Y and the moved context restored whole.
- **Flags into the OS:** an OS entry gets the flags live at its site (T6, T8); the others are
  whatever the 68000 left. The 6502 side carries them as not passed, through PHP and interrupt
  frames on the stack, until the ROM writes them: a ROM instruction that reads one, or any read
  of a pushed copy other than PLP and RTI, is a loud stop, and no event compares one.

Compared at every event: A, X, Y (bits 8-15 zero) and S; on the 68000 side D and I, and at a
leader the flags its code reads before writing them within its routine (T6's `Flags`; a flag a
routine only passes through to a caller is compared at the caller's leaders), in their homes; on
the 6502 side all of P but the flags not passed; the RAM's 12 block CRCs with page one at and
below S zeroed (T13); INTENA's master bit set and S in page one. At each dumped state also the
whole RAM against the dump's `ram.bin`. The first difference ends the run.

Coverage, over the run's interval (the difference of the start and last states' `coverage.bin`,
which exclude a state's own instruction, as its event does):
every RAM instruction start the reference ran must be a translated instruction (none executed
but unclassified; no HLE row exists); the translated instructions the host ran must be the
reference's RAM starts exactly, and the OS instructions the 6502 core ran its ROM starts.
"""

from __future__ import annotations

import argparse
import bisect
import ctypes
import random
import re
import struct
import sys
import zlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
import m68k_blocks as B  # noqa: E402
import m68k_core as M  # noqa: E402
import m68k_diff as D  # noqa: E402
import m6502_diff as X  # noqa: E402
from translator import chips, image, irq  # noqa: E402
from translator.decode import decode  # noqa: E402
from translator.flow import rw  # noqa: E402
from translator.sem import lift  # noqa: E402
from translator.flags import TRACKED  # noqa: E402
from translator.ir import FLAG_BIT  # noqa: E402

EVENT = re.compile(r"^(nmi|irq|brk|state (\S+)) pc=\$([0-9A-F]{4}) visit=(\d+) a=\$(..) x=\$(..) "
                   r"y=\$(..) s=\$(..) p=\$(..) instructions=(\d+) frame=(\d+) crc=(\S+)$")
IO = struct.Struct("<IHHBB")
VECTOR = {"nmi": 0xFFFA, "irq": 0xFFFE}
FLAG_ONLY = {0x18, 0x38, 0xB8, 0xEA}       # CLC, SEC, CLV, NOP
START_IMAGE = {"boot-loader": "boot", "game-entry": "game"}
BUDGET = 20_000_000              # 68000 blocks between two events before a loud stop
OS_STEPS = 5_000_000             # 6502 instructions between two transfers into RAM
HANDLER_GAP = 0x40               # native bytes between an interrupted context and its handler
CLEAR = D.STUB - 0x10             # two nops: the run that clears a nested run's stop
SCRATCH = ("d5", "d6", "d7", "a0", "a1", "a2", "a3", "a5")
STRESS_MAX = 63                  # the stress run: at most this many 68000 instructions late (T13)
# A memory operand's base register, and an absolute address (capstone's operand text)
MEM_BASE = re.compile(r"\((a[0-7]|sp|pc)\b")
ABS_ADDR = re.compile(r"\$([0-9a-f]+)\.[lw]\b")
NOT_ACCESS = ("lea", "pea", "jmp", "jsr")
PLANTS = ("monitor-split", "monitor-store", "monitor-dead", "stress-temps")


class HostError(Exception):
    pass


@dataclass
class Event:
    kind: str           # nmi, irq, brk, state
    name: str
    pc: int
    visit: int
    a: int
    x: int
    y: int
    s: int
    p: int
    instructions: int   # retired before the event
    frame: int
    crc: list[int]

    def where(self) -> str:
        return (f"{self.name or self.kind} at ${self.pc:04X} (visit {self.visit}, frame "
                f"{self.frame}, instruction {self.instructions})")


def load_events(path: Path) -> list[Event]:
    out = []
    for k, ln in enumerate(path.read_text().splitlines(), 1):
        m = EVENT.match(ln)
        if not m:
            raise HostError(f"{path}:{k}: not a sync record: {ln[:80]}")
        kind = m.group(1).split()[0]
        a, x, y, s, p = (int(m.group(j), 16) for j in range(5, 10))
        out.append(Event(kind, m.group(2) or "", int(m.group(3), 16), int(m.group(4)), a, x, y,
                         s, p, int(m.group(10)), int(m.group(11)),
                         [int(c, 16) for c in m.group(12).split(",")]))
    return out


class Io:
    """host-io.bin, read in order, one instruction's accesses at a time."""

    def __init__(self, path: Path, first: int):
        self.data = path.read_bytes()
        self.n = len(self.data) // IO.size
        lo, hi = 0, self.n
        while lo < hi:                       # the first access of instruction `first`
            mid = (lo + hi) // 2
            if IO.unpack_from(self.data, mid * IO.size)[0] < first:
                lo = mid + 1
            else:
                hi = mid
        self.k = lo
        self.used = 0
        self.last = first - 1                # the instruction of the last access made

    def peek(self) -> int | None:
        """The next access's instruction count."""
        return IO.unpack_from(self.data, self.k * IO.size)[0] if self.k < self.n else None

    def group(self) -> tuple[int, int, list[tuple[int, int, int]]]:
        """The next instruction's accesses: (instruction, PC, [(write, address, value)])."""
        if self.k >= self.n:
            raise HostError("the reference made no further chip access")
        insn, pc, addr, w, v = IO.unpack_from(self.data, self.k * IO.size)
        recs = [(w, addr, v)]
        self.k += 1
        while self.k < self.n:
            i2, p2, a2, w2, v2 = IO.unpack_from(self.data, self.k * IO.size)
            if i2 != insn:
                break
            recs.append((w2, a2, v2))
            self.k += 1
        self.used += len(recs)
        self.last = insn
        return insn, pc, recs


@dataclass
class Ctx68:
    """A 68000 context an interrupt stopped inside its block: the CPU context saved whole (the
    lazy condition codes included), its guest registers, state bytes and PC."""
    uc: object
    regs: dict
    state: bytes
    pc: int


@dataclass
class OsCall:
    """A JSR into the OS in progress: where the native jsr returns, and the guest return."""
    regs: dict
    state: bytes
    native_ret: int
    a7: int
    ret: int


@dataclass
class Handler:
    """A translated handler the ROM entered, on its own native frame."""
    sp: int
    pc: int


@dataclass
class Resumed:
    ctx: Ctx68


REGS68 = tuple(f"d{k}" for k in range(8)) + tuple(f"a{k}" for k in range(8)) + ("sr",)


def rts_lowering(b: bytes) -> bool:
    """b starts a depth-0 RTS lowering (T10): [lea n(a5),a5 | addq.l #n,a5] then
    [lea 2(a4),a4 | addq.l #2,a4] then rts."""
    w = int.from_bytes(b[:2], "big")
    if w == 0x4BED:
        b = b[4:]
    elif w & 0xF1FF == 0x508D:
        b = b[2:]
    return b.startswith(bytes.fromhex("49ec00024e75")) or b.startswith(bytes.fromhex("548c4e75"))


class Host:
    """The run. Interrupts and states are taken inside the hook at their label: Unicorn keeps
    the 68000's condition codes lazily inside a block, and neither a register read there nor a
    stop and restart keeps them (MEASURED: SR reads $2700 after a `cmpi.b` that set Z; only X is
    kept). So the hook saves the CPU context whole, runs the delivery as nested runs, restores
    the context and lets the block go on. A run stops only at a stub, which a jsr, jmp or rts
    reaches at the start of a block."""

    def __init__(self, pg: B.Program, ref: Path, start: str, seed: int, late: bool = False,
                 stress: int | None = None, plant: str | None = None):
        self.pg, self.ref, self.start_name = pg, ref, start
        self.rng = random.Random(seed)
        self.late = late                       # the sync control: every NMI a visit late
        events = load_events(ref / "host-sync.txt")
        k = next((j for j, e in enumerate(events) if e.kind == "state" and e.name == start), None)
        if k is None:
            raise HostError(f"{ref}: no state {start} in host-sync.txt")
        self.start_ev = events[k]
        # to the last dumped state (the reference runs on a frame or two to draw its images)
        end = max((j for j, e in enumerate(events) if e.kind == "state"), default=k)
        self.events = events[k + 1:end + 1]
        if not self.events:
            raise HostError(f"{ref}: no state after {start}")
        self.io = Io(ref / "host-io.bin", self.start_ev.instructions + 1)
        self.counts = Counter()
        self.k = 0
        self.count = 0
        self.ctx: list = []
        self.os_pcs: set[int] = set()
        # The flags the 6502 side holds that the translator does not pass: an OS entry gets
        # only the flags live at its site (T6, T8), so the others are the 68000's leftovers.
        # The ROM must write each before it reads it (a loud stop otherwise), and no event
        # compares one before then. A copy of P on the stack (PHP, an interrupt's frame)
        # carries the set, keyed by its stack byte, and PLP or RTI takes it back from there;
        # any other read of such a byte is a loud stop.
        self.taint: frozenset = frozenset()
        self.end_at: int | None = None          # the label the run ended at (a state)
        self.php_unread = True                  # False: the taint-php control
        self.pushed: dict[int, tuple[int, frozenset]] = {}     # stack byte -> (P, its set)
        self.rom_rw: dict[int, tuple] = {}
        self.error: HostError | None = None
        self.finished = False
        self.contexts: list = []               # saved CPU contexts, one per nesting depth
        self.depth = 0
        # the guest memory, shared: the 6502 core's 64 KB, mapped into the 68000 core
        o = self.o = X.Oracle()
        self.mem = (ctypes.c_ubyte * 0x10000).from_address(o.mem)
        for a in range(chips.CHIP_PAGE[0], chips.CHIP_PAGE[1] + 1):
            o.lib.a8_hardware(a, 1)
        c = self.c = M.Core(program=True)
        c.map(0, 0x100000)
        c.e.map_ptr(D.GUEST, 0x10000, o.mem)
        c.map(D.CODE, 0x400000)
        c.write(D.CODE, pg.code)
        c.code = (D.CODE, D.CODE + len(pg.code))
        c.write(B.NATIVE_TOP, D.NATIVE.to_bytes(4, "big"))
        c.write(D.INTENA, b"\xc0\x00")
        c.write(CLEAR, b"\x4e\x71\x4e\x71")
        self.stub_name = {a: n for n, a in pg.stub_at.items()}
        for n, a in pg.stub_at.items():
            c.write(a, b"\x4e\x75\x4e\x71")         # rts; nop
            c.stubs[a] = self.guard(self.stub_fn(n))
        # guest (image, address) -> host addresses of its labels (an RTS emitted twice has two)
        self.hosts: dict[tuple[str, int], list[int]] = {}
        for h, ls in pg.labels_at.items():
            for n, a, _d2 in ls:
                self.hosts.setdefault((n, a), []).append(h)
        # Every label an event of the log names is hooked before the run: adding a hook means
        # dropping translated blocks, and dropping the block that runs restarts it at the PC
        # without its lazy condition codes (MEASURED: a BNE after the hook went the other way).
        self.want: set[int] = set()            # the labels of the next event's PC
        # A host address carries the labels of every guest PC folded into it (a CLC emits
        # nothing and its C comes home in the RTS after it): it is hooked once, and one run of
        # it is one visit of each of its PCs (see fold()).
        hooked: set[int] = set()
        for pc in sorted({e.pc for e in self.events if e.pc < image.RAM_END}):
            hs = [h for n in image.IMAGES for h in self.hosts.get((n, pc), [])]
            if not hs:
                raise HostError(f"the reference's event at ${pc:04X} has no label")
            for h in hs:
                if h not in hooked:
                    hooked.add(h)
                    c.stubs[h] = self.guard(self.at_label)
        self.counts["labels hooked"] = len(c.stubs) - len(pg.stub_at)
        self.label_starts = sorted(pg.labels_at)
        self.stop_reason: tuple | None = None
        self.sr = 0x2700
        self.plant = plant
        self.monitor_init(hooked)
        # the stress run (T13): an NMI drawn late, pending until its boundary
        self.stress = random.Random(stress) if stress is not None else None
        self.pend: Event | None = None
        self.pend_at = 0
        self.pend_k = 0
        self.pend_n = 0
        self.pend_fresh = False
        self.cuts: dict[int, bool] = {}

    # -- the host monitor and the stress run (T13) -------------------------------------
    def monitor_init(self, hooked: set[int]) -> None:
        """The footprint, page one's dead bytes and the hooks that check every access."""
        c, pg = self.c, self.pg
        self.fp = bytearray(0x10000)
        for lo, hi, _what in irq.footprint(pg.prog):
            self.fp[lo:hi + 1] = b"\x01" * (hi - lo + 1)
        if self.plant == "monitor-split":            # every RAM byte but page one
            self.fp[0:0x100] = b"\x01" * 0x100
            self.fp[0x200:image.RAM_END] = b"\x01" * (image.RAM_END - 0x200)
        if self.plant == "monitor-store":
            self.fp[0x02A8] = 0
        # The boot image's code runs before the game's image is loaded, so no game handler can
        # come in it: its touches are of the runtime's own interrupt writes alone
        self.fp_boot = bytearray(0x10000)
        for lo, hi, _what in irq.RUNTIME_WRITES:
            self.fp_boot[lo:hi + 1] = b"\x01" * (hi - lo + 1)
        boot = [h for h, ls in pg.labels_at.items() if any(n == "boot" for n, _a, _d in ls)]
        game = [h for h, ls in pg.labels_at.items() if any(n == "game" for n, _a, _d in ls)]
        if boot and max(boot) > min(game):
            raise HostError("the boot image's code is not all below the game's")
        self.boot_code = (min(boot), min(game) - 1) if boot else (1, 0)
        self.dead = bytearray(0x100)
        self.p1_irq: set[int] = set()       # page-one bytes the 68000 stored in an interrupt
        self.fp_touched = self.fp_open = False
        self.intena_on = True
        self.cur = 0
        self.label_set = set(pg.labels_at)
        self.inline_at = set(chips.inline_at().values())   # T8's inline registers
        # each depth-0 RTS lowering (T10): at a label, the guest clock's lea n(a5),a5 if any,
        # then lea 2(a4),a4; rts (vasm's optimiser writes either lea as an addq)
        self.rts_at = {h for h in pg.labels_at if rts_lowering(pg.code[h - D.CODE:][:10])}
        if not self.rts_at:
            raise HostError("no depth-0 RTS lowering found for the monitor (T10)")
        self.stub_addrs = set(pg.stub_at.values())
        self.hooked = hooked
        U = M.U

        # The one code hook: the monitor, the stress run's pending NMI, then the stubs and the
        # labels the events watch. Two code hooks on one instruction do not keep their order
        # around a nested run inside the first (MEASURED: a label's hook missed its visit after
        # a delivery inside a hook on every instruction), so nothing else hooks code.
        @U.CODE_CB
        def code(h, addr, size, user):
            self.cur = addr
            if addr in self.label_set:
                self.fp_touched = self.fp_open = False
            elif self.fp_touched and self.intena_on:
                self.fp_open = True
            if self.pend is not None and self.error is None:
                try:
                    self.stress_step(addr)
                except HostError as e:
                    self.error = e
                except Exception as e:                       # noqa: BLE001
                    self.error = HostError(f"{type(e).__name__}: {e}")
            if self.error is not None or self.finished:
                M.U.uc.uc_emu_stop(self.c.e.h)
                return
            f = c.stubs.get(addr)
            if f is not None and c.fault is None:
                c.at = addr
                if f(c):
                    c.reached = addr
                    M.U.uc.uc_emu_stop(c.e.h)
            if addr in self.rts_at and self.error is None:
                # after any interrupt delivered here: S+1 and S+2 must be live (T10, T13)
                top = (self.c.r("a4") - D.GUEST - 0x100) & 0xFF
                for b in (top, (top + 1) & 0xFF):
                    self.counts["monitor: page-one reads"] += 1
                    if self.dead[b]:
                        self.monitor_fail(f"an RTS's read of ${0x100 + b:04X}, page one below "
                                          f"the S an interrupt came at, which its frame and "
                                          f"pushes may have written (T13)")
                        return

        @U.MEM_CB
        def mem(h, kind, addr, size, value, user):
            if self.error is not None:
                return True
            write = kind == 17                       # UC_MEM_WRITE
            for b in range(addr - D.GUEST, addr - D.GUEST + size):
                if b in self.inline_at:
                    try:
                        self.inline_access(b, write, value)
                    except HostError as e:
                        self.error = e
                        M.U.uc.uc_emu_stop(self.c.e.h)
                    continue
                if 0x100 <= b < 0x200:
                    if write:
                        self.dead[b - 0x100] = 0
                        if self.depth:
                            self.p1_irq.add(b - 0x100)
                    else:
                        self.counts["monitor: page-one reads"] += 1
                        if self.dead[b - 0x100]:
                            self.monitor_fail(f"a read of ${b:04X}, page one below the S an "
                                              f"interrupt came at, which its frame and "
                                              f"pushes may have written (T13)")
                    continue
                if self.depth == 0:
                    if self.fp[b] and (self.fp_boot[b] or not
                                       self.boot_code[0] <= self.cur <= self.boot_code[1]):
                        self.counts["monitor: footprint touches"] += 1
                        if self.fp_open:
                            self.monitor_fail(f"a second touch of the footprint (${b:04X}) "
                                              f"after an interruptible boundary in one guest "
                                              f"instruction's lowering (T13)")
                        self.fp_touched = True
                elif write:
                    self.counts["monitor: handler stores"] += 1
                    if not self.fp[b] and b < image.RAM_END:
                        self.monitor_fail(f"a handler's store to ${b:04X}, outside the "
                                          f"interrupt footprint (T13)")
            return True

        @U.MEM_CB
        def intena(h, kind, addr, size, value, user):
            if addr == D.INTENA and size == 2:
                self.intena_on = value & 0xC000 == 0xC000
            return True

        self.hooks = (code, mem, intena)              # kept alive with the run
        c.e.hook(U.HOOK_CODE, code)
        c.e.hook_range(U.HOOK_MEM_READ | U.HOOK_MEM_WRITE, mem, D.GUEST, D.GUEST + 0xFFFF)
        c.e.hook_range(U.HOOK_MEM_WRITE, intena, D.INTENA, D.INTENA + 1)

    def monitor_fail(self, why: str) -> None:
        self.error = HostError(f"monitor: {why}, at {self.near(self.cur)} (${self.cur:x})")
        M.U.uc.uc_emu_stop(self.c.e.h)

    def is_cut(self, addr: int) -> bool:
        """The stress run's cut: an instruction a moved NMI must come before (T13)."""
        v = self.cuts.get(addr)
        if v is None:
            insn = next(self.c.md.disasm(self.c.read(addr, 10), addr, 1), None)
            v = insn is None or self.cut_insn(insn.mnemonic, insn.op_str)
            self.cuts[addr] = v
        return v

    @staticmethod
    def cut_insn(mnemonic: str, ops: str) -> bool:
        if mnemonic.split(".")[0] in NOT_ACCESS:
            return False
        if any(m.group(1) not in ("a4", "a7", "sp", "pc") for m in MEM_BASE.finditer(ops)):
            return True
        for m in ABS_ADDR.finditer(ops):
            a = int(m.group(1), 16)
            if D.INTENA <= a <= D.INTENA + 1 or D.GUEST <= a < D.GUEST + 0x10000:
                return True
        return False

    def stress_step(self, addr: int) -> None:
        """Before the instruction at addr, with an NMI pending: deliver it here at its drawn
        boundary or before a cut."""
        if self.pend_fresh:
            self.pend_fresh = False
            if addr == self.pend_at:
                return                       # the label's own instruction, not yet run
        self.pend_n += 1
        if self.pend_n >= self.pend_k or addr in self.stub_addrs or addr in self.hooked \
                or self.is_cut(addr):
            self.flush(addr)

    def flush(self, addr: int) -> bool:
        """Deliver the pending NMI before the instruction at addr."""
        ev, self.pend = self.pend, None
        n = self.pend_n
        self.counts["stress: NMIs moved" if n else "stress: NMIs at their point"] += 1
        self.counts["stress: instructions moved"] += n
        if addr not in self.label_set:
            self.counts["stress: NMIs inside a lowering"] += 1
        return self.interrupt68(ev, addr, moved=bool(n))

    def guard(self, fn):
        """A hook callback: a HostError (or any other) ends the run loudly, from any depth."""
        def call(core) -> bool:
            if self.error is not None or self.finished:
                return True
            try:
                if self.pend is not None and self.flush(core.at):
                    return True
                return fn(core)
            except HostError as e:
                self.error = e
            except Exception as e:                       # noqa: BLE001
                self.error = HostError(f"{type(e).__name__}: {e}")
            return True
        return call

    # -- the guest state -----------------------------------------------------------------
    def s68(self) -> int:
        s = self.c.r("a4") - (D.GUEST + 0x101)
        if not 0 <= s <= 0xFF:
            raise HostError(f"a4 left page one (S = {s:#x}; T4)")
        return s

    def p68(self) -> int:
        """P from the canonical homes (T6) and the state bytes; C is X, which Unicorn keeps."""
        c = self.c
        st = c.read(D.STATE, 3)
        return ((0x80 if c.r("d3") & 0x80 else 0) | (0x40 if st[0] else 0) | 0x20
                | (0x08 if st[1] else 0) | (0x04 if st[2] else 0)
                | (0x02 if c.r("d4") & 0xFF == 0 else 0) | (1 if c.r("sr") & 0x10 else 0))

    def set68(self, a: int, x: int, y: int, s: int, p: int) -> None:
        """The guest registers and P into the 68000's registers, flags canonical (T6)."""
        c, rng = self.c, self.rng
        c.w("d0", rng.getrandbits(24) << 8 | a)
        c.w("d1", rng.getrandbits(16) << 16 | x)
        c.w("d2", rng.getrandbits(16) << 16 | y)
        c.w("d3", rng.getrandbits(24) << 8 | (0x80 if p & 0x80 else 0) | rng.getrandbits(7))
        c.w("d4", rng.getrandbits(24) << 8 | (0 if p & 0x02 else rng.randrange(1, 256)))
        for r in SCRATCH:
            c.w(r, rng.getrandbits(32) & ~1)
        c.w("a4", D.GUEST + 0x101 + s)
        c.w("a6", D.A6)
        c.e.write(D.STATE, bytes([rng.getrandbits(7) + 1 if p & 0x40 else 0,
                                  0xFF if p & 0x08 else 0, 0xFF if p & 0x04 else 0]))
        self.sr = 0x2700 | (0x10 if p & 1 else 0) | rng.getrandbits(4)

    def save68(self) -> tuple[dict, bytes]:
        return {r: self.c.r(r) for r in REGS68}, self.c.read(D.STATE, 3)

    def restore68(self, regs: dict, state: bytes) -> None:
        """At the start of a block (an OS call's return): the registers as saved, and SR
        rebuilt from X alone, which the canonical flags need (T6)."""
        for r in REGS68:
            if r != "sr":
                self.c.w(r, regs[r])
        self.sr = 0x2700 | regs["sr"] & 0x10
        self.c.e.write(D.STATE, state)

    def ram(self, s: int) -> bytearray:
        m = bytearray(ctypes.string_at(self.o.mem, 0xC000))
        m[0x100:0x100 + s + 1] = bytes(s + 1)
        return m

    # -- events ------------------------------------------------------------------------
    def event(self) -> Event | None:
        return self.events[self.k] if self.k < len(self.events) else None

    def arm(self) -> None:
        """The labels of the next event's PC (an OS PC is counted by the 6502 loop)."""
        self.count = 0
        self.want = set()
        self.c.budget = BUDGET
        ev = self.event()
        if ev is None:
            self.finished = True
            return
        if ev.pc >= image.RAM_END:
            return
        self.want = {h for n in image.IMAGES for h in self.hosts.get((n, ev.pc), [])}

    def target(self, ev: Event) -> int:
        if self.late and ev.kind == "nmi":
            return ev.visit + 1
        return ev.visit

    def at_label(self, core) -> bool:
        """The hook at a label: count the visit; on the event's visit, take the event here."""
        h = core.at
        if h not in self.want:
            return False
        self.count += 1
        ev = self.event()
        if self.count != self.target(ev):
            return False
        if self.late and ev.kind == "nmi":
            self.counts["late"] += 1
        self.fold(ev, h)
        self.compare68(ev, h)
        self.k += 1
        self.arm()
        nxt = self.event()
        if nxt is not None and h in self.want and nxt.pc >= ev.pc:
            # the code at h runs after the event without its hook firing again; the reference
            # counts that run as the next event's first visit when it reaches the next PC
            # (a PC folded into h before the event's is not run again)
            self.count = 1
        if ev.kind == "state":
            if self.finished:
                self.end_at = h
            return self.finished
        if ev.kind == "brk":
            raise HostError(f"{ev.where()}: the reference ran a BRK")
        if self.stress is not None and ev.kind == "nmi":
            k = self.stress.randint(0, STRESS_MAX)
            if k and not self.is_cut(h):
                self.pend, self.pend_at, self.pend_k, self.pend_n = ev, h, k, 0
                self.pend_fresh = True
                return False
            self.counts["stress: NMIs at their point"] += 1
        return self.interrupt68(ev, h)

    def fold(self, ev: Event, h: int) -> None:
        """An event at a PC folded into h after its first is taken at h: the instructions
        before it emitted no code, and they may only be ones that change C or V alone (CLC,
        SEC, CLV, NOP), which the comparison then does not read; a loud stop otherwise."""
        pcs = sorted(a for n, a, _d2 in self.pg.labels_at[h])
        before = [a for a in pcs if a < ev.pc]
        if not before:
            return
        ops = {a: self.mem[a] for a in before}
        if any(v not in FLAG_ONLY for v in ops.values()):
            raise HostError(f"{ev.where()}: the event is folded after "
                            + ", ".join(f"${a:04X} (opcode ${v:02X})" for a, v in ops.items())
                            + ", which are not flag-only")
        n = next(n for n, a, _d2 in self.pg.labels_at[h] if a == ev.pc)
        if ev.pc in self.pg.leaders[n]:
            raise HostError(f"{ev.where()}: the event is at a leader folded into "
                            f"${before[0]:04X}: its live flags have no point to be read")
        self.counts["folded events"] += 1

    def interrupt68(self, ev: Event, h: int, moved: bool = False) -> bool:
        """Deliver an interrupt to the 68000 context stopped at label h, inside its block."""
        c = self.c
        if self.depth >= len(self.contexts):
            self.contexts.append(c.e.context())
        uc = self.contexts[self.depth]
        c.e.save(uc)
        regs, state = self.save68()
        if moved:
            # moved by the stress run: the stub gets the recorded point's A, X and Y (the ROM
            # stores A into NMIRES; the handlers only save and restore them, T13), and the
            # moved context comes back whole from the saved one
            regs = dict(regs, d0=regs["d0"] & ~0xFF | ev.a, d1=regs["d1"] & ~0xFF | ev.x,
                        d2=regs["d2"] & ~0xFF | ev.y)
        s = self.s68()
        page1 = bytes(self.mem[0x100:0x200])
        watch = (self.fp_touched, self.fp_open)
        self.push_frame(s, ev.pc, ev.p)
        self.taint = frozenset()                # the handler runs with the reference's P
        self.push_taint(0x100 + ((s - 2) & 0xFF))
        me = Ctx68(uc, regs, state, ev.pc)
        self.ctx.append(me)
        self.depth += 1
        try:
            self.drive(("6502", X.Regs(self.vector(ev.kind), regs["d0"] & 0xFF,
                                       regs["d1"] & 0xFF, regs["d2"] & 0xFF, (s - 3) & 0xFF,
                                       ev.p | 0x04)), me)
        finally:
            self.depth -= 1
        if self.error is not None or self.finished:
            return True
        # page one below the interrupted S: the frame, the dispatch's A, X and Y, and whatever
        # the interrupt stored there is dead to the interrupted code (T13)
        now = bytes(self.mem[0x100:0x200])
        top = s + 1 if self.plant == "monitor-dead" else s
        for b in range(0, top + 1):
            if b >= s - 5 or now[b] != page1[b] or b in self.p1_irq:
                self.dead[b] = 1
        if not self.depth:
            self.p1_irq.clear()
        self.fp_touched, self.fp_open = watch
        c.e.write(D.STATE, state)
        c.e.restore(uc)
        if self.plant == "stress-temps":           # the T4 scratch registers, not saved
            for r in ("d6", "d7", "a0", "a1"):
                c.w(r, self.rng.getrandbits(32) & ~1)
        self.stop_reason = None
        return False

    def compare(self, ev: Event, regs: tuple[int, int, int, int], flags: dict[str, int],
                world: str) -> None:
        bad = []
        for nm, want, got in zip("AXYS", (ev.a, ev.x, ev.y, ev.s), regs):
            if want != got:
                bad.append(f"{nm} reference ${want:02X} host ${got:02X}")
        for f, v in sorted(flags.items()):
            if v != ev.p >> FLAG_BIT[f] & 1:
                bad.append(f"{f} reference {ev.p >> FLAG_BIT[f] & 1} host {v}")
        ram = self.ram(ev.s)
        crc = [zlib.crc32(ram[b * 0x1000:(b + 1) * 0x1000]) for b in range(12)]
        if crc != ev.crc:
            blocks = [f"${b * 0x1000:04X}" for b in range(12) if crc[b] != ev.crc[b]]
            bad.append(f"RAM differs in the 4 KB blocks at {', '.join(blocks)}")
        if ev.kind == "state":
            dump = bytearray((self.ref / ev.name / "ram.bin").read_bytes()[:0xC000])
            dump[0x100:0x100 + ev.s + 1] = bytes(ev.s + 1)
            diff = [a for a in range(0xC000) if dump[a] != ram[a]]
            if diff:
                bad.append("RAM against the dump: " + ", ".join(
                    f"${a:04X} reference ${dump[a]:02X} host ${ram[a]:02X}" for a in diff[:6])
                    + (f" (+{len(diff) - 6})" if len(diff) > 6 else ""))
            self.counts["states compared"] += 1
        nxt = self.io.peek()
        if nxt is not None and nxt <= ev.instructions:
            bad.append(f"the reference's chip accesses from instruction {nxt} on are unmade")
        if self.io.last > ev.instructions:
            bad.append(f"the host made the reference's chip access of instruction "
                       f"{self.io.last}, after this event")
        if bad:
            raise HostError(f"{ev.where()} on the {world} side: " + "; ".join(bad))
        self.counts[f"{ev.kind} events"] += 1

    def compare68(self, ev: Event, host: int) -> None:
        c = self.c
        x, y = c.r("d1") & 0xFFFF, c.r("d2") & 0xFFFF
        if x > 0xFF or y > 0xFF:
            raise HostError(f"{ev.where()}: X or Y has bits 8-15 set (T4)")
        if int.from_bytes(c.read(D.INTENA, 2), "big") != 0xC000:
            raise HostError(f"{ev.where()}: INTENA's master bit is clear (T13)")
        st = c.read(D.STATE, 3)
        flags = {"D": int(st[1] != 0), "I": int(st[2] != 0)}
        # At a leader, the flags its code reads before writing them, within its routine (T6's
        # Flags). The emitter's liveness (Live) adds the flags a routine only passes through to
        # the callers that need them; a caller that does not need one leaves it unset, so
        # those are compared at that caller's own leaders, where its code reads them.
        for n, a, d2 in self.pg.labels_at[host]:
            if a == ev.pc and a in self.pg.leaders[n] and not d2:
                live = self.pg.prog.live[n].fl.live_in.get(a, frozenset()) & set(TRACKED)
                p = self.p68()
                flags.update({f: p >> FLAG_BIT[f] & 1 for f in live})
                self.counts["leader flags compared"] += bool(live)
                break
        self.compare(ev, (c.r("d0") & 0xFF, x, y, self.s68()), flags, "68000")

    # -- the 68000 side ----------------------------------------------------------------
    def stub_fn(self, name: str):
        if name == D.L.PM_STORE:
            def pm_store(core):
                self.counts["rt_pm_store calls"] += 1
                return False
            return pm_store
        if name == D.L.KEEP:
            def keep(core):
                self.counts["rt_keep calls"] += 1
                return False
            return keep
        if name in (chips.INDEXED_R, chips.POINTER_R, chips.INDEXED_W, chips.POINTER_W,
                    chips.INDEXED_WT):
            rw = "r" if name in (chips.INDEXED_R, chips.POINTER_R) else "w"

            def computed(core):
                a = core.r("d6") & 0xFFFF
                if chips.in_chips(a):
                    self.chip68(name, rw, a, None)
                elif rw == "r" and chips.in_rom(a) and name == chips.POINTER_R:
                    core.w("d7", core.r("d7") & ~0xFF | self.mem[a])      # ROM data (T8)
                    self.counts["ROM reads"] += 1
                else:
                    raise HostError(f"{name} with ${a:04X}")
                return False
            return computed
        if name in chips.all_entries():
            rw = name.split("_", 2)[1]

            def access(core):
                ret = int.from_bytes(core.read(core.r("a7"), 4), "big")
                n, a = self.pg.owner(ret)
                i = self.pg.prog.cfgs[n].insns[a]
                try:
                    ok = chips.entry(i.operand, rw) == chips.untimed(name)
                except chips.ChipError:
                    ok = False
                if not ok:
                    raise HostError(f"{name} called from ${a:04X} {i.text()}")
                self.chip68(name, rw, i.operand, a)
                return False
            return access

        def stop(core):
            self.stop_reason = ("stub", name)
            return True
        return stop

    def inline_access(self, b: int, write: bool, value: int) -> None:
        """An inline register's byte (T8, chips.INLINE), which the program has at the register's
        guest address: the access replays as its entry's would, from the instruction whose
        lowering makes it; a read's value is put in the byte before the read."""
        rw = "w" if write else "r"
        n, a = self.pg.owner(self.cur + 1)        # owner() takes an address after a start
        i = self.pg.prog.cfgs[n].insns[a]
        if i.mode != "abs" or i.operand != b or chips.inline(b, rw) is None:
            raise HostError(f"an access to the inline register ${b:04X} at {self.near(self.cur)} (${self.cur:x}) from the lowering of "
                            f"${a:04X} {i.text()}")
        v = self.chip68(chips.entry(b, rw), rw, b, a, inline=True, stored=value & 0xFF)
        if not write:
            self.mem[b] = v
        self.counts["inline chip accesses"] += 1

    def chip68(self, name: str, rw: str, addr: int, pc: int | None, inline: bool = False,
               stored: int = 0) -> int:
        """One chip access of the 68000 side against the reference's next one: a read's value
        into d7.b, or only returned when the access is inline (stored: an inline write's
        byte)."""
        c = self.c
        self.s68()
        insn, gpc, recs = self.io.group()
        where = f"{name} at ${addr:04X}" + (f" from ${pc:04X}" if pc is not None else "")
        if len(recs) != 1:
            raise HostError(f"{where}: the reference's instruction {insn} at ${gpc:04X} made "
                            f"{len(recs)} chip accesses")
        w, a, v = recs[0]
        if a != addr or w != (rw == "w") or (pc is not None and gpc != pc):
            raise HostError(f"{where}: the reference's next access is "
                            f"{'a write' if w else 'a read'} of ${a:04X} at ${gpc:04X} "
                            f"(instruction {insn})")
        ev = self.event()
        if ev is not None and insn > ev.instructions:
            raise HostError(f"{where}: the reference made this access after its "
                            f"{ev.where()}, which the host has not reached")
        got = stored if inline else c.r("d7") & 0xFF
        if rw == "r":
            if not inline:
                c.w("d7", c.r("d7") & ~0xFF | v)
        elif got != v:
            raise HostError(f"{where}: writes ${got:02X}, the reference ${v:02X} "
                            f"(instruction {insn})")
        self.counts["chip accesses, 68000 side"] += 1
        return v

    def run68(self, begin: int, sp: int) -> int | None:
        """Run the program from `begin`, at the start of a block; returns the stub it stopped
        at, or None when the run is over."""
        c = self.c
        self.stop_reason = None
        c.fault = None
        c.reached = None
        c.w("sr", self.sr)
        c.w("a7", sp)
        cur = self.cur
        err = c.e.start(begin, 0xFFFFF0, 0, 0)
        self.counts["68000 runs"] += 1
        if self.depth:
            # A nested run ended by uc_emu_stop leaves the outer run's code hooks off (MEASURED,
            # Unicorn 2.1.4; its block hooks still fire). A nested run that ends at its end
            # address turns them on again. (Writing PC inside a hook would make Unicorn leave
            # the block that runs, so the PC this run stopped at is not written back.)
            c.e.start(CLEAR, CLEAR + 2, 0, 0)
            # the outer run goes on inside the instruction it was at, whose code hook has run:
            # it is the current instruction again (an inline register's access names it)
            self.cur = cur
        if self.error is not None:
            raise self.error
        if c.fault:
            raise HostError(f"68000 fault: {c.fault} (near {self.near(c.r('pc'))})")
        if err:
            raise HostError(f"unicorn: {M.U.uc.uc_strerror(err).decode()} (near "
                            f"{self.near(c.r('pc'))})")
        if self.finished:
            return None
        if self.stop_reason is None:
            raise HostError(f"the 68000 run ended without a stop (near "
                            f"{self.near(c.r('pc'))})")
        return c.reached

    def near(self, host: int) -> str:
        k = bisect.bisect_right(self.label_starts, host) - 1
        if k < 0 or host >= D.CODE + len(self.pg.code):
            return f"${host:x}"
        n, a, _ = self.pg.labels_at[self.label_starts[k]][-1]
        return f"{n} ${a:04X}"

    def from68(self, at: int):
        """The 68000 side stopped at a stub: what runs next."""
        c, pg = self.c, self.pg
        name = self.stop_reason[1]
        if name in ("os_siov", "os_setvbv"):
            a7 = c.r("a7")
            nret = int.from_bytes(c.read(a7, 4), "big")
            img, site = pg.owner(nret)
            regs, state = self.save68()
            self.ctx.append(OsCall(regs, state, nret, a7, (site + 3) & 0xFFFF))
            self.counts[f"{name} calls"] += 1
            self.taint = frozenset(TRACKED) - pg.prog.tracked(img, site)
            return ("6502", X.Regs(pg.os_addr[name], c.r("d0") & 0xFF, c.r("d1") & 0xFF,
                                   c.r("d2") & 0xFF, self.s68(), self.p68()))
        if name == "os_xitvbv":
            top = self.ctx.pop() if self.ctx else None
            if not isinstance(top, Handler):
                raise HostError(f"os_xitvbv outside a handler (near {self.near(at)})")
            if c.r("a7") != top.sp:
                raise HostError(f"handler ${top.pc:04X}: the native stack at XITVBV is "
                                f"${c.r('a7'):x}, its frame ${top.sp:x}")
            self.counts["handler exits through XITVBV"] += 1
            self.taint = frozenset(TRACKED)        # nothing is live at a JMP XITVBV (T6)
            return ("6502", X.Regs(pg.os_addr[name], c.r("d0") & 0xFF, c.r("d1") & 0xFF,
                                   c.r("d2") & 0xFF, self.s68(), self.p68()))
        if name == "T_NRET":
            top = self.ctx.pop() if self.ctx else None
            if not isinstance(top, Handler):
                raise HostError("a native return outside a handler")
            if c.r("a7") != top.sp + 4:
                raise HostError(f"handler ${top.pc:04X}: the native stack at its RTI is "
                                f"${c.r('a7'):x}, its frame ${top.sp + 4:x}")
            s = self.s68()
            p = self.mem[0x100 + ((s - 2) & 0xFF)]
            pc = self.mem[0x100 + ((s - 1) & 0xFF)] | self.mem[0x100 + s] << 8
            self.counts["handler exits through RTI"] += 1
            self.taint = self.pulled(0x100 + ((s - 2) & 0xFF))
            a, x, y = c.r("d0") & 0xFF, c.r("d1") & 0xFF, c.r("d2") & 0xFF
            if pc >= image.RAM_END:
                return ("6502", X.Regs(pc, a, x, y, s, p))
            return self.resume68(pc, a, x, y, s, f"handler ${top.pc:04X}'s RTI")
        raise HostError(f"the program reached {name} (d7 ${c.r('d7') & 0xFFFF:04X})")

    def resume68(self, pc: int, a: int, x: int, y: int, s: int, what: str) -> Resumed:
        """Return from an interrupt into the 68000 context it stopped."""
        top = self.ctx.pop() if self.ctx else None
        if not isinstance(top, Ctx68):
            raise HostError(f"{what} returns to ${pc:04X}, and no 68000 context was interrupted")
        if pc != top.pc:
            raise HostError(f"{what} returns to ${pc:04X}, the interrupted PC is ${top.pc:04X}")
        want = (top.regs["d0"] & 0xFF, top.regs["d1"] & 0xFF, top.regs["d2"] & 0xFF,
                top.regs["a4"] - (D.GUEST + 0x101))
        if (a, x, y, s) != want:
            raise HostError(f"{what} returns to ${pc:04X} with A X Y S "
                            f"{a:02X} {x:02X} {y:02X} {s:02X}, interrupted with "
                            f"{' '.join(f'{v:02X}' for v in want)}: the delivery restores them")
        return Resumed(top)

    def push_frame(self, s: int, pc: int, p: int) -> None:
        """The 6502's interrupt entry: PCH, PCL, then P with B clear."""
        self.mem[0x100 + s] = pc >> 8
        self.mem[0x100 + ((s - 1) & 0xFF)] = pc & 0xFF
        self.mem[0x100 + ((s - 2) & 0xFF)] = (p & ~0x10 | 0x20) & 0xFF

    def vector(self, kind: str) -> int:
        v = VECTOR[kind]
        return self.mem[v] | self.mem[v + 1] << 8

    # -- the 6502 side (the OS ROM) ----------------------------------------------------
    def step(self, r: X.Regs) -> None:
        o = self.o
        saved = X.Regs(r.pc, r.a, r.x, r.y, r.s, r.p)
        st = o.step(r)
        if st == X.A8_OK:
            return
        if st != X.A8_HARDWARE:
            raise HostError(f"the 6502 core stopped at ${saved.pc:04X} ({st})")
        insn, gpc, recs = self.io.group()
        if gpc != saved.pc:
            raise HostError(f"the OS at ${saved.pc:04X} accesses ${o.last_hardware()[0]:04X}; "
                            f"the reference's next access is at ${gpc:04X} (instruction {insn})")
        ev = self.event()
        if ev is not None and insn > ev.instructions:
            raise HostError(f"the OS at ${saved.pc:04X}: the reference made this access after "
                            f"its {ev.where()}, which the host has not reached")
        addrs = {a for _w, a, _v in recs}
        for w, a, v in recs:
            if not w:
                self.mem[a] = v
            o.lib.a8_hardware(a, 0)
        r.pc, r.a, r.x, r.y, r.s, r.p = (saved.pc, saved.a, saved.x, saved.y, saved.s, saved.p)
        st = o.step(r)
        for a in addrs:
            o.lib.a8_hardware(a, 1)
        if st != X.A8_OK:
            raise HostError(f"the OS at ${saved.pc:04X} makes a chip access the reference's "
                            f"instruction {insn} does not ({st})")
        for a in addrs:
            ws = [v for w, a2, v in recs if w and a2 == a]
            if ws and self.mem[a] != ws[-1]:
                raise HostError(f"the OS at ${saved.pc:04X} writes ${self.mem[a]:02X} to "
                                f"${a:04X}, the reference ${ws[-1]:02X}")
        self.counts["chip accesses, OS side"] += len(recs)

    def run6502(self, r: X.Regs):
        """Run the ROM from r until it transfers into RAM; returns what runs next."""
        last = None
        for _ in range(OS_STEPS):
            if r.pc < image.RAM_END:
                return self.from6502(r, last)
            ev = self.event()
            if ev is not None and r.pc == ev.pc:
                self.count += 1
                if self.count == self.target(ev):
                    if self.late and ev.kind == "nmi":
                        self.counts["late"] += 1
                    self.compare(ev, (r.a, r.x, r.y, r.s),
                                 {f: r.p >> b & 1 for f, b in FLAG_BIT.items()
                                  if f not in self.taint}, "6502")
                    if self.taint:
                        self.counts["OS events with flags not passed"] += 1
                    self.k += 1
                    self.arm()
                    if ev.kind == "brk":
                        raise HostError(f"{ev.where()}: the reference ran a BRK")
                    if ev.kind != "state":
                        self.push_frame(r.s, r.pc, r.p)
                        self.push_taint(0x100 + ((r.s - 2) & 0xFF))
                        r.s = (r.s - 3) & 0xFF
                        r.p |= 0x04
                        r.pc = self.vector(ev.kind)
                    if self.finished:
                        return None
                    continue
            last = self.mem[r.pc]
            self.os_pcs.add(r.pc)
            insn, reads, writes = self.flag_rw(r.pc)
            if last == 0x08 and self.php_unread:            # PHP: P to the stack, unread
                reads = frozenset()
            if reads & self.taint:
                raise HostError(f"the OS at ${r.pc:04X} reads "
                                f"{', '.join(sorted(reads & self.taint))}, which the translator "
                                f"does not pass to it (T6, T8)")
            pull = self.stack_read(insn, r)
            s0 = r.s
            self.step(r)
            self.taint -= writes
            if last == 0x08:
                self.push_taint(0x100 + s0)
            elif last in (0x28, 0x40):                      # PLP, RTI: P from the stack
                self.taint = self.pulled(pull)
            self.counts["OS instructions"] += 1
        raise HostError(f"the OS ran {OS_STEPS} instructions without a transfer into RAM "
                        f"(at ${r.pc:04X})")

    def flag_rw(self, pc: int) -> tuple:
        """The ROM instruction at pc and the flags it reads and writes (the ROM does not
        change)."""
        if pc not in self.rom_rw:
            i = decode(self.mem, pc)
            self.rom_rw[pc] = (i, *rw(lift(i)))
        return self.rom_rw[pc]

    def push_taint(self, addr: int) -> None:
        if self.taint:
            self.pushed[addr] = (self.mem[addr], self.taint)
        else:
            self.pushed.pop(addr, None)

    def pulled(self, addr: int) -> frozenset:
        """The set a pulled P carries: its push's, if the byte is the one pushed."""
        rec = self.pushed.pop(addr, None)
        if rec is None or self.mem[addr] != rec[0]:
            return frozenset()
        if rec[1]:
            self.counts["P copies with flags not passed, pulled"] += 1
        return rec[1]

    def stack_read(self, i, r: X.Regs) -> int | None:
        """The stack byte a PLP or RTI pulls P from; a loud stop for any other read of a
        pushed P that carries flags the translator did not pass."""
        if i.mnem in ("PLP", "RTI"):
            return 0x100 + ((r.s + 1) & 0xFF)
        if not self.pushed:
            return None
        if i.mnem in ("PLA", "RTS"):
            reads = [0x100 + ((r.s + k) & 0xFF) for k in ((1,) if i.mnem == "PLA" else (1, 2))]
        elif i.mode in ("abs", "abx", "aby") and i.mnem not in ("STA", "STX", "STY", "JMP",
                                                                 "JSR"):
            reads = [(i.operand + {"abs": 0, "abx": r.x, "aby": r.y}[i.mode]) & 0xFFFF]
        else:
            return None
        for a in reads:
            rec = self.pushed.get(a)
            if rec is not None and self.mem[a] == rec[0]:
                raise HostError(f"the OS at ${r.pc:04X} ({i.mnem}) reads ${a:04X}, a copy of P "
                                f"with {', '.join(sorted(rec[1]))} not passed to it (T6, T8)")
        return None

    def from6502(self, r: X.Regs, last: int | None):
        if last == 0x60:                                    # RTS: an OS call returns
            top = self.ctx.pop() if self.ctx else None
            if not isinstance(top, OsCall):
                raise HostError(f"the OS returns to ${r.pc:04X}, and no OS call is pending")
            if r.pc != top.ret:
                raise HostError(f"the OS call returns to ${r.pc:04X}, not ${top.ret:04X}")
            self.restore68(top.regs, top.state)
            self.set_after_os(r)
            return ("68k", top.native_ret, top.a7 + 4)
        if last == 0x40:                                    # RTI into a 68000 context
            return self.resume68(r.pc, r.a, r.x, r.y, r.s, "the OS's RTI")
        if last == 0x6C:                                    # JMP (abs): a handler
            if r.pc not in self.pg.prog.p["game"].handlers or ("game", r.pc) not in self.pg.host:
                raise HostError(f"the OS jumps to ${r.pc:04X}, which is no handler")
            floor = min([x.regs["a7"] for x in self.ctx if isinstance(x, (Ctx68, OsCall))]
                        + [x.sp for x in self.ctx if isinstance(x, Handler)] + [D.NATIVE])
            sp = (floor - HANDLER_GAP) & ~3
            self.c.e.write(sp, self.pg.stub_at["T_NRET"].to_bytes(4, "big"))
            self.ctx.append(Handler(sp, r.pc))
            self.set68(r.a, r.x, r.y, r.s, r.p)
            self.c.w("a2", D.DLILOG)        # a cacheable DLI handler's log (T17 point 5)
            self.counts["handler entries"] += 1
            return ("68k", self.pg.host[("game", r.pc)], sp)
        raise HostError(f"the OS transfers to ${r.pc:04X} by opcode "
                        f"{'none' if last is None else f'${last:02X}'}")

    def set_after_os(self, r: X.Regs) -> None:
        """An OS service returns A, X, Y, S and every flag as the OS leaves them (T8); d6, d7,
        a0 and a1 are clobbered (OS_EFFECT), the other registers kept."""
        c = self.c
        keep = {k: c.r(k) for k in ("d5", "a2", "a3", "a5", "a6")}
        self.set68(r.a, r.x, r.y, r.s, r.p)
        for k, v in keep.items():
            c.w(k, v)

    # -- the run -----------------------------------------------------------------------
    def drive(self, nxt, waiting: Ctx68 | None) -> None:
        """Alternate the two sides until `waiting` is resumed, or the log ends."""
        while nxt is not None and self.error is None and not self.finished:
            if isinstance(nxt, Resumed):
                if nxt.ctx is not waiting:
                    raise HostError("an interrupted context resumed out of order")
                return
            if nxt[0] == "68k":
                at = self.run68(nxt[1], nxt[2])
                nxt = None if at is None else self.from68(at)
            else:
                page1 = bytes(self.mem[0x100:0x200])
                nxt = self.run6502(nxt[1])
                for b, (u, v) in enumerate(zip(page1, bytes(self.mem[0x100:0x200]))):
                    if u != v:                     # the ROM's stores revive a byte
                        self.dead[b] = 0
        if self.error is not None:
            raise self.error

    def run(self) -> None:
        ev0 = self.start_ev
        ram = (self.ref / ev0.name / "ram.bin").read_bytes()
        ctypes.memmove(self.o.mem, ram, 0x10000)
        n = START_IMAGE[ev0.name]
        if ev0.pc >= image.RAM_END or (n, ev0.pc) not in self.pg.host:
            raise HostError(f"{ev0.name} at ${ev0.pc:04X} has no label")
        self.set68(ev0.a, ev0.x, ev0.y, ev0.s, ev0.p)
        self.arm()
        self.drive(("68k", self.pg.host[(n, ev0.pc)], D.NATIVE), None)

    def executed(self) -> set[tuple[str, int]]:
        """The guest instructions whose labels lie in the 68000 blocks run. The run ends at the
        last state's label, inside the block that ran last: if that block ran only then, only
        the labels before the stop ran."""
        out = set()
        starts = self.label_starts
        for (a, size), n in self.c.blocks.items():
            end = a + max(size, 2)
            if (a, size) == self.c.last_block and n == 1 and self.end_at is not None:
                end = self.end_at
            k = bisect.bisect_left(starts, a)
            while k < len(starts) and starts[k] < end:
                for n, g, _ in self.pg.labels_at[starts[k]]:
                    out.add((n, g))
                k += 1
        return out


def coverage(host: Host, ref: Path) -> list[str]:
    """The coverage checks over the run's interval, from the start state to the last state
    (each dump's coverage.bin holds the execution counts so far); returns the failures."""
    def counts(state: str):
        return struct.unpack("<65536I", (ref / state / "coverage.bin").read_bytes())
    last = next(e for e in reversed(host.events) if e.kind == "state")
    c0, c1 = counts(host.start_name), counts(last.name)
    ref_ram = {a for a in range(image.RAM_END)
               if c1[a] - c0[a] > 0}
    count = [c1[a] - c0[a] for a in range(0x10000)]
    insns = {n: set(host.pg.prog.cfgs[n].insns) for n in image.IMAGES}
    translated = insns["boot"] | insns["game"]
    unclassified = sorted(ref_ram - translated)
    ran = host.executed()
    ran_pcs = {a for _n, a in ran}
    extra = sorted(ran_pcs - ref_ram)
    missing = sorted(ref_ram - ran_pcs)
    rom = {a for a in range(image.RAM_END, 0x10000) if count[a] > 0}
    print(f"host: coverage: the reference ran {len(ref_ram)} RAM instruction starts, "
          f"{len(ref_ram) - len(unclassified)} translated, {len(unclassified)} unclassified; "
          f"the host ran {len(ran_pcs)} translated ({len(missing)} the reference ran missing, "
          f"{len(extra)} the reference did not run); HLE 0; OS ROM: the reference ran {len(rom)} "
          f"instruction starts, the host's 6502 core {len(host.os_pcs)}")
    bad = []
    if unclassified:
        bad.append("executed but unclassified: " + ", ".join(f"${a:04X}" for a in unclassified[:8]))
    if extra:
        bad.append("run on the host, not by the reference: "
                   + ", ".join(f"${a:04X}" for a in extra[:8]))
    if missing:
        bad.append("run by the reference, not on the host: "
                   + ", ".join(f"${a:04X}" for a in missing[:8]))
    if rom != host.os_pcs:
        bad.append("the OS instruction starts differ: " + ", ".join(
            f"${a:04X}" for a in sorted(rom ^ host.os_pcs)[:8]))
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capdir", type=Path, help="the map's image captures (translator/image.py)")
    ap.add_argument("ref", type=Path, help="a reference run with --trace host")
    ap.add_argument("--start", choices=sorted(START_IMAGE), default="game-entry")
    ap.add_argument("--seed", type=int, default=6502)
    ap.add_argument("--tmp", type=Path, default=REPO / "tmp/host/work")
    ap.add_argument("--late", action="store_true",
                    help="the sync control: deliver every NMI one visit late")
    ap.add_argument("--stress", type=int, metavar="SEED",
                    help="the stress run: each NMI in translated code at a drawn 68000 "
                    "instruction boundary after its point (T13)")
    ap.add_argument("--plant", choices=PLANTS, help="a monitor or stress plant (T13)")
    a = ap.parse_args(argv)
    bad = M.verify_tools()
    if bad:
        print("\n".join(f"host: FAIL {b}" for b in bad))
        return 1
    a.tmp.mkdir(parents=True, exist_ok=True)
    pg = B.Program(a.capdir, a.tmp)
    host = Host(pg, a.ref, a.start, a.seed, late=a.late, stress=a.stress, plant=a.plant)
    err = None
    try:
        host.run()
    except HostError as e:
        err = str(e)
    k = host.counts
    done = host.k
    print(f"host: {a.ref.name} from {a.start}: {done} of {len(host.events)} events "
          f"({k['nmi events']} NMIs, {k['irq events']} IRQs, {k['state events']} states; "
          f"{k['states compared']} dumps compared, {k['leader flags compared']} at leaders)")
    print(f"host: {k['chip accesses, 68000 side']} chip accesses replayed on the 68000 side "
          f"({k['inline chip accesses']} inline), "
          f"{k['chip accesses, OS side']} on the OS side ({host.io.used} of the reference's); "
          f"{k['OS instructions']} OS instructions on the 6502 core; {k['68000 runs']} 68000 "
          f"runs; {k['handler entries']} handler entries ({k['handler exits through RTI']} RTI, "
          f"{k['handler exits through XITVBV']} XITVBV); OS calls: "
          + ", ".join(f"{x} {k[x + ' calls']}" for x in ("os_siov", "os_setvbv"))
          + f"; {k['rt_pm_store calls']} rt_pm_store calls")
    print(f"host: monitor: {k['monitor: footprint touches']} footprint touches, "
          f"{k['monitor: handler stores']} handler stores and {k['monitor: page-one reads']} "
          f"page-one reads checked")
    if a.stress is not None:
        moved = k["stress: NMIs moved"]
        print(f"host: stress (seed {a.stress}): {moved} NMIs moved, by "
              f"{k['stress: instructions moved'] / max(moved, 1):.1f} 68000 instructions on "
              f"average, {k['stress: NMIs inside a lowering']} inside a guest instruction's "
              f"lowering; {k['stress: NMIs at their point']} at their recorded point")
    if err:
        print(f"host: FAIL {err}")
        return 1
    for what in ("footprint touches", "handler stores", "page-one reads"):
        if not k[f"monitor: {what}"]:
            print(f"host: FAIL the monitor checked no {what}")
            return 1
    if a.stress is not None and not (k["stress: NMIs moved"]
                                     and k["stress: NMIs inside a lowering"]):
        print("host: FAIL the stress run moved no NMI, or none inside a lowering")
        return 1
    if done != len(host.events):
        print(f"host: FAIL stopped before the last event")
        return 1
    bad = coverage(host, a.ref)
    for b in bad:
        print(f"host: FAIL {b}")
    if bad:
        return 1
    print("host: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
