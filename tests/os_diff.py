#!/usr/bin/env python3
"""The runtime's OS interrupt services against AltirraOS's ROM on the host 6502 core (make test-os).

Usage: tests/os_diff.py LIB REFDIR [--cases N] [--seed S] [--expect-fail]

LIB is src/runtime/vbi.cpp built for the host with tests/os_shim.cpp (tools/os_check.sh). REFDIR
holds refrun runs, REFDIR/TAPE/STATE/ram.bin; each dump is a reference state's ram.bin: the 64 KB of a refrun dump, AltirraOS included. From each
dump the test derives cases, every one run twice on the same memory: on the 6502 core
(build/oracle/liba8cpu, atari800's core) through the ROM, and through the service.

- **The VBI.** The interrupted A, X, Y, S, P and PC are random. The 6502 side takes the NMI as
  the 6502 does (the frame, I set) at $E891 and runs until it leaves the ROM: an RTI back to the
  interrupted PC, or a JMP (abs) into RAM (the deferred VBI, or a vector the service stops on),
  or the reset path. Each case varies what the ROM branches on: D, I and CRITIC; RTCLOK at its
  carries; ATRACT; the five timers at 0, 1, $0100 and random; SRTIMR and KEYDEL; VVBLKI,
  VVBLKD, CDTMA1 and CDTMA2 at their ROM forms, a RAM address, or the dump's; and every chip
  read random, NMIST included (a DLI or the RESET key now and then).
- **The keyboard IRQ.** The 6502 side takes the IRQ as the 6502 does (the frame with B clear,
  I set) at $E8AE and runs until it leaves the ROM: the RTI back to the interrupted PC, or a
  JMP (abs) into RAM through another source's vector (each set to a RAM address), VIMIRQ or
  VKEYBD. Each case varies IRQST (the keyboard's request alone mostly; the serial, timer and
  BREAK requests, or none, now and then), POKMSK, KBCODE (CONTROL-1 and CH1's key among them),
  CH1, KEYDEL, SSFLAG, VIMIRQ and VKEYBD at the ROM's or a RAM address, and PACTL and PBCTL.
  The service must give the same outcome: no stop where the ROM handles the key, with the same
  memory and chip writes and reads, and the stop naming the source or the vector where it leaves.
- **SETVBV.** A random vector number (1-7, and out of range now and then), X, Y and P, and a
  random VCOUNT; the 6502 side JSRs to $E866 and runs to its RTS.

Compared: the 64 KB (except the chip page and page one at and below the interrupted S, which
the delivery leaves unwritten, T13); the chip writes in order and the set of chip registers read,
without SETVBV's WSYNC and VCOUNT (the timing model's, docs/runtime.md); the outcome (XITVBV,
the handler, or the stop and its reason); and the registers and N, V, D, I, Z and C the handler
starts with or SETVBV leaves. Every instruction of the ROM's VBI and SETVBV must run in the
corpus, except SETVBV's tail after a BEQ that always branches.

--expect-fail inverts the result: for the plants of tools/os_check.sh, which must fail.
"""
from __future__ import annotations

import argparse
import ctypes
import random
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
import m6502_diff as X  # noqa: E402
from translator.decode import decode  # noqa: E402

NMI_ENTRY, SETVBV, IRQ_ENTRY = 0xE891, 0xE866, 0xE8AE
VBI_CODE = [(0xE891, 0xE8AE), (0xE71D, 0xE866)]
SETVBV_CODE = [(0xE866, 0xE88B)]
KBD_CODE = [(0xE8AE, 0xE8B1), (0xE8D9, 0xE951), (0xFED4, 0xFF08)]
NOT_RUN = {0xE88B, 0xE88D, 0xE890,           # after BEQ $E87C at $E889, which always branches
           0xE921, 0xE924, 0xE925}           # the BRK path: an IRQ's frame has B clear
# Where the ROM's keyboard IRQ leaves, by the JMP (abs) it leaves through or the RTI's path, and
# the word the service's stop must contain.
KBD_JMP = {0xE8AE: "vimirq", 0xE8EB: "serin", 0xE8B6: "seror", 0xE8BE: "seroc", 0xE8C6: "timer1",
           0xE8CE: "timer2", 0xE8D6: "timer4", 0xE939: "break", 0xE93F: "none", 0xE945: "none",
           0xE931: "vkeybd"}
