#!/usr/bin/env python3
"""The collision model's host build against atari800's collision reads (make test-collide,
docs/runtime.md "Collisions").
A tape's reference runs (--trace io,irq,dli, and a second run's ram) give every chip access,
interrupt entry and RTI, every store into PM memory, and each DLI's instructions and the display
list's fetches, in order. They are replayed into src/runtime/collide.cpp and the presenter it
takes its frame from (built for the host with tests/present_shim.cpp and
tests/collide_shim.cpp), as the A500's
delivery makes the calls:

- at the VBI's entry: the frame collected ends (collideFrame) and the next starts
  (presentSwap), with the walk's lines and its DLIs at the scanlines of the next frame's
  display-list fetches and DLI entries;
- the latch, from every chip write; the frame's top at the end of the VBI, or before the first
  DLI's handler if that comes first; each DLI from the latch as its NMI found it, its steps exact
  from the trace (tests/dli_trace.py) from the NMI's end (irq.log's cycle and the NMI's 7);
- HPOS and SIZE: the deferred VBI's (presentPmVbi), main code's at its scanline and its
  instruction's first cycle (presentPmWrite);
- a store into $A300-$A7FF by main code, at its scanline, before it lands (collideStore);
- HITCLR and each collision read by main code, at the scanline and the first cycle of their
  instruction (the trace gives an access at its instruction's end); a read's value against the
  value atari800 read.

Any of these in another context (an interrupt handler, or an IRQ's) is a loud failure: none is
MEASURED on the tapes.

--shift: the control: HPOSP0 one colour clock right in everything the model is given; the run
must then differ from atari800 somewhere (--expect-fail).

usage: collide_diff.py LIB REFDIR [--shift] [--expect-fail]
Last line "collide: ok (...)" or "collide: FAIL ...".
"""
import ctypes
import heapq
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dli_trace  # noqa: E402

# the 6502 cycles of the instructions that access the chips: reads, then stores
CYCLES = {0xAD: 4, 0xAE: 4, 0xAC: 4, 0x2C: 4, 0x0D: 4, 0x2D: 4, 0x4D: 4, 0x6D: 4, 0xCD: 4,
          0xEC: 4, 0xCC: 4, 0xED: 4, 0xBD: 4, 0xB9: 4,
          0x8D: 4, 0x8E: 4, 0x8C: 4, 0x9D: 5, 0x99: 5, 0x91: 6}
LINES, LINE = 262, 114
IO = re.compile(r"(\w) instructions=(\d+) frame=(\d+) line=(\d+) cycle=(\d+) pc=\$(\w+) "
                r"addr=\$(\w+) value=\$(\w+)")


def latch_index(a):
    page = a & 0xFF00
    if page == 0xD000:
        return a & 0x1F
    if page == 0xD200:
        return 0x20 | (a & 0x0F)
    if page == 0xD300:
        return 0x30 | (a & 0x03)
    if page == 0xD400:
        return 0x40 | (a & 0x0F)
    return None


def program(refdir):
    """The guest memory of the run's last state: the instructions' opcodes."""
    states = [d for d in sorted(os.listdir(refdir)) if os.path.isfile(os.path.join(refdir, d, "ram.bin"))]
    if not states:
        raise SystemExit(f"collide: FAIL no state dump in {refdir}")
    best = max(states, key=lambda d: int(dict(l.split(None, 1) for l in open(
        os.path.join(refdir, d, "info.txt")).read().splitlines())["frame"]))
    return open(os.path.join(refdir, best, "ram.bin"), "rb").read()


def irqs(refdir):
    for line in open(os.path.join(refdir, "irq.log")):
        w = line.split()
        f = dict(kv.split("=") for kv in w[1:])
        yield int(f["instructions"]), 1 if w[0] == "rti" else 2, w[0], f


