"""atari800's DLIs from a reference run's `--trace dli` (trace-dli.bin, tools/atari800/refrun.c;
docs/reference-loop.md), as the presenter's timing model takes them (docs/runtime.md, "The DLIs";
src/runtime/present.cpp, presentTimeDli).

trace-dli.bin holds 12-byte records: a frame's start (type 2: its number), a display-list fetch
(type 1: the IR, its address, the scanline, the cycle, the operand), every instruction from a
DLI's NMI to its RTI (type 0: the opcode, the PC, the scanline and the cycle the instruction starts
at, X and Y), the memory reads of the DLI instruction before (type 3: the byte, the address), the
stores into bytes some DLI has read (type 4: whether in an interrupt, the address, the scanline,
the cycle, the byte before, the byte stored) and the VBI's NMI (type 5: the scanline, the cycle);
records() gives them all in order (tests/keep_diff.py). With io.log's writes and the guest memory, a DLI becomes the presenter's steps:

- exact: every instruction atomic, at its cycles as atari800 counts them (the NMOS base,
  translator/clock.py's, a page crossing of an indexed read and a taken branch's), from the
  NMI's first cycle on its scanline (the OS's dispatch included);
- the A500's: the handler from its first instruction (after JMP (VDSLST)), at the nominal start
  (runtime.h's kPresentDliX0), each write and WSYNC atomic at the base cycles before it, the
  instructions between them a run (what the translated handler counts in a5); a POKEY sound
  write is an instruction of the run, as the runtime latches it and makes no step.
"""
import os
import re
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from translator import clock, decode  # noqa: E402

KIND_RUN, KIND_INSN, KIND_WRITE, KIND_WSYNC = 0, 1, 2, 3
X0_A500 = 14 + 7 + 11           # runtime.h's kPresentDliX0
WSYNC = 0xD40A
LINES = 262
STORES = {"STA", "STX", "STY"}
IO = re.compile(r"w instructions=\d+ frame=(\d+) line=(\d+) cycle=(\d+) pc=\$(\w+) "
                r"addr=\$(D[0-4]\w\w) value=\$(\w+)")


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


class Frame:
    def __init__(self, number):
        self.number = number
        self.fetches = []           # (line, IR, address, cycle, operand)
        self.dlis = []              # [(op, pc, line, cycle, x, y)]
        self.reads = []             # each DLI's [(instruction index, address, byte)]

    def lines(self):
        """Each scanline's instruction and whether the line fetched it (262 each), as the walk
        finds them: a line's instruction is the last one fetched at or before it."""
        ir, fetched = [0] * LINES, [0] * LINES
        cur = 0
        by = {f[0]: f[1] for f in self.fetches}
        for y in range(LINES):
            if y in by:
                cur = by[y]
                fetched[y] = 1
            ir[y] = cur
        return ir, fetched


def records(refdir):
    """Every record of REFDIR/trace-dli.bin in order: ("frame", number), ("fetch", line, IR,
    address, cycle, operand), ("insn", op, pc, line, cycle, x, y), ("read", address, byte),
    ("store", in an interrupt, address, line, cycle, before, stored), ("vbi", line, cycle)."""
    raw = open(os.path.join(refdir, "trace-dli.bin"), "rb").read()
    for k in range(0, len(raw), 12):
        t = raw[k]
        if t == 2:
            yield ("frame", struct.unpack_from("<I", raw, k + 4)[0])
        elif t == 1:
            _, ir, at, line, x, opd = struct.unpack_from("<BBHHHH", raw, k)
            yield ("fetch", line, ir, at, x, opd)
        elif t == 0:
            yield ("insn",) + struct.unpack_from("<BBHHHBB", raw, k)[1:]
        elif t == 3:
            _, v, a = struct.unpack_from("<BBH", raw, k)
            yield ("read", a, v)
        elif t == 4:
            _, intr, a, line, x, old, new = struct.unpack_from("<BBHHHBB", raw, k)
            yield ("store", intr, a, line, x, old, new)
        elif t == 5:
            _, _, _, line, x = struct.unpack_from("<BBHHH", raw, k)
            yield ("vbi", line, x)
        else:
            raise SystemExit(f"dli: FAIL record type {t} at {k} in trace-dli.bin")


def load(refdir):
    """{frame: Frame} from REFDIR/trace-dli.bin."""
    frames, cur, dli = {}, None, None
    for r in records(refdir):
        if r[0] == "frame":
            cur = frames.setdefault(r[1], Frame(r[1]))
        elif r[0] == "fetch":
            cur.fetches.append(r[1:])
        elif r[0] == "insn":
            op = r[1]
            if dli is None:
                dli = []
                cur.dlis.append(dli)
                cur.reads.append([])
            dli.append(r[1:])
            if op == 0x40:          # RTI
                dli = None
        elif r[0] == "read" and dli is not None:
            cur.reads[-1].append((len(dli) - 1, r[1], r[2]))
    return frames