KBD_WORDS = {"vimirq": "VIMIRQ", "serin": "serial input", "seror": "output needed",
             "seroc": "output complete", "timer1": "timer 1", "timer2": "timer 2",
             "timer4": "timer 4", "break": "BREAK", "none": "no POKEY IRQ source",
             "vkeybd": "VKEYBD"}
# Every other IRQ vector the dispatch can leave through: VPRCED, VINTER, VBRKOP, VSERIN, VSEROR,
# VSEROC, VTIMR1, VTIMR2, VTIMR4, VBREAK.
KBD_VECTORS = (0x202, 0x204, 0x206, 0x20A, 0x20C, 0x20E, 0x210, 0x212, 0x214, 0x236)
TIMING = {0xD40A, 0xD40B}                    # WSYNC, VCOUNT
CHIPS = range(0xD000, 0xD800)
STORES = {"STA", "STX", "STY", "INC", "DEC", "ASL", "LSR", "ROL", "ROR"}
LOADS_TOO = {"INC", "DEC", "ASL", "LSR", "ROL", "ROR"}
FLAGS = 0xCF                                 # N V D I Z C
# The vectors' ROM forms (vbi.cpp): SYSVBV's entry and body, XITVBV's, SIO's timeout.
SYSVBV, XITVBV, SIO_TIMEOUT = (0xE45F, 0xE71D), (0xE462, 0xE761), 0xEC3D
STOP_WORDS = {"dli": "DLI", "reset": "RESET", "vvblki": "VVBLKI", "cdtma1": "CDTMA1",
              "cdtma2": "timer 2", "vvblkd": "VVBLKD"}


class Lib:
    def __init__(self, path: Path):
        self.lib = ctypes.CDLL(str(path))
        self.lib.os_mem.restype = ctypes.c_void_p
        self.lib.os_vbi.restype = ctypes.c_uint16
        self.lib.os_vbi.argtypes = (ctypes.c_char_p, ctypes.POINTER(ctypes.c_char_p))
        self.lib.os_setvbv.restype = ctypes.c_char_p
        self.lib.os_setvbv.argtypes = (ctypes.c_char_p,)
        self.lib.os_set_reads.argtypes = (ctypes.c_char_p,)
        self.lib.os_log.argtypes = (ctypes.POINTER(ctypes.c_uint16),
                                    ctypes.POINTER(ctypes.c_int16), ctypes.c_int)
        self.mem = self.lib.os_mem()

    def load(self, mem: bytes, reads: bytes) -> None:
        ctypes.memmove(self.mem, bytes(mem), 0x10000)
        self.lib.os_set_reads(bytes(reads))

    def memory(self) -> bytes:
        return ctypes.string_at(self.mem, 0x10000)

    def log(self) -> list[tuple[int, int]]:
        a, v = (ctypes.c_uint16 * 256)(), (ctypes.c_int16 * 256)()
        n = self.lib.os_log(a, v, 256)
        if n > 256:
            raise SystemExit("os_diff: the shim's access log overflowed")
        return [(a[i], v[i]) for i in range(n)]

    def vbi(self, regs: list[int]):
        buf = ctypes.create_string_buffer(bytes(regs + [0] * 4), 8)
        stop = ctypes.c_char_p()
        h = self.lib.os_vbi(buf, ctypes.byref(stop))
        return h, list(buf.raw[4:8]), stop.value.decode() if stop.value else None

    def kbd(self):
        self.lib.os_kbd.restype = ctypes.c_char_p
        stop = self.lib.os_kbd()
        return stop.decode() if stop else None

    def setvbv(self, regs: list[int]):
        buf = ctypes.create_string_buffer(bytes(regs), 4)
        stop = self.lib.os_setvbv(buf)
        return list(buf.raw[:4]), stop.decode() if stop else None