def accesses(refdir):
    for line in open(os.path.join(refdir, "io.log")):
        if line[0] == "w":
            if " addr=$D" not in line:
                continue
        elif " addr=$D0" not in line:
            continue
        m = IO.match(line)
        rw, ins, fr, li, cy, pc, a, v = m.groups()
        a = int(a, 16)
        if rw == "r" and not 0x08 <= (a & 0x1F) <= 0x0F:
            continue
        yield int(ins), 0, rw, (int(fr), int(li), int(cy), int(pc, 16), a, int(v, 16))


def stores(raw):
    for i in range(0x800, len(raw), 16):
        ins, fr, li, cy, v, a, pc = struct.unpack("<IIHBBHH", raw[i:i + 16])
        yield ins, 0, "s", (fr, li, a, v)


def events(refdir):
    """PM memory at the start, and every event in order: (instructions, order, kind, fields);
    an instruction's accesses come before an RTI, and that before an interrupt's entry, with
    its count (each file is in order)."""
    raw = open(os.path.join(refdir, "ram.trace"), "rb").read()
    return raw[:0x800], heapq.merge(irqs(refdir), accesses(refdir), stores(raw),
                                    key=lambda e: (e[0], e[1]))


def compact_case(lib):
    """Positions and DMA writes remain visible when the scan crosses the notes' limit."""
    lib.collide_vbi.restype = ctypes.c_char_p
    lib.collide_why.restype = ctypes.c_char_p
    empty = bytes(LINES)
    top = bytearray(0x50)
    top[0], top[1], top[0x1D], top[0x40], top[0x47] = 0x50, 0xA0, 2, 0x38, 0xA0
    for count in (1, 9):
        lines = bytes(32 + k * 3 for k in range(count))
        row = lines[-1] + 4
        if lib.collide_vbi(empty, empty, lines + bytes((row + 4,)), count + 1):
            return "the frame stopped before its first DLI"
        lib.collide_top(bytes(top))
        for addr in (0xA400 + row, 0xA500 + row):
            lib.collide_store(addr, 0)
            lib.collide_poke(addr, 0x80)
        for i in range(count):
            lib.collide_dli_begin(bytes(top), 32)
            stream = bytearray()
            for j in range(32):
                elapsed = (j + 1) * 4
                position = 0x50 if i == count - 1 and j == 31 else 0xA0
                stream.extend((0x80, elapsed, position, 1))
            lib.present_dli_compact(bytes(stream), 32)
            lib.collide_dli_end()
            if count > 1 and i in (count - 3, count - 2):
                if lib.collide_read(0x0C, lines[i + 1], 0) != 0:
                    return "a compact write changed a row before the final DLI"
        if lib.collide_read(0x0C, row + 1, 0) != 2:
            return f"player 0 missed player 1 with {32 * count} compact writes"
        lib.collide_clear(row + 2, 0)
        if count == 9:
            lib.collide_dli_begin(bytes(top), 32)
            lib.collide_dli_step(0, 2, 0x47, 0x80, 4)
            lib.collide_dli_step(4, 2, 0x47, 0xA0, 4)
            lib.collide_dli_end()
            if lib.collide_read(0x0C, row + 6, 0) != -1 or b"PMBASE" not in (lib.collide_why() or b""):
                return "the overflowing scan missed a transient unsupported PMBASE"
    return None


def top_change_case(lib):
    """A deferred VBI store changes the top after the first collision scan."""
    lib.collide_vbi.restype = ctypes.c_char_p
    empty = bytes(LINES)
    if lib.collide_vbi(empty, empty, b"", 0):
        return "the fixture stopped before the top change"
    top = bytearray(0x50)
    top[0], top[1], top[0x1D], top[0x40], top[0x47] = 0x50, 0xA0, 2, 0x38, 0xA0
    lib.collide_top(bytes(top))
    for row in (42, 44):
        for addr in (0xA400 + row, 0xA500 + row):
            lib.collide_store(addr, 0)
            lib.collide_poke(addr, 0x80)
    if lib.collide_read(0x0C, 42, 27) != 0:
        return "the first read found a collision before the top changed"
    lib.collide_pm_vbi(1, 0x50)
    if lib.collide_read(0x0C, 42, 28) != 2 or lib.collide_read(0x0D, 42, 28) != 1:
        return "the scan kept the old top or lost one player's latch"
    lib.collide_clear(44, 27)
    if lib.collide_read(0x0C, 44, 27) != 0 or lib.collide_read(0x0C, 44, 28) != 2:
        return "HITCLR lost the boundary between the cleared and the new overlap"
    return None


