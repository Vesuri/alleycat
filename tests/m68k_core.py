"""The host 68000 core (T1, docs/m68k-core.md): Unicorn's M68000 model, with the checks the
A500's 68000 makes and that model does not.

Unicorn's M68000 model executes 68020 instructions and accesses words and longs at odd
addresses without a fault (MEASURED, `make test-m68k-core`). So the core adds three checks:

- **Odd addresses:** a memory hook stops the run on any word or long read or write at an odd
  address (the 68000's address error, vector 3), and a block hook stops it on an odd PC.
- **68000 instructions only:** every instruction is decoded by Capstone in 68000 mode before it
  runs. The run stops on one Capstone rejects, and on a 68020 extension-word form Capstone's
  68000 mode still decodes: a scaled index, a full-format index, memory indirect. This is a
  second check behind vasm; an index word whose 68000 reading equals another extension word of
  the same instruction passes it.
- **Exceptions:** any exception the core raises (illegal instruction, trap, divide by zero)
  stops the run and names its vector.

Code reaches the core only through `assemble()`: vasm `-m68000`, which rejects every 68020 form
(T1), and a lint that rejects the directives that would change the CPU back.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

import capstone as cs
from capstone import m68k_const as K

import uc as U

VASM = Path(os.environ.get("VASM") or Path.home() / ".local/vasmm68k_mot")
CPU_M68K_M68000 = 1             # unicorn/m68k.h uc_cpu_m68k
HOOK_BLOCK = 1 << 3             # unicorn.h UC_HOOK_BLOCK

# A directive that changes vasm's CPU from the command line's -m68000: `machine`, `mc680x0`,
# `cpu32`, `opt p=`/`opt cpu`. Matched at the start of a statement, labels allowed.
CPU_DIRECTIVE = re.compile(
    r"^(?:\S+:)?\s+(?:machine|mc68\d+|cpu32|opt\s+.*\b(?:p|cpu)\s*=)\b", re.I | re.M)

# Capstone's 68000 mode decodes a 68020 extension word as the 68020 does, and a 68000 ignores
# its scale and full-format bits and runs a different instruction. Its address-mode names cannot
# tell the forms apart (a brief word with a zero displacement comes back as a base
# displacement), so an indexed operand passes only if its 68000 brief word is in the
# instruction. Memory indirect exists only in the full format.
MEMI = {K.M68K_AM_MEMI_POST_INDEX, K.M68K_AM_MEMI_PRE_INDEX,
        K.M68K_AM_PC_MEMI_POST_INDEX, K.M68K_AM_PC_MEMI_PRE_INDEX}
INDEXED = {K.M68K_AM_AREGI_INDEX_8_BIT_DISP, K.M68K_AM_AREGI_INDEX_BASE_DISP,
           K.M68K_AM_PCI_INDEX_8_BIT_DISP, K.M68K_AM_PCI_INDEX_BASE_DISP}

VECTORS = {2: "bus error", 3: "address error", 4: "illegal instruction", 5: "divide by zero",
           6: "CHK", 7: "TRAPV", 8: "privilege violation", 9: "trace", 10: "line A",
           11: "line F"}


MANIFEST = Path(__file__).resolve().parent.parent / "manifest/m68k-core.tsv"


class AsmError(Exception):
    pass


def tool_paths() -> dict[str, Path]:
    return {"vasm": VASM, "unicorn": Path(U.LIB),
            "capstone": Path(cs.__file__).parent / "lib/libcapstone.dylib"}


def verify_tools() -> list[str]:
    """Mismatches against manifest/m68k-core.tsv (an empty list when every pin holds)."""
    paths, bad = tool_paths(), []
    for line in MANIFEST.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, _, version, sha = line.split("\t")
        p = paths.pop(name, None)
        if p is None:
            bad.append(f"{name}: not a tool of the core")
        elif not p.is_file():
            bad.append(f"{name}: {p} missing")
        elif hashlib.sha256(p.read_bytes()).hexdigest() != sha:
            bad.append(f"{name}: {p} is not the pinned {version}")
    bad += [f"{n}: not pinned" for n in paths]
    if cs.__version__ != "5.0.7":
        bad.append(f"capstone: Python package {cs.__version__}, pinned 5.0.7")
    return bad


def assemble(src: str, out: Path) -> bytes:
    """Raw 68000 code for `src`, at address 0 unless it sets an org."""
    m = CPU_DIRECTIVE.search(src)
    if m:
        raise AsmError(f"a CPU directive in 68000 code: {m.group(0).strip()!r}")
    s = out.with_suffix(".s")
    s.write_text(src)
    r = subprocess.run([str(VASM), "-quiet", "-m68000", "-Fbin", "-o", str(out), str(s)],
                       capture_output=True, text=True)
    if r.returncode:
        raise AsmError(f"vasm -m68000 failed:\n{r.stdout}{r.stderr}"[:4000])
    return out.read_bytes()


def brief_word(mem) -> int | None:
    """The 68000 brief extension word for Capstone's index fields: D/A, register, W/L and an
    8-bit displacement; scale and bit 8 clear. None without an index register."""
    x = mem.index_reg
    if K.M68K_REG_D0 <= x <= K.M68K_REG_D7:
        da, reg = 0, x - K.M68K_REG_D0
    elif K.M68K_REG_A0 <= x <= K.M68K_REG_A7:
        da, reg = 1, x - K.M68K_REG_A0
    else:
        return None
    if mem.scale > 1 or mem.in_disp or mem.out_disp or not -128 <= mem.disp <= 127:
        return None
    return da << 15 | reg << 12 | mem.index_size << 11 | mem.disp & 0xFF


def not_68000(insn) -> str | None:
    """Why a Capstone 68000-mode instruction is not one a 68000 runs as decoded, or None."""
    if insn.mnemonic == "dc.w":
        return "not a 68000 instruction"
    words = [int.from_bytes(insn.bytes[k:k + 2], "big") for k in range(2, insn.size, 2)]
    for op in insn.operands:
        if op.type != K.M68K_OP_MEM:
            continue
        if op.address_mode in MEMI:
            return "a 68020 memory-indirect extension word"
        if op.address_mode in INDEXED:
            w = brief_word(op.mem)
            if w is None or w not in words:
                return "a 68020 extension word (scaled or full-format index)"
            words.remove(w)
    return None


class Core:
    """Unicorn's M68000 model with the 68000's checks. Map memory, write code and data, and
    `run()`; a check that fires stops the run and sets `fault`.

    Stubs (`stubs`: address -> function(core) returning True to end the run there): the
    function runs when execution reaches the address, before the instruction there (an `rts`
    for a stub that returns). A run that ends at a stub sets `reached` and is no fault.
    `watch` = (lo, hi): every byte the code writes in [lo, hi) is added to `written`.

    Program mode (`program=True`, the whole program on the host): the same checks, without a
    hook on every instruction. Each translated block is decoded once, every instruction in it,
    the first time it runs (the block hook gives its start and size); a stub is a hook on its
    own address (`add_stub`); `code` = (lo, hi) makes any write into [lo, hi) a fault, so the
    blocks checked are the code that runs. `blocks` counts the runs of every (start, size),
    and `last_block` is the one that ran last (a run that stops inside it ran only its head)."""

    def __init__(self, program: bool = False):
        e = self.e = U.Engine(U.ARCH_M68K, U.MODE_BIG_ENDIAN, CPU_M68K_M68000)
        self.program = program
        self.budget: int | None = None      # program mode: blocks left before a loud stop
        self.blocks: dict[tuple[int, int], int] = {}
        self.last_block: tuple[int, int] | None = None
        self.code: tuple[int, int] | None = None
        self.md = cs.Cs(cs.CS_ARCH_M68K, cs.CS_MODE_BIG_ENDIAN | cs.CS_MODE_M68K_000)
        self.md.detail = True
        self.checked: dict[int, str | None] = {}     # instruction address -> reason or None
        self.fault: str | None = None
        self.executed = 0
        self.stubs: dict = {}
        self.reached: int | None = None
        self.watch: tuple[int, int] | None = None
        self.written: set[int] = set()

        @U.MEM_CB
        def access(h, kind, addr, size, value, user):
            if size > 1 and addr & 1 and self.fault is None:
                rw = "write" if kind == 17 else "read"     # UC_MEM_WRITE, UC_MEM_READ
                self.stop(f"address error: {size}-byte {rw} at ${addr:x}")
            if kind == 17 and self.watch and self.watch[0] <= addr < self.watch[1]:
                self.written.update(range(addr, addr + size))
            if kind == 17 and self.code and self.code[0] <= addr < self.code[1] \
                    and self.fault is None:
                self.stop(f"a write into the code at ${addr:x}")
            return True

        @U.CODE_CB
        def block(h, addr, size, user):
            if addr & 1 and self.fault is None:
                self.stop(f"address error: odd PC ${addr:x}")
            if self.budget is not None:
                self.budget -= 1
                if self.budget <= 0 and self.fault is None:
                    self.stop(f"the block budget ran out at ${addr:x}")
            if program:
                key = self.last_block = (addr, size)
                n = self.blocks.get(key, 0)
                self.blocks[key] = n + 1
                if n == 0:
                    why = self.block_check(addr, size)
                    if why and self.fault is None:
                        self.stop(f"not 68000 in the block at ${addr:x}: {why}")

        @U.CODE_CB
        def code(h, addr, size, user):
            self.executed += 1
            f = self.stubs.get(addr)
            if f is not None and self.fault is None and f(self):
                self.reached = addr
                U.uc.uc_emu_stop(self.e.h)
                return
            why = self.checked.get(addr, False)
            if why is False:
                why = self.decode_check(addr)
                self.checked[addr] = why
            if why and self.fault is None:
                self.stop(f"not 68000 at ${addr:x}: {why}")

        @U.INTR_CB
        def intr(h, n, user):
            if self.fault is None:
                self.stop(f"exception {n} ({VECTORS.get(n, 'trap or other')}) "
                          f"at ${self.r('pc'):x}")

        @U.CODE_CB
        def at_stub(h, addr, size, user):
            self.at = addr                  # the PC register is not synced inside a block
            f = self.stubs.get(addr)
            if f is not None and self.fault is None and f(self):
                self.reached = addr
                U.uc.uc_emu_stop(self.e.h)

        self.at_stub = at_stub
        e.hook(U.HOOK_MEM_READ | U.HOOK_MEM_WRITE, access)
        e.hook(HOOK_BLOCK, block)
        if not program:
            e.hook(U.HOOK_CODE, code)
        e.hook(U.HOOK_INTR, intr)

    def add_stub(self, addr: int, fn) -> int:
        """Program mode: a stub at `addr`, hooked there alone; returns the hook's handle."""
        self.stubs[addr] = fn
        hh = self.e.hook_range(U.HOOK_CODE, self.at_stub, addr, addr)
        self.e.drop_blocks(addr, addr + 2)
        return hh

    def remove_stub(self, addr: int, hh: int) -> None:
        self.stubs.pop(addr, None)
        self.e.unhook(hh)
        self.e.drop_blocks(addr, addr + 2)

    def block_check(self, addr: int, size: int) -> str | None:
        """Every instruction of a translated block, as the per-instruction check makes it."""
        raw = self.e.read(addr, max(size, 2) + 8)
        at = addr
        for insn in self.md.disasm(raw, addr):
            if at >= addr + max(size, 2):
                break
            why = not_68000(insn)
            if why:
                return f"${insn.address:x}: {why}"
            at += insn.size
        if at < addr + max(size, 2):
            return f"${at:x}: not decodable"
        return None

    def decode_check(self, addr: int) -> str | None:
        try:
            raw = self.e.read(addr, 10)
        except U.UcError:
            raw = self.e.read(addr, 2)
        insn = next(self.md.disasm(raw, addr, 1), None)
        return "not decodable" if insn is None else not_68000(insn)

    def stop(self, why: str) -> None:
        self.fault = why
        U.uc.uc_emu_stop(self.e.h)

    def map(self, addr: int, size: int) -> None:
        self.e.map(addr, size)

    def write(self, addr: int, data: bytes) -> None:
        self.e.write(addr, bytes(data))
        self.checked = {a: w for a, w in self.checked.items()
                        if not addr - 10 < a < addr + len(data)}
        self.e.flush()

    def read(self, addr: int, n: int) -> bytes:
        return self.e.read(addr, n)

    def r(self, name: str) -> int:
        return self.e.reg_read(U.M68K[name])

    def w(self, name: str, v: int) -> None:
        self.e.reg_write(U.M68K[name], v)

    def run(self, begin: int, until: int, sr: int = 0x2700, sp: int | None = None,
            count: int = 0, timeout_us: int = 0) -> str | None:
        """Run from `begin` to `until`; returns the fault or None. SR is written before A7
        (AmigaXDev port-toolchain: A7 is the active stack pointer)."""
        self.fault = None
        self.reached = None
        self.written = set()
        self.w("sr", sr)
        if sp is not None:
            self.w("a7", sp)
        err = self.e.start(begin, until, count, timeout_us)
        if err and self.fault is None:
            self.fault = f"unicorn: {U.uc.uc_strerror(err).decode()} at ${self.r('pc'):x}"
        if self.fault is None and self.reached is None and self.r("pc") != until:
            self.fault = f"stopped at ${self.r('pc'):x}, not ${until:x}"
        return self.fault