class Rom:
    """The ROM on the 6502 core, chip reads from a table, chip writes logged."""

    def __init__(self):
        self.o = X.Oracle()
        self.view = (ctypes.c_uint8 * 0x10002).from_address(self.o.mem)
        self.insns: dict[int, object] = {}
        self.ran: set[int] = set()

    def run(self, mem: bytes, reads: bytes, r: X.Regs, limit: int = 4000):
        """Run from r until the PC leaves the ROM. Returns (last opcode's address and op, the
        accesses, the steps); r is updated."""
        o, v = self.o, self.view
        o.load(mem)
        log: list[tuple[int, int]] = []
        last = None
        self.path: set[int] = set()
        for _ in range(limit):
            if r.pc < 0xC000:
                return last, log
            if r.pc == 0xE474:                       # the reset path's warm start
                return (r.pc, None), log
            i = self.insns.get(r.pc)
            if i is None:
                i = self.insns[r.pc] = decode(bytes(v[0:0x10000]), r.pc)
            self.ran.add(r.pc)
            self.path.add(r.pc)
            ea = X.effective(v, i.mode, i.operand, r.x, r.y) if i.operand is not None else None
            chip = ea is not None and 0xD000 <= ea < 0xD800 and i.mode not in ("imm", "ind")
            if chip:
                v[ea] = reads[ea - 0xD000]
                if i.mnem not in STORES or i.mnem in LOADS_TOO:
                    log.append((ea, -1))
            last = (r.pc, i.op)
            st = o.step(r)
            if st != X.A8_OK:
                raise SystemExit(f"os_diff: the 6502 core stopped at ${last[0]:04X} ({st})")
            if chip and i.mnem in STORES:
                log.append((ea, v[ea]))
        raise SystemExit(f"os_diff: the ROM did not leave in {limit} steps (at ${r.pc:04X})")


def compared(log, timing=TIMING):
    writes = [(a, v) for a, v in log if v >= 0 and a not in timing]
    reads = {a for a, v in log if v < 0 and a not in timing}
    return writes, reads


def outside(s: int) -> set[int]:
    """Page one at and below the interrupted S, and the chip page: not compared."""
    return {0x100 + ((s - k) & 0xFF) for k in range(16)}


def diff_mem(a: bytes, b: bytes, skip: set[int]) -> list[int]:
    if a == b:
        return []
    return [k for k in range(0x10000) if a[k] != b[k] and k not in skip and k not in CHIPS]


def vbi_case(rng: random.Random, base: bytes):
    m = bytearray(base)
    w = lambda a, v: m.__setitem__(slice(a, a + 2), bytes([v & 0xFF, v >> 8]))  # noqa: E731
    pick = rng.random
    if pick() < 0.3:
        m[0x14] = 0xFF
        if pick() < 0.5:
            m[0x13] = 0xFF
    if pick() < 0.4:
        m[0x4D] = rng.choice([0x7F, 0x80, 0xFE, 0xFF, rng.randrange(256)])
    m[0x42] = 0 if pick() < 0.8 else rng.randrange(1, 256)
    for t in range(5):
        if pick() < 0.5:
            w(0x218 + 2 * t, rng.choice([0, 1, 2, 0x100, 0x101, rng.randrange(0x10000)]))
    for a in (0x22B, 0x2F1):
        if pick() < 0.4:
            m[a] = rng.choice([0, 1, 2, rng.randrange(256)])
    ram = rng.randrange(0x0600, 0xC000)
    if pick() < 0.1:
        w(0x222, rng.choice(SYSVBV + (ram,)))
    if pick() < 0.15:
        w(0x224, rng.choice(XITVBV + (ram,)))
    if pick() < 0.1:
        w(0x226, rng.choice([SIO_TIMEOUT, ram]))
        w(0x218, 1)                                            # and timer 1 expires
    if pick() < 0.1:
        w(0x228, ram)
    reads = bytearray(rng.randrange(256) for _ in range(0x800))
    reads[0x40F] = 0x5F if pick() < 0.9 else rng.choice([0xDF, 0x7F, 0x9F])
    if pick() < 0.5:
        reads[0x20F] |= 0x04                                   # no key held
    p = rng.randrange(256) & ~0x10 | 0x20
    if pick() < 0.5:
        p &= ~0x04
    regs = [rng.randrange(256) for _ in range(3)] + [p]
    s = rng.randrange(0x20, 0x100)
    pc = rng.randrange(0x0600, 0xC000)
    return bytes(m), bytes(reads), regs, s, pc