def title_wait_case(lib):
    """HITCLR re-enables drawing even for a row fetched while the title's latches were dead."""
    lib.collide_vbi.restype = ctypes.c_char_p
    lib.collide_why.restype = ctypes.c_char_p
    empty = bytes(LINES)
    if lib.collide_vbi(empty, empty, b"", 0):
        return "the fixture stopped before the title wait"
    top = bytearray(0x50)
    top[0], top[1], top[0x1D], top[0x40], top[0x47] = 0x50, 0x50, 2, 0x38, 0xA0
    lib.collide_top(bytes(top))
    row = 42
    for addr in (0xA400 + row, 0xA500 + row):
        lib.collide_store(addr, 0)
        lib.collide_poke(addr, 0x80)
    lib.collide_title_wait()
    lib.collide_store(0xA400 + row, row)
    lib.collide_poke(0xA400 + row, 0)
    if lib.collide_read(0x0C, row, 27) != -1 or b"before HITCLR" not in (lib.collide_why() or b""):
        return "a title collision read escaped the stop"
    lib.collide_clear(row, 27)
    if lib.collide_read(0x0C, row, 28) != 2:
        return "HITCLR lost the collision from the byte already fetched on its line"
    return None


def row_cache_case(lib):
    """Reuse common rows across the VBI and test the current byte and HITCLR boundary."""
    lib.collide_vbi.restype = ctypes.c_char_p
    pending = ctypes.c_int16.in_dll(lib, "rt_pm_pending")
    empty = bytes(LINES)
    top = bytearray(0x50)
    top[0], top[1], top[0x1D], top[0x40], top[0x47] = 0x50, 0x50, 2, 0x38, 0xA0
    row = 42
    p0, p1 = 0xA400 + row, 0xA500 + row

    def begin():
        stop = lib.collide_vbi(empty, empty, b"", 0)
        lib.collide_top(bytes(top))
        return stop

    if begin():
        return "the fixture stopped at its first VBI"
    lib.collide_store(p0, 0)
    lib.collide_poke(p0, 0x80)
    if lib.collide_read(0x0C, row, 28) != 0:
        return "a pair had a common row before the second player was written"
    # The PM entry has marked the store, but the VBI interrupts before it commits.
    lib.collide_store(p1, row)
    pending.value = p1 - 0xA300
    if begin():
        return "the fixture stopped at the VBI within the PM store"
    lib.collide_poke(p1, 0x80)
    pending.value = -1
    lib.collide_clear(row, 27)
    if lib.collide_read(0x0C, row, 28) != 2:
        return "the cached common rows missed the store completed after the VBI"

    lib.collide_store(p1, row)
    lib.collide_poke(p1, 0x40)
    if begin():
        return "the fixture stopped at the VBI after changing the PM byte"
    lib.collide_clear(row, 27)
    if lib.collide_read(0x0C, row, 28) != 0:
        return "a different PM byte with the same occupancy reused an old collision"

    new_row = 77
    for addr in (0xA400 + new_row, 0xA500 + new_row):
        lib.collide_store(addr, row + 1)
        lib.collide_poke(addr, 0x80)
    lib.present_pm_wait()
    lib.collide_clear(new_row, 27)
    if lib.collide_read(0x0C, new_row, 28) != 2:
        return "draining the presenter's marks lost an occupied row"

    native_row = 81
    for addr in (0xA400 + native_row, 0xA500 + native_row):
        lib.collide_poke(addr, 0x80)
    lib.collide_memory()
    lib.collide_clear(native_row, 27)
    if lib.collide_read(0x0C, native_row, 28) != 2:
        return "native PM writes did not invalidate live occupancy"
    return None


