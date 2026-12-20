"""The DLIs' steps from the generated program (make test-present, docs/translator-design.md T17
points 1 and 4): each DLI handler's translated code, as `make gen` emits it, run whole on the host
68000 core as rt_dli_eval_call runs it (A, X and Y 0, N and Z set, V, D and C clear, I set, a5 0,
a2 the log), from guest memory holding the bytes the DLI reads.

Its timed chip writes (entries.s's TLATCH entries and antic_w_wsync_t, 4 cycles; rt_chip_wx_t's
indexed store, 5) become the presenter's steps as rt_present_dli_w makes them (present.cpp's
presentDliStep): a run up to the write's start (its count, a5 less d6, less its cycles), in
parts of at most 255 cycles, then the write. tests/dli_trace.py's A500 steps are made the same way
from atari800's instructions, so the two are compared step by step.

The bytes a DLI reads: atari800's DLI's reads at its scanline (trace-dli.bin's type 3), which the
keeps give the band generator (tests/keep_diff.py holds that for every read of every run). A
byte the generated code reads that atari800's DLI did not is 0, and its steps then differ.
"""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO))
import m68k_blocks as B  # noqa: E402
import m68k_core as M  # noqa: E402
import m68k_diff as D  # noqa: E402
import dli_trace as T  # noqa: E402
from translator import chips  # noqa: E402

TLATCH = re.compile(r"^\tTLATCH\t(\w+),\$([0-9a-f]+)$", re.M)
SENTINEL = 0x0E0000             # the handler's return (its RTI's rts)
STACK = 0x0E7F00                # the native stack
MAX_INSNS = 20000


def latches() -> dict[str, int]:
    """The timed entries and their latch indexes (entries.s)."""
    src = (REPO / "src/runtime/entries.s").read_text()
    out = {f"{n}_t": int(i, 16) for n, i in TLATCH.findall(src)}
    out["antic_w_wsync_t"] = 0x4A
    return out


class Gen:
    def __init__(self, capdir: Path, tmp: Path):
        self.pg = pg = B.Program(capdir, tmp)
        self.timed = latches()
        c = self.c = M.Core()
        c.map(0, 0x100000)
        c.map(D.GUEST, 0x10000)
        c.map(D.CODE, 0x400000)
        c.write(D.CODE, pg.code)
        self.writes: list[tuple[int, int, int, int]] = []     # (end, cycles, register, value)
        self.bad: str | None = None
        for n, a in pg.stub_at.items():
            c.write(a, b"\x4e\x75\x4e\x71")         # rts; nop
            c.stubs[a] = self.stub(n)
        c.write(SENTINEL, b"\x4e\x71\x4e\x71")
        c.stubs[SENTINEL] = lambda core: True

    def stub(self, name: str):
        def setb(core, reg, v):
            core.w(reg, (core.r(reg) & ~0xFF) | (v & 0xFF))

        if name in self.timed:
            idx = self.timed[name]

            def timed(core):
                end = (core.r("a5") - (core.r("d6") & 0xFFFF)) & 0xFFFFFFFF
                self.writes.append((end, 4, idx, core.r("d7") & 0xFF))
                return False
            return timed
        if name == chips.INDEXED_WT:
            def wx_t(core):
                end = (core.r("a5") - ((core.r("d6") >> 16) & 0xFFFF)) & 0xFFFFFFFF
                idx = T.latch_index(core.r("d6") & 0xFFFF)
                if idx is not None and idx < 0x20:          # GTIA: placed, else POKEY's sound
                    self.writes.append((end, 5, idx, core.r("d7") & 0xFF))
                return False
            return wx_t
        if name == "pokey_r_random":
            return lambda core: (setb(core, "d7", 0), False)[1]
        if name.startswith("pokey_w_"):
            return lambda core: False                      # POKEY's sound: no step
        if name == "T_NRET":
            return lambda core: True

        def other(core):
            self.bad = f"the handler called {name}"
            return True
        return other

    def steps(self, handler: int, reads: list[tuple[int, int, int]]):
        """Handler `handler`'s steps, from guest memory holding the bytes of `reads` ((index,
        address, byte)); and a fault or the reason it stopped, or None."""
        mem = bytearray(0x10000)
        for _, a, v in reversed(reads):         # a byte's first read: memory's at the start
            mem[a] = v
        why = self.run(handler, bytes(mem))
        if why:
            return [], why
        out, at = [], 0
        for end, cycles, idx, v in self.writes:
            start = max(end - cycles, 0)
            while start > at:
                n = min(start - at, 255)
                out.append((T.KIND_RUN, 0, 0, n))
                at += n
            out.append((T.KIND_WSYNC if idx == 0x4A else T.KIND_WRITE, idx, v, cycles))
            at += cycles
        return out, None

    def run(self, handler: int, mem: bytes) -> str | None:
        """Handler `handler` run from guest memory `mem`: its timed writes in self.writes, (end,
        cycles, latch index, value); a fault or the reason it stopped, or None."""
        c = self.c
        c.e.write(D.GUEST, mem)
        c.e.write(D.STATE, bytes([0, 0, 0xFF]))
        for r, v in (("d0", 0), ("d1", 0), ("d2", 0), ("d3", 0x9F), ("d4", 0), ("d5", 0),
                     ("a2", D.DLILOG), ("a4", D.GUEST + 0x101 + 0xF0), ("a5", 0),
                     ("a6", D.A6)):
            c.w(r, v)
        c.write(STACK, SENTINEL.to_bytes(4, "big"))
        self.writes, self.bad = [], None
        label = self.pg.host.get(("game", handler))
        if label is None:
            return f"${handler:04X} is no translated label"
        fault = c.run(label, 0xFFFFF0, sr=0x2000, sp=STACK, count=MAX_INSNS)
        if fault or self.bad:
            return fault or self.bad
        if c.r("pc") != SENTINEL:
            return f"stopped at ${c.r('pc'):X}"
        return None


def from_args(argv: list[str]) -> "Gen | None":
    """--gen=CAPDIR among the arguments: the generator on the map's images, its program built in
    a directory of its own (the checks run in parallel), else None."""
    for a in argv:
        if a.startswith("--gen="):
            d = tempfile.TemporaryDirectory(prefix="dli-gen-")
            g = Gen(Path(a[len("--gen="):]), Path(d.name))
            g.tmpdir = d
            return g
    return None


def checked(gen: "Gen", handler: int, reads, traced, where: str, bad: list[str]):
    """The generated steps of a DLI, and against tests/dli_trace.py's A500 steps from atari800's
    instructions (traced): a difference goes to bad."""
    got, why = gen.steps(handler, reads)
    if why or got != traced:
        k = next((i for i, (x, y) in enumerate(zip(got, traced)) if x != y),
                 min(len(got), len(traced)))
        bad.append(f"{where}: handler ${handler:04X}: " + (why or
                   f"step {k} {got[k] if k < len(got) else None}, from atari800's instructions "
                   f"{traced[k] if k < len(traced) else None} ({len(got)} and {len(traced)} steps)"))
    return got