def rom_vbi(rom: Rom, mem: bytes, reads: bytes, regs, s, pc):
    m = bytearray(mem)
    m[0x100 + s] = pc >> 8
    m[0x100 + ((s - 1) & 0xFF)] = pc & 0xFF
    m[0x100 + ((s - 2) & 0xFF)] = regs[3]
    r = X.Regs(NMI_ENTRY, regs[0], regs[1], regs[2], (s - 3) & 0xFF, regs[3] | 0x04)
    last, log = rom.run(bytes(m), reads, r)
    at, op = last
    if 0xE896 in rom.path:                           # JMP (VDSLST): a DLI, wherever it goes
        kind = "dli"
    elif at == 0xE474:
        kind = "reset"
    elif op == 0x40:
        kind = "xitvbv"
        if (r.pc, r.a, r.x, r.y, r.s, r.p & FLAGS) != (pc, *regs[:3], s, regs[3] & FLAGS):
            raise SystemExit(f"os_diff: the ROM's RTI does not restore the interrupted state "
                             f"(${r.pc:04X} {r.a:02X} {r.x:02X} {r.y:02X} {r.s:02X} {r.p:02X})")
    elif op == 0x6C:
        kind = {0xE896: "dli", 0xE8AB: "vvblki", 0xE767: "cdtma1", 0xE82C: "cdtma2",
                0xE829: "handler"}.get(at, f"jmp at ${at:04X}")
    else:
        kind = f"opcode ${op:02X} at ${at:04X}"
    return kind, r, rom.o.memory(), log


def check_vbi(lib: Lib, rom: Rom, mem, reads, regs, s, pc) -> list[str]:
    kind, r, rmem, rlog = rom_vbi(rom, mem, reads, regs, s, pc)
    lib.load(mem, reads)
    h, out, stop = lib.vbi(list(regs))
    smem, slog = lib.memory(), lib.log()
    bad = []
    if kind == "handler":
        if stop or h != r.pc:
            bad.append(f"the ROM enters the deferred VBI ${r.pc:04X}; the service gives "
                       f"{f'stop {stop!r}' if stop else f'handler ${h:04X}'}")
        elif r.s != (s - 6) & 0xFF:
            bad.append(f"the ROM's S at the handler is ${r.s:02X}, not S - 6")
        else:
            want = [r.a, r.x, r.y, r.p & FLAGS]
            got = out[:3] + [out[3] & FLAGS]
            if want != got:
                bad.append("at the handler A X Y P: ROM " + " ".join(f"{v:02X}" for v in want)
                           + ", service " + " ".join(f"{v:02X}" for v in got))
    elif kind == "xitvbv":
        if stop or h:
            bad.append(f"the ROM returns through XITVBV; the service gives "
                       f"{f'stop {stop!r}' if stop else f'handler ${h:04X}'}")
    elif kind in STOP_WORDS:
        if not stop or STOP_WORDS[kind] not in stop:
            bad.append(f"the ROM takes {kind}; the service gives "
                       f"{f'stop {stop!r}' if stop else f'handler ${h:04X}' if h else 'XITVBV'}")
    else:
        bad.append(f"the ROM leaves by {kind}")
    rw, rr = compared(rlog)
    sw, sr = compared(slog)
    if rw != sw:
        bad.append(f"chip writes: ROM {fmt(rw)}; service {fmt(sw)}")
    if rr != sr:
        bad.append(f"chip registers read: ROM {sorted(map(hex, rr))}; service {sorted(map(hex, sr))}")
    d = diff_mem(rmem, smem, outside(s))
    if d:
        bad.append(f"{len(d)} bytes differ: " + " ".join(f"${a:04X} ROM {rmem[a]:02X} service "
                                                         f"{smem[a]:02X}" for a in d[:6]))
    return bad, kind