def main():
    argv = sys.argv[1:]
    shift = "--shift" in argv
    expect_fail = "--expect-fail" in argv
    pos = [a for a in argv if not a.startswith("--")]
    lib = ctypes.CDLL(pos[0])
    if "--title-wait" in argv:
        why = title_wait_case(lib)
        print(f"collide: FAIL ({why})" if why else "collide: ok (title wait through HITCLR)")
        return int(why is not None)
    if "--top-change" in argv:
        why = top_change_case(lib)
        if why:
            print(f"collide: {'ok, the plant fails' if expect_fail else 'FAIL'} ({why})")
            return int(not expect_fail)
        print("collide: FAIL the top-generation plant survived" if expect_fail else
              "collide: ok (top changes and HITCLR within one frame)")
        return int(expect_fail)
    if "--compact" in argv:
        why = compact_case(lib)
        if why:
            print(f"collide: {'ok, the plant fails' if expect_fail else 'FAIL'} ({why})")
            return 0 if expect_fail else 1
        print("collide: FAIL the compact plant survived" if expect_fail else
              "collide: ok (compact writes with and past the collision notes)")
        return int(expect_fail)
    if "--row-cache" in argv:
        why = row_cache_case(lib)
        if expect_fail:
            print(f"collide: ok, the plant fails ({why})" if why else "collide: FAIL the row cache plant survived")
            return int(why is None)
        print(f"collide: FAIL ({why})" if why else "collide: ok (common rows, pending store and HITCLR)")
        return int(why is not None)
    refdir = pos[1]
    name = os.path.basename(refdir.rstrip("/"))
    lib.collide_why.restype = ctypes.c_char_p
    lib.collide_vbi.restype = ctypes.c_char_p
    ram = program(refdir)
    mem0, ev = events(refdir)
    for k, b in enumerate(mem0):
        lib.collide_poke(0xA000 + k, b)
    # the DLIs' scanlines per frame, and the trace's DLIs and display-list fetches
    dli_lines = {}
    for _, _, kind, f in irqs(refdir):
        if kind == "nmi" and int(f["nmist"][1:], 16) & 0x80:
            dli_lines.setdefault(int(f["frame"]), []).append(int(f["line"]))
    frames = dli_trace.load(refdir)
    wv = dli_trace.writes(refdir)[0]
    empty = ([0] * 262, [0] * 262)
    latch = bytearray(0x50)
    stack = []                  # [kind, DLI index, the latch at its NMI, its frame]
    top_taken = False
    dlis = 0
    reads = nonzero = clears = stores = writes = 0
    bad = []

    def ctx():
        return stack[-1][0] if stack else "main"

    def start(fr_line, cyc, pc):
        op = ram[pc]
        if op not in CYCLES:
            raise SystemExit(f"collide: FAIL {name}: a chip access by opcode ${op:02X} at ${pc:04X}")
        c = cyc - CYCLES[op]
        line = fr_line
        if c < 0:
            c += LINE
            line = (line - 1) % LINES
        return line, c

    def top():
        nonlocal top_taken
        if not top_taken:
            lib.collide_top(bytes(latch))
            top_taken = True

    for _, _, kind, f in ev:
        if kind in ("nmi", "irq", "brk"):
            if kind == "nmi" and int(f["nmist"][1:], 16) & 0x40:
                nf = int(f["frame"]) + 1
                lines = dli_lines.get(nf, [])
                ir, fetched = frames[nf].lines() if nf in frames else empty
                arr = (ctypes.c_uint8 * max(1, len(lines)))(*lines)
                why = lib.collide_vbi((ctypes.c_uint8 * 262)(*ir), (ctypes.c_uint8 * 262)(*fetched),
                                      arr, len(lines))
                if why:
                    raise SystemExit(f"collide: FAIL {name}: frame {f['frame']}: {why.decode()}")
                top_taken = False
                dlis = 0
                stack.append(["vbi", None, None, None, None])
            elif kind == "nmi":
                top()
                # its first cycle: the NMI's and its 7 (dli_trace.starts)
                stack.append(["dli", dlis, bytes(latch), int(f["frame"]),
                              int(f["cycle"]) + dli_trace.NMI_CYCLES])
                dlis += 1
            else:
                stack.append([kind, None, None, None, None])
            continue
        if kind == "rti":
            if stack:
                k = stack.pop()
                if k[0] == "vbi":
                    top()
                elif k[0] == "dli":
                    ins = frames[k[3]].dlis[k[1]]
                    exact, _, _ = dli_trace.steps(ram, ins, wv, k[3])
                    lib.collide_dli_begin(k[2], k[4])
                    at = 0
                    for kd, reg, v, c in exact:
                        if shift and kd == dli_trace.KIND_WRITE and reg == 0x00:
                            v = (v + 1) & 0xFF
                        lib.collide_dli_step(at, kd, reg, v, c)
                        at += c
                    lib.collide_dli_end()
            continue
        if kind == "s":
            fr, li, a, v = f
            if a >= 0xA300:
                if ctx() != "main":
                    raise SystemExit(f"collide: FAIL {name}: a PM store in an {ctx()} handler "
                                     f"(frame {fr} line {li})")
                lib.collide_store(a, li)
                stores += 1
            lib.collide_poke(a, v)
            continue
        fr, li, cy, pc, a, v = f
        r = a & 0x1F if a & 0xFF00 == 0xD000 else None
        if kind == "w":
            i = latch_index(a)
            if i is None:
                continue
            if r == 0x00 and shift:
                v = (v + 1) & 0xFF
            latch[i] = v
            if r is not None and r <= 0x0C:
                writes += 1
                if ctx() == "main":
                    line, c = start(li, cy, pc)
                    lib.collide_pm(line, c, r, v)
                elif ctx() == "vbi":
                    lib.collide_pm_vbi(r, v)
                elif ctx() == "dli":
                    pass                # the DLI's steps carry it
                else:
                    raise SystemExit(f"collide: FAIL {name}: an HPOS or SIZE write in an {ctx()} handler")
            elif r == 0x1E:
                if ctx() != "main":
                    raise SystemExit(f"collide: FAIL {name}: HITCLR in an {ctx()} handler (frame {fr})")
                line, c = start(li, cy, pc)
                lib.collide_clear(line, c)
                clears += 1
            continue
        # a collision read
        if ctx() != "main":
            raise SystemExit(f"collide: FAIL {name}: a collision read in an {ctx()} handler (frame {fr})")
        line, c = start(li, cy, pc)
        got = lib.collide_read(r, line, c)
        if got < 0:
            raise SystemExit(f"collide: FAIL {name}: frame {fr}: {lib.collide_why().decode()}")
        reads += 1
        nonzero += v != 0
        if got != v:
            bad.append(f"frame {fr} line {li} ${pc:04X} ${0xD000 + r:04X}: model ${got:02X}, "
                       f"atari800 ${v:02X}")
    st = (ctypes.c_uint32 * 4)()
    lib.collide_stats(st)
    summary = (f"{reads} reads ({nonzero} non-zero), {len(bad)} differ; {clears} HITCLRs, "
               f"{stores} PM stores ({st[2]} bytes kept as fetched), {writes} HPOS and SIZE "
               f"writes, {st[3]} lines tested with a player on them")
    for b in bad[:6]:
        print(f"collide: {name}: {b}")
    print(f"collide: {name}: {summary}")
    if expect_fail:
        print(f"collide: {'ok, the run differs' if bad else 'FAIL nothing differs'} ({len(bad)} reads)")
        return 0 if bad else 1
    if bad:
        print(f"collide: FAIL ({len(bad)} reads differ)")
        return 1
    print(f"collide: ok ({reads} reads, {nonzero} non-zero)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