NMI_CYCLES = 7                  # the 6502's interrupt sequence (atari800's CPU_NMI)


def starts(refdir):
    """Each DLI's first cycle as the timing model takes it, {(frame, line): cycle}: irq.log's
    NMI cycle (atari800's ANTIC_xpos as CPU_NMI starts) plus the 7 the NMI takes. The handler's
    first instruction may start later: on a mode line's first line ANTIC takes its DMA before
    the drawing point, and an NMI that ends past it lets the CPU run after that DMA."""
    out = {}
    for line in open(os.path.join(refdir, "irq.log")):
        if line.startswith("nmi "):
            f = dict(kv.split("=") for kv in line.split()[1:])
            if int(f["nmist"][1:], 16) & 0x80:
                out[(int(f["frame"]), int(f["line"]))] = int(f["cycle"]) + NMI_CYCLES
    return out


def writes(refdir):
    """io.log's chip writes: {(frame, line, end cycle, pc): value} and the list in order
    (frame, line, cycle, pc, address, value)."""
    out, seq = {}, []
    for line in open(os.path.join(refdir, "io.log")):
        if line[0] != "w":
            continue
        m = IO.match(line)
        if m:
            fr, li, cy, pc, a, v = m.groups()
            w = (int(fr), int(li), int(cy), int(pc, 16), int(a, 16), int(v, 16))
            out[w[:4]] = w[5]
            seq.append(w)
    return out, seq


def insn_cycles(mem, ins, k):
    """Instruction k's cycles as atari800 counts them, its decoded form, and the chip register
    it writes (or None)."""
    op, pc, line, x, rx, ry = ins[k]
    d = decode.decode(mem, pc)
    c = clock.base(d.mnem, d.mode)
    base = c
    if d.mode in ("abx", "aby") and d.mnem not in STORES and d.mnem not in clock.RMW:
        r = rx if d.mode == "abx" else ry
        if ((d.operand & 0xFF) + r) > 0xFF:
            c += 1
    if d.mode == "izy" and d.mnem != "STA":
        if (mem[d.operand] + ry) > 0xFF:
            c += 1
    if d.mode == "rel" and k + 1 < len(ins):
        nxt = ins[k + 1][1]
        if nxt != pc + 2:
            c += 1 + (1 if (nxt ^ (pc + 2)) & 0xFF00 else 0)
    reg = None
    if d.mnem in STORES and d.mode in ("abs", "abx", "aby"):
        a = d.operand + (rx if d.mode == "abx" else ry if d.mode == "aby" else 0)
        if 0xD000 <= a < 0xD500:
            reg = a
    return c, base, d, reg


def steps(mem, ins, wv, frame):
    """A DLI's exact steps from its NMI, and the A500's from its handler's first instruction:
    ([(kind, reg, value, cycles)], [...]); and each exact step's traced (line, cycle). A write's
    value comes from io.log at its end."""
    exact, a500, traced = [], [], []
    acc = 0
    started = False
    for k, (op, pc, line, x, rx, ry) in enumerate(ins):
        c, base, d, reg = insn_cycles(mem, ins, k)
        kind, idx, v = KIND_INSN, 0, 0
        if reg is not None:
            v = wv.get((frame, line, x + c, pc))
            if v is None:
                v = wv.get((frame, line, 106, pc))     # a WSYNC write's end, as io.log has it
            if v is None:
                raise SystemExit(f"dli: frame {frame}: no io.log write for ${pc:04X} at line "
                                 f"{line} cycle {x + c}")
            idx = latch_index(reg)
            kind = KIND_WSYNC if reg == WSYNC else KIND_WRITE
        exact.append((kind, idx, v, c))
        traced.append((line, x))
        if not started:
            started = d.mnem == "JMP" and d.mode == "ind"
            continue
        if kind == KIND_INSN or 0x20 <= idx < 0x30:     # POKEY's sound: the latch, no step
            acc += base
            continue
        while acc > 255:
            a500.append((KIND_RUN, 0, 0, 255))
            acc -= 255
        if acc:
            a500.append((KIND_RUN, 0, 0, acc))
        acc = 0
        a500.append((kind, idx, v, base))
    return exact, a500, traced


def handler(mem, ins):
    """The DLI's handler: the address JMP (VDSLST) went to."""
    for k, (op, pc, *_rest) in enumerate(ins):
        if op == 0x6C and k + 1 < len(ins):
            return ins[k + 1][1]
    return None


if __name__ == "__main__":
    # --has-keeps REFDIR: exit 0 when REFDIR/trace-dli.bin has the keeps' records (a VBI's), as
    # refrun writes them since they were added; an older trace is run again (present_check.sh)
    if len(sys.argv) == 3 and sys.argv[1] == "--has-keeps":
        sys.exit(0 if any(r[0] == "vbi" for r in records(sys.argv[2])) else 1)
    sys.exit("usage: dli_trace.py --has-keeps REFDIR")