def kbd_case(rng: random.Random, base: bytes):
    m = bytearray(base)
    w = lambda a, v: m.__setitem__(slice(a, a + 2), bytes([v & 0xFF, v >> 8]))  # noqa: E731
    pick = rng.random
    ram = lambda: rng.randrange(0x0600, 0xC000)  # noqa: E731
    for v in KBD_VECTORS:
        w(v, ram())
    w(0x216, 0xE8D9 if pick() < 0.9 else ram())
    w(0x208, 0xFED4 if pick() < 0.9 else ram())
    m[0x10] = rng.randrange(256)
    m[0x2F1] = 0 if pick() < 0.5 else rng.choice([1, 3, rng.randrange(256)])
    m[0x2F2] = rng.randrange(256)
    m[0x2FF] = rng.choice([0, 0xFF, rng.randrange(256)])
    reads = bytearray(rng.randrange(256) for _ in range(0x800))
    r = pick()
    reads[0x20E] = (0xBF if r < 0.7 else rng.choice([0xFF, 0x7F, 0x3F]) if r < 0.85
                    else rng.randrange(256))
    k = pick()
    reads[0x209] = m[0x2F2] if k < 0.3 else 0x9F if k < 0.45 else rng.randrange(256)
    p = rng.randrange(256) & ~0x14 | 0x20
    regs = [rng.randrange(256) for _ in range(3)] + [p]
    s = rng.randrange(0x20, 0x100)
    pc = rng.randrange(0x0600, 0xC000)
    return bytes(m), bytes(reads), regs, s, pc


def check_kbd(lib: Lib, rom: Rom, mem, reads, regs, s, pc):
    m = bytearray(mem)
    m[0x100 + s] = pc >> 8
    m[0x100 + ((s - 1) & 0xFF)] = pc & 0xFF
    m[0x100 + ((s - 2) & 0xFF)] = regs[3]
    r = X.Regs(IRQ_ENTRY, regs[0], regs[1], regs[2], (s - 3) & 0xFF, regs[3] | 0x04)
    (at, op), rlog = rom.run(bytes(m), reads, r)
    if op == 0x40:
        kind = "none" if 0xE928 in rom.path else "keyboard"
        if (r.pc, r.a, r.x, r.y, r.s, r.p & FLAGS) != (pc, *regs[:3], s, regs[3] & FLAGS):
            raise SystemExit(f"os_diff: the ROM's keyboard IRQ does not return to the "
                             f"interrupted state (${r.pc:04X} {r.a:02X} {r.x:02X} {r.y:02X})")
    elif op == 0x6C:
        kind = KBD_JMP.get(at, f"jmp at ${at:04X}")
    else:
        kind = f"opcode ${op:02X} at ${at:04X}"
    lib.load(mem, reads)
    stop = lib.kbd()
    bad = []
    if kind == "keyboard":
        if stop:
            bad.append(f"the ROM takes the key; the service stops ({stop})")
    elif kind in KBD_WORDS:
        if not stop or KBD_WORDS[kind] not in stop:
            bad.append(f"the ROM leaves by {kind}; the service gives {stop!r}")
    else:
        bad.append(f"the ROM's keyboard IRQ leaves by {kind}")
    if kind in ("keyboard", "vkeybd") and not bad:
        rw, rr = compared(rlog)
        sw, sr = compared(lib.log())
        if rw != sw:
            bad.append(f"chip writes: ROM {fmt(rw)}; service {fmt(sw)}")
        if rr != sr:
            bad.append(f"chip registers read: ROM {sorted(map(hex, rr))}; "
                       f"service {sorted(map(hex, sr))}")
        if kind == "keyboard":
            d = diff_mem(rom.o.memory(), lib.memory(), outside(s))
            if d:
                bad.append(f"{len(d)} bytes differ: " + " ".join(
                    f"${a:04X} ROM {rom.o.memory()[a]:02X} service {lib.memory()[a]:02X}"
                    for a in d[:6]))
    return bad, kind


def fmt(ws):
    return " ".join(f"{a:04X}={v:02X}" for a, v in ws[:12]) + (" ..." if len(ws) > 12 else "")


def check_setvbv(lib: Lib, rom: Rom, rng: random.Random, base: bytes) -> tuple[list[str], str]:
    a = rng.randrange(1, 8) if rng.random() < 0.9 else rng.choice([0, 8, rng.randrange(9, 128)])
    regs = [a, rng.randrange(256), rng.randrange(256), rng.randrange(256) & ~0x10 | 0x20]
    reads = bytearray(rng.randrange(256) for _ in range(0x800))
    if rng.random() < 0.3:
        reads[0x40B] = 0x7C
    s = rng.randrange(0x20, 0x100)
    ret = rng.randrange(0x0600, 0xC000)
    lib.load(base, bytes(reads))
    out, stop = lib.setvbv(list(regs))
    if not 1 <= a <= 7:
        return ([] if stop else [f"SETVBV with A = ${a:02X}: the service does not stop"]), "stop"
    if stop:
        return [f"SETVBV with A = {a}: the service stops ({stop})"], "set"
    m = bytearray(base)
    m[0x100 + s] = (ret - 1) >> 8 & 0xFF
    m[0x100 + ((s - 1) & 0xFF)] = (ret - 1) & 0xFF
    r = X.Regs(SETVBV, regs[0], regs[1], regs[2], (s - 2) & 0xFF, regs[3])
    last, rlog = rom.run(bytes(m), bytes(reads), r)
    bad = []
    if last[1] != 0x60 or r.pc != ret or r.s != s:
        bad.append(f"the ROM's SETVBV leaves at ${r.pc:04X} by ${last[1]:02X}, S ${r.s:02X}")
    want = [r.a, r.x, r.y, r.p & FLAGS]
    got = out[:3] + [out[3] & FLAGS]
    if want != got:
        bad.append("after SETVBV A X Y P: ROM " + " ".join(f"{v:02X}" for v in want)
                   + ", service " + " ".join(f"{v:02X}" for v in got))
    rw, rr = compared(rlog)
    sw, sr = compared(lib.log())
    if rw != sw or rr != sr:
        bad.append(f"SETVBV's chip accesses: ROM {fmt(rw)} {sorted(rr)}; service {fmt(sw)} {sorted(sr)}")
    d = diff_mem(rom.o.memory(), lib.memory(), outside(s))
    if d:
        bad.append(f"after SETVBV {len(d)} bytes differ, first ${d[0]:04X}")
    return bad, "set"


def starts(rom: Rom, ranges) -> set[int]:
    mem = bytes(rom.view[0:0x10000])
    out = set()
    for lo, hi in ranges:
        a = lo
        while a < hi:
            out.add(a)
            a += decode(mem, a).size
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("lib", type=Path)
    ap.add_argument("refdir", type=Path)
    ap.add_argument("--cases", type=int, default=64, help="VBI cases per dump")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--expect-fail", action="store_true")
    a = ap.parse_args(argv)
    a.dumps = sorted(a.refdir.glob("*/*/ram.bin"))
    if not a.dumps:
        raise SystemExit(f"os_diff: no dumps under {a.refdir}")
    lib, rom = Lib(a.lib), Rom()
    rng = random.Random(a.seed)
    fails, n, kinds = [], 0, {}
    for dump in a.dumps:
        base = dump.read_bytes()
        if len(base) != 0x10000:
            raise SystemExit(f"os_diff: {dump} is not 64 KB")
        for _ in range(a.cases):
            case = vbi_case(rng, base)
            bad, kind = check_vbi(lib, rom, *case)
            kinds[kind] = kinds.get(kind, 0) + 1
            n += 1
            fails += [f"{dump.parent.name}: VBI: {b}" for b in bad]
        for _ in range(a.cases):
            bad, kind = check_kbd(lib, rom, *kbd_case(rng, base))
            kinds["keyboard IRQ " + kind] = kinds.get("keyboard IRQ " + kind, 0) + 1
            n += 1
            fails += [f"{dump.parent.name}: keyboard IRQ: {b}" for b in bad]
        for _ in range(a.cases // 4):
            bad, kind = check_setvbv(lib, rom, rng, base)
            kinds["setvbv " + kind] = kinds.get("setvbv " + kind, 0) + 1
            n += 1
            fails += [f"{dump.parent.name}: {b}" for b in bad]
    missed = sorted((starts(rom, VBI_CODE) | starts(rom, SETVBV_CODE) | starts(rom, KBD_CODE))
                    - NOT_RUN - rom.ran)
    print(f"os_diff: {n} cases over {len(a.dumps)} dumps: "
          + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())))
    for f in fails[:12]:
        print(f"os_diff: FAIL {f}")
    if missed:
        print(f"os_diff: FAIL {len(missed)} ROM instructions never ran: "
              + " ".join(f"${x:04X}" for x in missed[:16]))
    ok = not fails and not missed and n > 0
    if a.expect_fail:
        print(f"os_diff: {'FAIL the plant passed' if ok else f'ok, the plant fails ({len(fails)} differences)'}")
        return 0 if not ok and not missed else 1
    print(f"os_diff: {'ok, the services equal the ROM' if ok else f'FAIL {len(fails)} differences'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
