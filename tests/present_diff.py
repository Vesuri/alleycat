#!/usr/bin/env python3
"""The presenter's host model against atari800's frames (make test-present, docs/runtime.md
"The presenter" and "The DLIs").

For each reference frame state (a `frame` state: its RAM and chip latch at the frame's line 0,
frame.bin, the colour bytes atari800 drew for that frame, and pm.bin, each scanline's players
and missiles as GTIA drew them, with the objects on each colour clock):

1. The presenter's input, as the A500's delivery gives it, rebuilt from the reference's traces of
   that frame (io.log, irq.log, trace-dli.bin): the latch after the writes before the frame's
   first DLI, as the VBI leaves it; each DLI from the latch as the code before it left it, its
   steps exact from its NMI (tests/dli_trace.py: every instruction at atari800's cycles, from the
   NMI's end, irq.log's cycle and the NMI's 7); and main code's HPOS and SIZE writes at their line and cycle
   (presentPmWrite), told apart by the interrupts' entries and RTIs; and main code's colour
   writes that change the latch, at theirs (presentColWrite), the top's colours the latch at the
   frame's line 0. PM memory is given as ANTIC
   fetched it on each line (pm.bin's GRAFP0-3 and GRAFM): the game rewrites it while the frame
   is drawn, and the A500 reads it at the next VBI.
2. src/runtime/present.cpp, built for the host (tests/present_shim.cpp), presents it.
3. tools/copper_decode.py decodes the copper list, the planes and the sprites into the frame, as
   12-bit colours, colour indexes and the sprites on each pixel.
4. Compared with frame.bin, pixel by pixel over atari800's visible columns, frame x 24-359 (it
   writes 0 outside them, MEASURED), which the A500's display window shows:
   - the colour bytes: each pixel's index through the presenter's colour changes, against
     atari800's byte (GTIA ignores bit 0);
   - the 12-bit colours: the copper's, against kAtariPalette of atari800's byte;
   and the objects on each pixel of the window, the sprites' as the
   presenter maps them, against pm.bin's: the sprite words and positions (under PRIOR $18 none
   where the planes show PF0 or PF1 and a player is among them, as atari800 draws it; under the
   fifth player the missiles as one class; under a double-width player's half the objects GTIA
   draws under it that the presenter clears, pm_compare). A copper line may
   hold no more than MOVE_BUDGET MOVEs after its WAIT in the display.
   On the direct path the copper list shows the converted planes, and its own on the HSCROL
   lines; on the copy path (the shim's PRESENT_COPY=1) only its own (O19). On a frame
   with an HSCROL line a screen byte changed and built into another list,
   then the frame recoloured into the first, equals the recoloured frame presented from scratch,
   and so does the frame with HSCROL set on the line above an HSCROL line, which moves those
   below in the own planes (own_planes_check).
5. The marks (T9): a second frame with no marks converts nothing and builds nothing; a marked
   screen byte or glyph converts again the slots that show it, and the frame equals one
   presented from scratch.
6. The colours alone: the frame again, unmarked, with every colour register of the top, of each
   DLI's latch and of the DLIs' colour writes changed, builds the copper list alone
   (recoloured, nothing converted), and equals the frame presented from scratch with those
   colours. So does the frame with the top's colours as they were, with every DLI's changed,
   and with the last DLI's writes alone, which change the last bands' values and not their
   number; at least one frame of the run's must recolour so. So does, and differs from the frame
   before, the frame with main code's colour writes alone changed, where it has any.
   Main code's colour writes past the display's end, and the next frame's after them, change
   nothing: the copper list is the same, word for word.
7. PRIOR $18: a pixel where PF0 or PF1 covers a player, its screen byte changed to a character
   whose pixel there is the background and marked alone, shows the player and equals the frame
   presented from scratch; so does the change built into another list, then the frame
   recoloured into the first. At least one frame of a run that has such a pixel must be checked
   so.
8. VSCROL (vscrol_check), on a frame whose display list has a VSCROL region: the frame again,
   unmarked, with another VSCROL in the top and every DLI's latch, converts its lines again,
   equals the frame presented from scratch with it and differs from the frame before; with a
   DLI's write of another VSCROL it stops.

usage: present_diff.py LIB REFDIR [STATE...] [--gen=CAPDIR] [--expect-fail]
Last line "present: ok (...)" or "present: FAIL ...".
"""
import ctypes
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copper_decode  # noqa: E402
import dli_gen  # noqa: E402
import dli_trace  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H = copper_decode.W, copper_decode.H
PLANE = 240 * 42
COLOURS = 16                # the presenter's colour indexes (runtime.h, kPresentColours)
SPRITE_WORDS = 2 + 2 * 240 + 2
# The colour index of each sprite colour register (present.cpp's kColourReg)
REG_ENTRY = {17: 6, 18: 7, 21: 8, 22: 9, 25: 10, 26: 11, 27: 12, 29: 13, 30: 14, 31: 15}
# pm.bin: per scanline 8-247, 32 bytes of registers, then the objects on each colour clock from
# colour clock 32 (tools/atari800/refrun.c)
PM_REGS, PM_REC = 32, 32 + 192
X_WINDOW = (24, 360)        # the A500's display window, in frame x
# The MOVEs a copper line holds after its WAIT (h $07) before the window's first pixel, colour
# clock 64: a MOVE takes 4 colour clocks (INFERRED from the Hardware Reference Manual's copper
# timing, two memory cycles a word on alternate cycles), so 14, less one for the WAIT's wake-up.
MOVE_BUDGET = 13


def palette():
    s = open(os.path.join(ROOT, "src", "runtime", "palette.h")).read()
    body = s.split("{", 1)[1].split("}", 1)[0]
    vals = [int(v, 16) for v in re.findall(r"0x([0-9A-Fa-f]{3})", body)]
    assert len(vals) == 256
    return vals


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


def read_latch(path):
    latch = bytearray(0x50)
    for line in open(path):
        m = re.match(r"(gtia|pokey|pia|antic) \$([0-9A-F]{4}) \$([0-9A-F]{2})", line)
        if m:
            i = latch_index(int(m.group(2), 16))
            if i is not None:
                latch[i] = int(m.group(3), 16)
    return latch


def frame_events(refdir, frame):
    """The frame's chip writes and NMIs, in order: (instructions, kind, address, value)."""
    key = f" frame={frame} "
    ev = []
    for line in open(os.path.join(refdir, "io.log")):
        if key in line and line[0] == "w":
            f = dict(kv.split("=") for kv in line.split()[1:])
            ev.append((int(f["instructions"]), 1, int(f["addr"][1:], 16), int(f["value"][1:], 16)))
    for line in open(os.path.join(refdir, "irq.log")):
        if key in line and line.startswith("nmi "):
            f = dict(kv.split("=") for kv in line.split()[1:])
            ev.append((int(f["instructions"]), 0, int(f["line"]), int(f["nmist"][1:], 16)))
    ev.sort()
    return ev


def inputs(refdir, state):
    """The latch as the VBI leaves it (before the frame's first DLI), the latch as each DLI's
    NMI finds it, and the DLIs' scanlines."""
    d = os.path.join(refdir, state)
    info = dict(l.split(None, 1) for l in open(os.path.join(d, "info.txt")).read().splitlines())
    if info["reason"] != "frame":
        raise SystemExit(f"present: {state} is not a frame state")
    frame = int(info["frame"])
    latch = read_latch(os.path.join(d, "chips.txt"))
    starts, lines = [], []
    for _, kind, a, v in frame_events(refdir, frame):
        if kind == 0:
            if v & 0x80:                        # NMIST: a DLI
                starts.append(bytes(latch))
                lines.append(a)
            else:                               # the VBI: the frame's display is over
                break
            continue
        i = latch_index(a)
        if i is not None:
            latch[i] = v
    top = starts[0] if starts else bytes(latch)
    return frame, top, starts, lines


def frame_trace(refdir, frames):
    """The io.log writes and irq.log entries of the frames given, in order: (instructions, order,
    kind, fields). A write comes before an interrupt entry with its instruction count (the
    entry follows the instruction)."""
    pat = "|".join(f" frame={f} " for f in frames)
    ev = []
    for name in ("io.log", "irq.log"):
        out = subprocess.run(["grep", "-E", pat, os.path.join(refdir, name)],
                             capture_output=True, text=True).stdout
        for line in out.splitlines():
            kind = line.split()[0]
            if kind == "r":
                continue
            f = dict(kv.split("=") for kv in line.split()[1:])
            order = 1 if kind in ("nmi", "irq", "brk") else 0
            ev.append((int(f["instructions"]), order, kind, f))
    ev.sort(key=lambda e: (e[0], e[1]))
    return ev


# The cycles of the instructions that write HPOS and SIZE (the 6502's): the trace gives a write's
# cycle as its instruction's end (atari800 counts an instruction's cycles as it starts it), and
# presentPmWrite takes its start.
STORE_CYCLES = {0x8C: 4, 0x8D: 4, 0x8E: 4, 0x99: 5, 0x9D: 5, 0x81: 6, 0x91: 6}


def pm_inputs(refdir, state, frame, ram, latch):
    """The HPOS and SIZE registers the VBI leaves (latch index: value), and main code's writes
    as presentPmWrite takes them: (line, cycle, register, value). A DLI's come with its steps.
    Also main code's colour writes (COLPM0-3, COLPF0-3, COLBK) as presentColWrite takes them,
    those that change the latch (entries.s, COLLATCH), from the latch at the frame's line 0
    (`latch`, which every write of the frame changes, a DLI's too)."""
    top, writes, cols = {}, [], []
    latch = list(latch)
    stack = []
    for _, _, kind, f in frame_trace(refdir, (frame - 1, frame)):
        fr = int(f["frame"])
        if kind == "nmi":
            nmist = int(f["nmist"][1:], 16)
            if fr == frame and nmist & 0x40:       # the frame's VBI: its display is over
                break
            stack.append("dli" if nmist & 0x80 else "vbi")
        elif kind in ("irq", "brk"):
            stack.append(kind)
        elif kind == "rti":
            if stack:
                stack.pop()
        elif kind == "w" and fr == frame:
            a = int(f["addr"][1:], 16)
            ctx = stack[-1] if stack else "main"
            if a & 0xFF00 == 0xD000 and 0x12 <= (a & 0x1F) <= 0x1A:
                reg, v = a & 0x1F, int(f["value"][1:], 16)
                if ctx == "main" and v != latch[reg]:
                    pc = int(f["pc"][1:], 16)
                    if ram[pc] not in STORE_CYCLES:
                        raise SystemExit(f"present: {state}: a colour write by opcode "
                                         f"${ram[pc]:02X} at ${pc:04X}")
                    cols.append((int(f["line"]), int(f["cycle"]) - STORE_CYCLES[ram[pc]], reg, v))
                latch[reg] = v
                continue
            if a & 0xFF00 != 0xD000 or (a & 0x1F) > 0x0C:
                continue
            reg, v = a & 0x1F, int(f["value"][1:], 16)
            if ctx == "vbi":
                top[reg] = v
            elif ctx == "main":
                pc = int(f["pc"][1:], 16)
                if ram[pc] not in STORE_CYCLES:
                    raise SystemExit(f"present: {state}: an HPOS or SIZE write by opcode "
                                     f"${ram[pc]:02X} at ${pc:04X}")
                start = int(f["cycle"]) - STORE_CYCLES[ram[pc]]
                writes.append((int(f["line"]), start, reg, v))
            elif ctx != "dli":
                raise SystemExit(f"present: {state}: an HPOS or SIZE write in an {ctx} handler")
    return top, writes, cols


def pm_records(refdir, state):
    data = open(os.path.join(refdir, state, "pm.bin"), "rb").read()
    assert len(data) == 240 * PM_REC
    return [data[y * PM_REC:(y + 1) * PM_REC] for y in range(240)]


def pm_memory(ram, recs):
    """The guest memory with PM memory as ANTIC fetched it on each line (PMBASE $A0, single
    line): the frame's GRAFP0-3 and GRAFM."""
    m = bytearray(ram)
    for y, r in enumerate(recs):
        s = y + 8
        if r[24] & 0x10 == 0 or r[24] & 0x0C == 0:
            continue
        m[0xA300 + s] = r[4]
        for n in range(4):
            m[0xA400 + 0x100 * n + s] = r[n]
    return bytes(m)


def objects(cover):
    """The Atari objects of a decoded pixel's sprites: bits 0-3 players, 4-7 missiles."""
    o = cover & 0x0F
    for n in range(4):
        if cover & (1 << (4 + n)):
            if n == 0 and cover & (1 << 12):
                o |= 0x04               # sprite 4, colour 3: player 2's right half
            elif n == 2 and cover & (1 << 14):
                o |= 0x08               # sprite 6, colour 3: player 3's right half
            else:
                o |= 0x10 << n
    return o


def pm_compare(cover, recs, playfield):
    """Pixels of the display window whose objects differ from pm.bin's, the pixels with an
    object there, and the object pixels outside the window (the A500 does not show them).
    Under PRIOR $18 a pixel whose playfield (the decoded planes' index, playfield) is PF0 or PF1
    shows none of its objects where a player is one of them: atari800 draws the playfield there
    (antic.c's ANTIC_SetPrior and pm_lookup_table, PL_11), and the presenter clears the sprites'
    bits; a missile's alone shows. Under the fifth player (PRIOR bit 4) the missiles are one
    class: all are COLPF3, and the presenter moves one beside a double-width player's half onto
    another missile's sprite. Where a double-width player's half shows, the objects GTIA draws
    under it whose sprites are in front of its own (player 3 under player 2's, the missiles under
    player 3's) are not on the pixel: the presenter clears them there."""
    bad, n, outside, rows = 0, 0, 0, set()
    for y in range(H):
        cov = recs[y][PM_REGS:]
        under = recs[y][23] & 0x3F == 0x18
        fifth = recs[y][23] & 0x10
        for x in range(W):
            want = cov[x // 2]
            if not X_WINDOW[0] <= x < X_WINDOW[1]:
                outside += want != 0
                continue
            if under and want & 0x0F and playfield[y][x] in (1, 2):
                want = 0
            c = cover[y][x]
            got = objects(c)
            if fifth:
                want = want & 0x0F | (0x10 if want & 0xF0 else 0)
                got = got & 0x0F | (0x10 if got & 0xF0 else 0)
            # the objects the presenter clears under a half GTIA draws over them, whose sprites
            # are in front of the half's: player 3 under player 2's, the missiles under player 3's
            if c & 0x1010 == 0x1010:
                got |= want & 0x08
            if c & 0x4040 == 0x4040:
                got |= want & 0xF0
            n += want != 0 or got != 0
            if got != want:
                bad += 1
                rows.add(y)
    return bad, n, outside, rows


class Input:
    """A frame's presenter input: the top, each DLI (the latch as its NMI finds it, its start
    cycle, its steps (kind, latch index, value, cycles)), main code's HPOS and SIZE writes, and its
    colour writes."""

    def __init__(self, top, dlis, pm, col=()):
        self.top, self.dlis, self.pm, self.col = top, dlis, pm, list(col)

    def recoloured(self, top=True, last=False):
        """Every colour register changed: COLPF0-3 and COLBK in the top and main code's colour
        writes (unless not top), in each DLI's latch, and in the DLIs' writes; if last, the last
        DLI's writes alone."""
        def latch(lt):
            b = bytearray(lt)
            for i in COLOUR_REGS:
                b[i] ^= 0x24
            return bytes(b)
        dlis = [(lt if last else latch(lt), x0,
                 [(k, r, v ^ 0x24 if k == dli_trace.KIND_WRITE and r in COLOUR_REGS else v, c)
                  for k, r, v, c in st])
                if not last or i == len(self.dlis) - 1 else (lt, x0, st)
                for i, (lt, x0, st) in enumerate(self.dlis)]
        col = [(l, c, r, v ^ 0x24 if r in COLOUR_REGS and top else v)
               for l, c, r, v in self.col]
        return Input(latch(self.top) if top else self.top, dlis, self.pm, col)


COLOUR_REGS = (0x16, 0x17, 0x18, 0x19, 0x1A)
VSCROL = 0x45


class Lib:
    def __init__(self, path):
        L = ctypes.CDLL(path)
        L.present_init()
        L.present_frame.restype = ctypes.c_char_p
        L.present_planes.restype = ctypes.POINTER(ctypes.c_uint8)
        L.present_converted.restype = ctypes.POINTER(ctypes.c_uint8)
        L.present_copper.restype = ctypes.POINTER(ctypes.c_uint16)
        L.present_marked.restype = ctypes.c_uint8
        L.present_sprites.restype = ctypes.POINTER(ctypes.c_uint16)
        self.L = L
        self.planes_chip = list((ctypes.c_uint32 * 3).in_dll(L, "present_planes_chip"))
        self.copper_chip = list((ctypes.c_uint32 * 3).in_dll(L, "present_copper_chip"))
        self.sprites_chip = list((ctypes.c_uint32 * 3).in_dll(L, "present_sprites_chip"))
        self.converted_chip = ctypes.c_uint32.in_dll(L, "present_converted_chip").value
        self.own_plane = ctypes.c_uint32.in_dll(L, "present_own_plane").value
        self.copy = bool(ctypes.c_uint32.in_dll(L, "present_copy").value)

    def present(self, ram, inp, mark_all, list_=0):
        buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(ram)
        self.L.present_memory(buf, 1 if mark_all else 0)
        return self.run(inp, list_)

    def collect(self, inp):
        self.L.present_top((ctypes.c_uint8 * 0x50).from_buffer_copy(inp.top))
        for latch, x0, steps in inp.dlis:
            self.L.present_dli_begin((ctypes.c_uint8 * 0x50).from_buffer_copy(latch), x0)
            at = 0
            for kind, reg, value, cycles in steps:
                self.L.present_dli_step(at, kind, reg, value, cycles)
                at += cycles
            self.L.present_dli_end()
        for w in inp.pm:
            self.L.present_pm_write(*w)
        for w in inp.col:
            self.L.present_col_write(*w)

    def run(self, inp, list_=0):
        self.collect(inp)
        why = self.L.present_frame(list_)
        return why.decode() if why else None

    def stats(self):
        out = (ctypes.c_uint32 * 13)()
        self.L.present_stats(out)
        return list(out)

    def changes(self):
        n = min(self.stats()[2], 256)
        out = (ctypes.c_uint8 * (1 + COLOURS))()
        res = []
        for i in range(n):
            self.L.present_change(i, out)
            res.append((out[0], list(out[1:1 + COLOURS])))
        return res

    def reader(self, list_=0):
        planes = bytes(self.L.present_planes(list_)[0:3 * self.own_plane])
        conv = bytes(self.L.present_converted()[0:3 * PLANE])
        cop = words_bytes(self.L.present_copper(list_), 4096)
        spr = words_bytes(self.L.present_sprites(list_), 8 * SPRITE_WORDS)
        pc, cc, sc = self.planes_chip[list_], self.copper_chip[list_], self.sprites_chip[list_]

        def read(a, n):
            for base, mem in ((pc, planes), (self.converted_chip, conv), (cc, cop), (sc, spr)):
                if base <= a and a + n <= base + len(mem):
                    return mem[a - base:a - base + n]
            raise copper_decode.DecodeError(f"a read of ${a:06X} outside the presenter's memory")
        return read, cc

    def shown_planes(self, list_=0):
        """Each address list_'s copper list points BPL1PT at, in order (after each MOVE of
        BPL1PTL, with the last BPL1PTH)."""
        cop = self.L.present_copper(list_)
        hi, out = 0, []
        for i in range(0, self.stats()[4], 2):
            if cop[i] == 0x00E0:
                hi = cop[i + 1]
            elif cop[i] == 0x00E2:
                out.append(hi << 16 | cop[i + 1])
        return out

    def decode(self, list_=0):
        read, start = self.reader(list_)
        return copper_decode.frame(read, start)


def words_bytes(words, n):
    out = bytearray()
    for i in range(n):
        w = words[i]
        out += bytes((w >> 8, w & 0xFF))
    return bytes(out)


def compare(lib, ref_frame, mask, pal, what):
    """Mismatches of the presented frame against the reference: (bytes, rgb, compared, rows).
    mask: pixels left out."""
    rgb, index, _, _ = lib.decode()
    changes = lib.changes()
    if lib.stats()[2] > 256:
        raise SystemExit("present: more colour changes than the record holds")
    cols, k = [], 0
    cur = None
    for s in range(8, 248):
        while k < len(changes) and changes[k][0] <= s:
            cur = changes[k][1]
            k += 1
        cols.append(cur)
    bad_b = bad_c = n = 0
    rows = {}
    for y in range(H):
        for x in range(*X_WINDOW):
            if mask and mask[y][x]:
                continue
            n += 1
            want = ref_frame[y * W + x]
            i = index[y][x]
            i = 0 if i < 0 else REG_ENTRY.get(i, i if i < 6 else None)
            got = cols[y][i] if i is not None else None
            if got is None or (got & 0xFE) != (want & 0xFE):
                bad_b += 1
                rows.setdefault(y, 0)
                rows[y] += 1
            if rgb[y][x] != pal[want]:
                bad_c += 1
    return bad_b, bad_c, n, rows


def state_inputs(refdir, state, trace):
    """A state's presenter input (Input), its DLIs' lines, the guest memory with PM memory as
    fetched, pm.bin's records and frame.bin."""
    frame, top, starts, lines = inputs(refdir, state)
    d = os.path.join(refdir, state)
    latch = read_latch(os.path.join(d, "chips.txt"))
    ram = open(os.path.join(d, "ram.bin"), "rb").read()
    vbi, pm, col = pm_inputs(refdir, state, frame, ram, latch)
    top = bytearray(top)
    for r in range(0x0D):
        top[r] = vbi.get(r, latch[r])
    for r in range(0x12, 0x1B):         # main code's colour writes from the frame's line 0
        top[r] = latch[r]
    frames, wv, x0s = trace
    F = frames.get(frame)
    if F is None or len(F.dlis) != len(starts):
        raise SystemExit(f"present: {state}: the trace has {len(F.dlis) if F else 0} DLIs in frame "
                         f"{frame}, irq.log {len(starts)}")
    dlis, a500 = [], []
    for latch_k, ins, line in zip(starts, F.dlis, lines):
        if ins[0][2] != line:
            raise SystemExit(f"present: {state}: a DLI's first instruction at line {ins[0][2]}, "
                             f"its NMI at {line}")
        exact, steps500, _ = dli_trace.steps(ram, ins, wv, frame)
        if state_inputs.gen:
            h = dli_trace.handler(ram, ins)
            k = F.dlis.index(ins)
            steps500 = dli_gen.checked(state_inputs.gen, h, F.reads[k], steps500,
                                       f"{state} line {line}", state_inputs.gen_bad)
        dlis.append((latch_k, x0s[(frame, line)], exact))
        a500.append((latch_k, dli_trace.X0_A500, steps500))
    recs = pm_records(refdir, state)
    mem = pm_memory(ram, recs)
    ref = open(os.path.join(d, "frame.bin"), "rb").read()
    state_inputs.a500 = Input(bytes(top), a500, pm, col)
    state_inputs.col = col
    return frame, Input(bytes(top), dlis, pm, col), lines, mem, recs, ref


state_inputs.gen, state_inputs.gen_bad = None, []


def check_sprites(lib, state, frame, pm, recs, failures):
    """The objects on each pixel against pm.bin's, and the copper lines' MOVEs; a summary."""
    st = lib.stats()
    cover = lib.decode()[3]
    bad, n, outside, rows = pm_compare(cover, recs, copper_decode.frame.playfield)
    if bad:
        rs = sorted(rows)
        failures.append(f"{state}: {bad} pixels' players and missiles differ from atari800's, on "
                        f"{len(rs)} rows {rs[:12]}")
    if st[10] > MOVE_BUDGET:
        failures.append(f"{state}: a copper line holds {st[10]} MOVEs after its WAIT, more than "
                        f"{MOVE_BUDGET}")
    return (f"{n} pixels with players or missiles in the window, {outside} outside it; "
            f"{st[8]} sprite lines, {st[9]} sprite moves, {len(pm)} HPOS and SIZE writes in main "
            f"code, at most {st[10]} MOVEs a line")


def main():
    argv = sys.argv[1:]
    expect_fail = "--expect-fail" in argv
    args = [a for a in argv if not a.startswith("--")]
    if len(args) < 2:
        sys.exit(__doc__.strip().splitlines()[-2])
    lib = Lib(args[0])
    refdir = args[1]
    pal = palette()
    failures = []
    total = 0
    pm_changed = [0]
    dli_recoloured = [0]
    main_recoloured = [0]
    masked, unmasked = [0], [0]
    snapped = [0]
    vscrolled = [0]
    owned = [0]
    trace = (dli_trace.load(refdir), dli_trace.writes(refdir)[0], dli_trace.starts(refdir))
    state_inputs.gen = dli_gen.from_args(argv)
    for state in args[2:]:
        frame, inp, lines, ram, recs, ref = state_inputs(refdir, state, trace)
        a500 = state_inputs.a500
        # the A500's steps (docs/runtime.md, "The DLIs"): must not stop; their differences reported
        why = lib.present(ram, a500, True)
        if why:
            failures.append(f"{state}: the presenter stopped on the A500's steps: {why}")
            continue
        a_b, _, _, a_rows = compare(lib, ref, None, pal, state)
        a_pm = pm_compare(lib.decode()[3], recs, copper_decode.frame.playfield)
        why = lib.present(ram, inp, True)
        if why:
            failures.append(f"{state}: the presenter stopped: {why}")
            continue
        st = lib.stats()
        # O19: on the direct path the converted planes on show, the list's own on the HSCROL
        # lines; on the copy path only the list's own
        scrolled = has_hscrol(ram, inp.top)
        own = lib.planes_chip[0]
        pts = lib.shown_planes(0)
        n_own = sum(own <= a < own + lib.own_plane for a in pts)
        n_conv = sum(lib.converted_chip <= a < lib.converted_chip + PLANE for a in pts)
        if lib.copy:
            bad_pts = n_conv or n_own != len(pts) or not n_own
        else:
            bad_pts = n_own + n_conv != len(pts) or not n_conv or bool(n_own) != scrolled
        if bad_pts:
            failures.append(f"{state}: the copper list points the planes at "
                            f"{[f'${a:06X}' for a in pts]}: {n_conv} into the converted planes, "
                            f"{n_own} into its own, with{'' if scrolled else ' no'} HSCROL line"
                            f"{' (the copy path)' if lib.copy else ''}")
        if scrolled:
            ir, _ = trace[0][frame].lines()
            check_plane_switches(lib, state, ir, failures)
        _, _, coper, _ = lib.decode()
        bad_b, bad_c, n, rows = compare(lib, ref, None, pal, state)
        total += n
        print(f"present: {state} (frame {frame}): {n} pixels compared; {len(inp.dlis)} DLIs at "
              f"lines {lines}, the copper's at {[c + 8 for c in coper]}; {st[11]} DLI steps, "
              f"{st[12]} bands; {st[1]} slots converted, {st[2]} colour changes, {st[4]} copper "
              f"words")
        print(f"present: {state}: {check_sprites(lib, state, frame, inp.pm, recs, failures)}")
        print(f"present: {state}: the A500's steps: {a_b} colour bytes on {len(a_rows)} rows "
              f"{sorted(a_rows)[:8]}, {a_pm[0]} pixels' objects differ from atari800's")
        if bad_b or bad_c:
            rs = sorted(rows)
            failures.append(f"{state}: {bad_b} colour bytes and {bad_c} 12-bit colours differ, "
                            f"on {len(rs)} rows {rs[:12]}")
        # with NMIEN's DLIs off (at the frame's line 0, and no NMI in it), the display list's DLI
        # bits still request the copper's, whose handler does nothing (entries.s): no NMI to
        # compare them with
        nmien = read_latch(os.path.join(refdir, state, "chips.txt"))[0x4E]
        if not lines and not nmien & 0x80:
            print(f"present: {state}: NMIEN ${nmien:02X}, no DLIs; the copper's requests not "
                  f"compared")
        elif [c + 8 for c in coper] != lines[:len(coper)] or len(coper) != len(lines):
            failures.append(f"{state}: the copper's DLI lines {[c + 8 for c in coper]} are not "
                            f"the reference's {lines}")

        # the marks: nothing marked converts nothing, and the frame is unchanged
        before = lib.decode()[0]
        conv0 = lib.stats()[1]
        same0 = lib.stats()[7]
        why = lib.run(inp)
        conv1 = lib.stats()[1]
        if why or conv1 != conv0 or lib.decode()[0] != before or lib.stats()[7] != same0 + 1:
            failures.append(f"{state}: a frame without marks converted {conv1 - conv0} slots "
                            f"or built a list")
        # PM memory changed (the players' nonzero bytes of $A400-$A7FF, each to another nonzero
        # byte, so that no object appears on a new line; marked by granule and PM row): the
        # sprites are built again, not kept, and equal those of the frame presented from
        # scratch. With the players' DMA on (DMACTL bit 3, GRACTL bit 1), a player in the
        # window and a changed byte on a line the sprites show, they must differ from the
        # frame's before
        spr0 = lib.decode()[3]
        pram = bytearray(ram)
        for a in range(0xA400, 0xA800):
            if pram[a]:
                pram[a] = pram[a] ^ 0x0F or 0x1F
        dma = inp.top[0x40] & 0x08 and inp.top[0x1D] & 0x02
        buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(bytes(pram))
        lib.L.present_memory(buf, 0)
        for a in range(0xA400, 0xA800):     # as main code's stores mark them (T9)
            if pram[a] != ram[a]:
                lib.L.present_mark(a)
        why = lib.run(inp)
        spr1 = lib.decode()[3]
        why2 = lib.present(bytes(pram), inp, True)
        if why or why2:
            failures.append(f"{state}: the frame with PM memory changed stopped: {why or why2}")
        elif spr1 != lib.decode()[3]:
            failures.append(f"{state}: with PM memory changed, the sprites differ from those "
                            f"presented from scratch")
        elif spr1 != spr0:
            pm_changed[0] += 1
            failures += pm_wait_check(lib, state, ram, pram, inp, spr0, spr1)
        elif dma and any(objects(c) & 0x0F for row in spr0 for c in row[X_WINDOW[0]:X_WINDOW[1]]) \
                and any(pram[a] != ram[a] for a in range(0xA400 + 8, 0xA400 + 248)):
            failures.append(f"{state}: PM memory changed on the lines player 0 shows, and the "
                            f"sprites did not")
        lib.present(ram, inp, True)
        # the colours alone: COLBK and COLPF0-3 changed in the top, the DLIs' latches and writes
        rinp = inp.recoloured()
        st0 = lib.stats()
        why = lib.run(rinp)
        st1 = lib.stats()
        got = lib.decode()
        why2 = lib.present(ram, rinp, True)
        fresh = lib.decode()
        if why or why2:
            failures.append(f"{state}: the recoloured frame stopped: {why or why2}")
        elif st1[6] != st0[6] + 1 or st1[1] != st0[1]:
            failures.append(f"{state}: the recoloured frame was not built by the copper list "
                            f"alone ({st1[1] - st0[1]} slots converted)")
        elif got[0] != fresh[0] or got[2] != fresh[2]:
            failures.append(f"{state}: the recoloured frame differs from one presented from scratch")
        elif got[0] == before:
            failures.append(f"{state}: the recoloured frame shows the old colours")
        lib.present(ram, inp, True)
        # the DLIs' colours alone, the top's as they were: every DLI's, and the last DLI's
        # writes, which change the last bands' values and not their number. The bands differ
        # from the last frame built's in their colours only. And main code's colour writes alone,
        # which must show
        minp = Input(inp.top, inp.dlis, inp.pm,
                     [(l, c, r, v ^ 0x24 if r in COLOUR_REGS else v) for l, c, r, v in inp.col])
        for who, dinp in (("every DLI's", inp.recoloured(top=False)),
                          ("the last DLI's writes'", inp.recoloured(top=False, last=True)),
                          ("main code's", minp)):
            if dinp.dlis == inp.dlis and dinp.col == inp.col:
                continue
            st0 = lib.stats()
            why = lib.run(dinp)
            st1 = lib.stats()
            got = lib.decode()
            why2 = lib.present(ram, dinp, True)
            fresh = lib.decode()
            if why or why2:
                failures.append(f"{state}: the frame with {who} colours changed stopped: "
                                f"{why or why2}")
            elif st1[6] != st0[6] + 1 or st1[1] != st0[1]:
                failures.append(f"{state}: the frame with {who} colours changed was not built by "
                                f"the copper list alone ({st1[1] - st0[1]} slots converted)")
            elif got[0] != fresh[0] or got[2] != fresh[2]:
                failures.append(f"{state}: the frame with {who} colours changed differs from one "
                                f"presented from scratch")
            elif dinp is minp and got[0] == before:
                failures.append(f"{state}: the frame with main code's colours changed shows the "
                                f"old colours")
            elif dinp is minp:
                main_recoloured[0] += 1
            else:
                dli_recoloured[0] += 1
            lib.present(ram, inp, True)
        # main code ahead of the display (the A500's guest time may pass the display's end
        # within its frame): its writes from line 248 on, and the next frame's after them, are
        # none of this frame's
        if inp.col:
            ahead = inp.col + [(250, 0, inp.col[-1][2], inp.col[-1][3] ^ 0x24)] + \
                [(l, c, r, v ^ 0x42) for l, c, r, v in inp.col]
            why = lib.present(ram, Input(inp.top, inp.dlis, inp.pm, ahead), True)
            cop = lib.L.present_copper(0)[0:lib.stats()[4]]
            lib.present(ram, inp, True)
            if why or cop != lib.L.present_copper(0)[0:lib.stats()[4]]:
                failures.append(f"{state}: main code's colour writes past the display's end "
                                f"changed the frame{': ' + why if why else ''}")
        # a marked byte of each mode line's screen memory, then its first glyph, changed
        mram = bytearray(ram)
        for probe, (a, v) in enumerate(mark_targets(ram, inp.top)):
            mram[a] = v
            buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(bytes(mram))
            lib.L.present_memory(buf, 0)
            lib.L.present_mark(a)
            c0 = lib.stats()[1]
            why = lib.run(inp)
            inc = lib.decode()[0]
            c1 = lib.stats()[1]
            if why:
                failures.append(f"{state}: mark ${a:04X}: {why}")
                break
            if lib.L.present_marked(a):
                failures.append(f"{state}: mark ${a:04X} not cleared")
            why = lib.present(bytes(mram), inp, True)
            fresh = lib.decode()[0]
            if inc != fresh:
                failures.append(f"{state}: mark ${a:04X}: the frame differs from one presented "
                                f"from scratch ({c1 - c0} slots converted)")
            if c1 - c0 == 0:
                failures.append(f"{state}: mark ${a:04X} converted nothing")
            # back to the frame's own memory
            lib.present(bytes(mram), inp, True)
        if scrolled:
            own_planes_check(lib, state, ram, inp, failures)
            owned[0] += 1
            n = 8 * sum(1 for _, ir, _ in dl_ins(ram, inp.top) if ir & 15 and ir & 0x10)
            print(f"present: {state}: {n} HSCROL scanlines")
        snapped[0] += snap_check(lib, state, ram, inp, failures)
        if any(f[1] & 0x20 and f[1] & 15 >= 2 for f in trace[0][frame].fetches):
            vscrol_check(lib, state, ram, inp, failures)
            vscrolled[0] += 1
        # PRIOR $18: the playfield under a player it covers changed, marked alone
        r = unmask_check(lib, state, ram, inp, recs, failures)
        masked[0] += r is not None
        unmasked[0] += bool(r)

    if "pm-keys" in args[2:]:
        failures += empty_sprite_span_check(lib)
    nstates = len(args) - 2
    print(f"present: {total} pixels compared over {nstates} frames; {pm_changed[0]} frames' "
          f"sprites built again after PM memory changed; {dli_recoloured[0]} recoloured by their "
          f"DLIs' colours alone (every DLI's, the last DLI's writes')")
    if main_recoloured[0]:
        print(f"present: {main_recoloured[0]} frames recoloured by main code's colour writes alone")
    print(f"present: {owned[0]} frames with an HSCROL line: a change built into another list, "
          f"then the frame recoloured")
    if args[2:] and not dli_recoloured[0]:
        failures.append("no frame was recoloured by its DLIs' colours alone")
    if args[2:]:
        print(f"present: {snapped[0]} frames shown with a line's screen bytes kept as fetched")
        if not snapped[0]:
            failures.append("no frame was shown with a line's kept screen bytes")
    if vscrolled[0]:
        print(f"present: {vscrolled[0]} frames with a VSCROL region shown again with VSCROL changed, "
              f"and stopped on a DLI's VSCROL")
    if masked[0]:
        print(f"present: {masked[0]} frames show the playfield over a player (PRIOR $18), "
              f"{unmasked[0]} of them shown again with the playfield there changed")
        if not unmasked[0]:
            failures.append("no frame's player was shown again with the PF0 or PF1 over it changed")
    if state_inputs.gen:
        print(f"present: the A500's steps from the generated program: "
              f"{len(state_inputs.gen_bad)} DLIs differ from atari800's instructions'")
        failures += state_inputs.gen_bad
    if failures:
        for f in failures:
            print("present:", f)
    if expect_fail:
        if failures:
            print(f"present: ok (the plant fails: {len(failures)} findings)")
            return 0
        print("present: FAIL the plant was not detected")
        return 1
    if failures:
        print(f"present: FAIL {len(failures)} findings")
        return 1
    print(f"present: ok ({total} pixels, {nstates} frames)")
    return 0


def hscrol_ins(ram, top):
    """The addresses of the display list's mode-line instructions with HSCROL (bit 4 on modes
    2-15), walked from DLIST to its jump."""
    dl = top[0x42] | top[0x43] << 8
    out = []
    for _ in range(240):
        a, ins = dl, ram[dl]
        dl = (dl & 0xFC00) | ((dl + 1) & 0x3FF)
        mode = ins & 15
        if mode == 1:
            break
        if mode == 0:
            continue
        if ins & 0x10:
            out.append(a)
        if ins & 0x40:
            dl = (dl & 0xFC00) | ((dl + 2) & 0x3FF)
    return out


def has_hscrol(ram, top):
    return bool(hscrol_ins(ram, top))


def mode_line_of(ram, top, s):
    """Scanline s's display-list mode line, walked from DLIST: (mode, screen address, row within
    it), or None (a blank line, a jump, HSCROL)."""
    dl = top[0x42] | top[0x43] << 8
    line, ms = 8, 0
    for _ in range(240):
        ins = ram[dl]
        dl = (dl & 0xFC00) | ((dl + 1) & 0x3FF)
        mode = ins & 15
        if mode == 1:
            return None
        if mode == 0:
            n = ((ins >> 4) & 7) + 1
            if line <= s < line + n:
                return None
            line += n
            continue
        if ins & 0x40:
            ms = ram[dl] | ram[(dl & 0xFC00) | ((dl + 1) & 0x3FF)] << 8
            dl = (dl & 0xFC00) | ((dl + 2) & 0x3FF)
        n = {2: 8, 4: 8, 6: 8, 7: 16, 8: 8}.get(mode)
        if n is None:
            return None
        if line <= s < line + n:
            return None if ins & 0x10 else (mode, ms, s - line)
        line += n
        ms += {2: 40, 4: 40, 6: 20, 7: 20, 8: 10}[mode]
    return None


def unmask_check(lib, state, ram, inp, recs, failures):
    """Under PRIOR $18, a mode 4 pixel whose PF0 or PF1 covers a player: its screen byte changed
    to a character whose pixel there is the background, marked alone (PM memory unchanged), must
    show the player, as the frame presented from scratch does (the sprites masked against the
    planes are not kept once the planes change). None when no pixel covers a player; else
    whether the playfield there was changed."""
    lib.present(ram, inp, True)
    lib.decode()
    pf = copper_decode.frame.playfield
    spot = None
    for y in range(H):
        if recs[y][23] & 0x3F != 0x18:
            continue
        for x in range(32, 352):
            if recs[y][PM_REGS + x // 2] & 0x0F and pf[y][x] in (1, 2):
                spot = (y, x)
                break
        if spot:
            break
    if not spot:
        return None
    y, x = spot
    where = mode_line_of(ram, inp.top, y + 8)
    if not where or where[0] != 4:
        return False
    _, ms, r = where
    a = (ms & 0xF000) | ((ms + (x - 32) // 8) & 0x0FFF)
    k = ((x - 32) % 8) // 2
    cb = (inp.top[0x49] & 0xFC) << 8
    for code in range(128):
        if (ram[cb + code * 8 + r] >> (6 - 2 * k)) & 3:
            continue
        mram = bytearray(ram)
        mram[a] = code | (ram[a] & 0x80)
        if mram[a] == ram[a]:
            continue
        why = lib.present(bytes(mram), inp, True)
        fresh = lib.decode()
        if why or copper_decode.frame.playfield[y][x] in (1, 2):
            continue
        lib.present(ram, inp, True)
        buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(bytes(mram))
        lib.L.present_memory(buf, 0)
        lib.L.present_mark(a)
        why = lib.run(inp)
        got = lib.decode()
        if why:
            failures.append(f"{state}: the playfield over a player changed: {why}")
        elif got[0] != fresh[0] or got[3] != fresh[3]:
            failures.append(f"{state}: with the playfield over the player at row {y}, x {x} "
                            f"changed (${a:04X}), the frame differs from one presented from scratch")
        elif not got[3][y][x] & 0x0F:
            failures.append(f"{state}: with the playfield over the player at row {y}, x {x} "
                            f"changed, the player does not show there")
        # the same change built into another list, then the frame recoloured into the first:
        # it converts nothing, but shows the planes the other list's build converted (its own,
        # copied, on a frame with an HSCROL line), and its sprites, masked against the planes before the change, must be
        # masked again
        lib.present(ram, inp, True, 0)
        lib.L.present_memory(buf, 0)
        lib.L.present_mark(a)
        why = lib.run(inp, 1)
        rinp = inp.recoloured()
        why = why or lib.run(rinp, 0)
        got = lib.decode(0)
        why = why or lib.present(bytes(mram), rinp, True, 0)
        if why:
            failures.append(f"{state}: the playfield over a player changed in another list: {why}")
        else:
            fresh = lib.decode(0)
            if got[0] != fresh[0]:
                failures.append(f"{state}: with the playfield over a player changed in another "
                                f"list, the recoloured frame's playfield differs from one "
                                f"presented from scratch")
            elif got[3] != fresh[3]:
                failures.append(f"{state}: with the playfield over a player changed in another "
                                f"list, the recoloured frame's sprites differ from those "
                                f"presented from scratch")
        lib.present(ram, inp, True)
        return True
    return False


def dl_ins(ram, top):
    """The display list's instructions from DLIST to its jump: (address, IR, LMS address or
    None) for each mode line and blank line."""
    dl = top[0x42] | top[0x43] << 8
    out = []
    for _ in range(240):
        a, ins = dl, ram[dl]
        dl = (dl & 0xFC00) | ((dl + 1) & 0x3FF)
        mode = ins & 15
        if mode == 1:
            break
        ms = None
        if mode and ins & 0x40:
            ms = ram[dl] | ram[(dl & 0xFC00) | ((dl + 1) & 0x3FF)] << 8
            dl = (dl & 0xFC00) | ((dl + 2) & 0x3FF)
        out.append((a, ins, ms))
    return out


def check_plane_switches(lib, state, ir, failures):
    """Check the first plane's address at each switch against the reference fetch lines."""
    read, start = lib.reader()
    moves, _ = copper_decode.copper(read, start)
    top = next(value >> 8 for _, reg, value in moves if reg == copper_decode.DIWSTRT)
    actual, high = [], 0
    for line, reg, value in moves:
        if reg == copper_decode.BPLPT:
            high = value << 16
        elif reg == copper_decode.BPLPT + 2:
            actual.append((line, high | value))

    expected = []
    was_owned, own_row = None, 0
    for row, op in enumerate(ir[8:8 + H]):
        owned = lib.copy or bool(op & 0x10 and op & 15 in (2, 4))
        if owned != was_owned:
            address = (lib.planes_chip[0] + own_row * copper_decode.ROW if owned
                       else lib.converted_chip + row * copper_decode.ROW)
            expected.append((top + row if row else 0, address))
            was_owned = owned
        own_row += owned
    if actual != expected:
        failures.append(f"{state}: plane switches (Amiga line, address) {actual}, expected {expected}")


def own_planes_check(lib, state, ram, inp, failures):
    """A frame with an HSCROL line, whose lists show planes of their own there (O19). A screen
    byte of the first HSCROL line (one with LMS) changed and marked, built into list 1, then the
    frame recoloured into list 0, which converts nothing: list 0 must take the slots list 1's
    build converted, and equal the recoloured frame presented from scratch. Then HSCROL set on
    the mode line (2 or 4, with LMS) just above an HSCROL line with LMS: the HSCROL lines below
    move in the own planes with their bytes unchanged, and the frame built into the same list
    must equal the frame presented from scratch."""
    ins = dl_ins(ram, inp.top)
    first = next(((a, ir, ms) for a, ir, ms in ins if ir & 15 and ir & 0x10), None)
    if first and first[2] is not None:
        a = first[2] + 5
        mram = bytearray(ram)
        mram[a] ^= 0x05
        lib.present(ram, inp, True, 0)
        lib.present(ram, inp, True, 1)
        buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(bytes(mram))
        lib.L.present_memory(buf, 0)
        lib.L.present_mark(a)
        rinp = inp.recoloured()
        why = lib.run(inp, 1) or lib.run(rinp, 0)
        got = lib.decode(0)
        why = why or lib.present(bytes(mram), rinp, True, 0)
        if why:
            failures.append(f"{state}: own planes, ${a:04X} changed in another list: {why}")
        elif got[0] != lib.decode(0)[0]:
            failures.append(f"{state}: with ${a:04X} changed in another list, the recoloured "
                            f"frame's planes differ from those presented from scratch")
    for (a0, ir0, ms0), (a1, ir1, ms1) in zip(ins, ins[1:]):
        if ir0 & 15 in (2, 4) and not ir0 & 0x10 and ms0 is not None and \
                ir1 & 15 and ir1 & 0x10 and ms1 is not None:
            lib.present(ram, inp, True, 0)
            dram = bytearray(ram)
            dram[a0] |= 0x10
            buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(bytes(dram))
            lib.L.present_memory(buf, 0)
            why = lib.run(inp, 0)
            got = lib.decode(0)
            why = why or lib.present(bytes(dram), inp, True, 0)
            if why:
                failures.append(f"{state}: own planes, HSCROL set at ${a0:04X}: {why}")
            elif got[0] != lib.decode(0)[0]:
                failures.append(f"{state}: with HSCROL set at ${a0:04X}, the frame differs "
                                f"from one presented from scratch")
            break
    lib.present(ram, inp, True)


def vscrol_check(lib, state, ram, inp, failures):
    """A frame with a VSCROL region: the frame again, unmarked, with VSCROL another (v + 3 of
    0-7, in the top and in each DLI's latch), is walked again (its lines converted), equals the
    frame presented from scratch with it and differs from the frame before; a DLI's write of
    another VSCROL stops (the walk takes VSCROL from the top)."""
    lib.present(ram, inp, True)
    before = lib.decode()[0]
    v = (inp.top[VSCROL] + 3) & 7

    def vs(latch):
        b = bytearray(latch)
        b[VSCROL] = v
        return bytes(b)
    vinp = Input(vs(inp.top), [(vs(lt), x0, st) for lt, x0, st in inp.dlis], inp.pm, inp.col)
    c0 = lib.stats()[1]
    why = lib.run(vinp)
    c1 = lib.stats()[1]
    got = lib.decode()[0]
    why2 = lib.present(ram, vinp, True)
    fresh = lib.decode()[0]
    if why or why2:
        failures.append(f"{state}: the frame with VSCROL changed stopped: {why or why2}")
    elif c1 == c0:
        failures.append(f"{state}: the frame with VSCROL changed converted nothing")
    elif got != fresh:
        failures.append(f"{state}: the frame with VSCROL changed differs from one presented from "
                        f"scratch")
    elif got == before:
        failures.append(f"{state}: the frame with VSCROL changed shows the frame before")
    lt, x0, st = inp.dlis[-1]
    dinp = Input(inp.top, inp.dlis[:-1] + [(lt, x0, st + [(dli_trace.KIND_WRITE, VSCROL,
                                                            inp.top[VSCROL] ^ 1, 4)])], inp.pm,
                 inp.col)
    why = lib.present(ram, dinp, True)
    if not why or "VSCROL changes within a frame" not in why:
        failures.append(f"{state}: a DLI's write of VSCROL: {why or 'no stop'}")
    lib.present(ram, inp, True)


def snap_check(lib, state, ram, inp, failures):
    """The screen bytes kept as ANTIC fetched them (presentScreenStore, T17 point 4): a mode
    line's byte stored by main code after every line's fetch (scanline 247), changed and marked,
    shows as kept, and the next build shows memory; the same store before any line's fetch (the
    VBI's scanline 248) keeps nothing, and the frame shows memory. presentScreenShown, rt_keep's
    filter before the clock, holds the byte shown before the store and not after the first.
    Returns 1 when a byte whose change shows was tried."""
    lib.present(ram, inp, True)
    before = lib.decode()[0]
    for a, v in mark_targets(ram, inp.top):
        mram = bytearray(ram)
        mram[a] = v
        lib.present(bytes(mram), inp, True)
        fresh = lib.decode()[0]
        lib.present(ram, inp, True)
        if fresh == before:
            continue
        shown = []
        for line in (247, 248):
            lib.collect(inp)
            if not lib.L.present_screen_shown(a):
                failures.append(f"{state}: ${a:04X}, whose change shows, is shown by no unkept line "
                                f"(presentScreenShown)")
                return 1
            lib.L.present_screen_store(a, line, 0)
            if line == 247 and lib.L.present_screen_shown(a):
                failures.append(f"{state}: ${a:04X} kept after every line's fetch, yet a line "
                                f"that shows it is unkept (presentScreenShown)")
                return 1
            buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(bytes(mram))
            lib.L.present_memory(buf, 0)
            lib.L.present_mark(a)
            why = lib.L.present_frame(0)
            got = lib.decode()[0]
            why2 = lib.run(inp)
            after = lib.decode()[0]
            lib.present(ram, inp, True)
            if why or why2:
                failures.append(f"{state}: the kept screen bytes: {(why or why2).decode()}")
                return 1
            shown.append((got, after))
        (got, after), (early, _) = shown
        if got != before:
            failures.append(f"{state}: ${a:04X} stored after its line's fetch, and the frame does "
                            f"not show its line's bytes as fetched")
        elif after != fresh:
            failures.append(f"{state}: ${a:04X} stored after its line's fetch, and the next frame "
                            f"does not show memory")
        elif early != fresh:
            failures.append(f"{state}: ${a:04X} stored before any line's fetch, and the frame "
                            f"does not show memory")
        return 1
    return 0


def pm_wait_check(lib, state, ram, pram, inp, spr0, spr1):
    """The pacing waits' PM memory (presentPmWait), with PM memory ram's (sprites spr0) and
    pram's (spr1): a build after a wait shows PM memory as the wait found it, the stores since
    left out; a build with no wait since the last shows guest memory; the changes between two
    waits rebuild the sprites, and so do the stores left out once a build reads guest memory
    again. Returns the failures."""
    def store(mem, old):        # main code's stores, marked (T9)
        buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(bytes(mem))
        lib.L.present_memory(buf, 0)
        for a in range(0xA300, 0xA800):
            if mem[a] != old[a]:
                lib.L.present_mark(a)

    def sprites(what, want):
        why = lib.run(inp)
        if why:
            return [f"{state}: {what}: {why}"]
        return [] if lib.decode()[3] == want else [f"{state}: {what}: the sprites differ"]
    out = []
    lib.present(ram, inp, True)
    lib.L.present_pm_wait()
    store(pram, ram)
    out += sprites("PM memory changed after a pacing wait, built", spr0)
    lib.L.present_pm_wait()
    if any(not lib.L.present_marked(a) for a in range(0xA300, 0xA800) if ram[a] != pram[a]):
        out.append(f"{state}: a snapshot change left its display granule clear")
    out += sprites("then another wait, nothing stored, built", spr1)
    store(ram, pram)
    out += sprites("then PM memory changed, built with no wait since", spr0)
    lib.L.present_pm_wait()
    store(pram, ram)
    out += sprites("then a wait and PM memory changed, built", spr0)
    out += sprites("then built again with no wait since", spr1)
    if state == "present-title":
        out += pm_buffer_check(lib, state, ram, pram, inp, spr0, spr1)
        out += pm_display_check(lib, state, ram, inp)
    lib.present(ram, inp, True)
    return out


def empty_sprite_span_check(lib):
    """An occupied row entering a wide or clipped range changes how its sprite is built."""
    ram = bytearray(0x10000)
    ram[0x9000:0x9006] = bytes((0x42, 0, 0xB8, 0x41, 0, 0x90))
    top = bytearray(0x50)
    top[0] = 0x10
    top[3] = top[4] = top[5] = 0x52
    top[0x1B], top[0x1D] = 0x11, 3
    top[0x40], top[0x43], top[0x47], top[0x49] = 0x3E, 0x90, 0xA0, 0x50
    ram[0xA410], ram[0xA710], ram[0xA310], ram[0xA314] = 0x81, 0x81, 1, 4
    # The empty range starts and ends within a group with data. M0 is clipped
    # while M1 has data in the shared missile byte.
    moves = [(18, 0, 11, 1), (23, 0, 11, 0), (18, 0, 4, 0xF0), (23, 0, 4, 0x52)]
    why = lib.present(ram, Input(top, [], []), True)
    if why:
        return [f"empty sprite spans: initial frame stopped: {why}"]

    def reuse(what):
        before = lib.stats()
        why = lib.present(ram, Input(top, [], moves), False, 1)
        after = lib.stats()
        if why or before[:2] != after[:2]:
            return [f"empty sprite spans: {what} rebuilt the picture: {why or 'work counted'}"]
        return []

    def check(expected):
        why = lib.present(ram, Input(top, [], moves), False)
        if why:
            return [f"empty sprite spans: {why}"]
        words = lib.L.present_sprites(0)
        for (sp, line), want in expected.items():
            i = sp * SPRITE_WORDS + 2 + 2 * (line - 8)
            got = tuple(words[i:i + 2])
            if got != want:
                return [f"empty sprite spans: sprite {sp} line {line}: {got} instead of {want}"]
        return []

    empty = {(3, 16): (0, 0xC003), (3, 20): (0, 0), (4, 16): (0x3000, 0),
             (4, 20): (0, 0), (5, 20): (0, 0x3000), (6, 20): (0, 0)}
    failures = reuse("SIZE or HPOS changes on empty rows")
    lib.L.present_pm_wait()
    ram[0xA410] = 0x42
    top[0] = 0x20
    failures += reuse("a clipped player with PM snapshotted")
    failures += reuse("a clipped player on return to live PM")
    before = lib.stats()
    top[0] = 0x52
    why = lib.present(ram, Input(top, [], moves), False, 1)
    words = lib.L.present_sprites(1)
    if why or lib.stats()[0] != before[0] + 1 or tuple(words[18:20]) != (0x300C, 0):
        failures.append(f"empty sprite spans: a player moving into the window was not published: {why}")
    top[0] = 0x20
    failures += check(empty)
    ram[0xA717] = 0x80            # exactly at the closing line, at normal width
    empty[3, 23] = (0, 0xC000)
    failures += check(empty)
    ram[0xA714] = 0x81
    failures += check(empty | {(3, 20): (0, 0xF000), (6, 20): (15, 15)})
    ram[0xA714] = 0
    failures += check(empty)
    ram[0xA314] = 5
    failures += check(empty)
    ram[0xA314] = 4
    failures += check(empty)
    before = lib.stats()
    top[0x1A] = 0x24
    why = lib.present(ram, Input(top, [], moves), False)
    if why or lib.stats()[0] != before[0] + 1:
        failures.append(f"empty sprite spans: a changed palette did not publish: {why or 'no build'}")
    return failures


def pm_display_check(lib, state, ram, inp):
    """Returning to live PM reconverts only the mode line whose screen bytes changed."""
    why = lib.present(ram, inp, True)
    lib.L.present_pm_wait()
    why = why or lib.run(inp)
    before = lib.stats()[1]
    why = why or lib.run(inp)
    if why or lib.stats()[1] != before:
        return [f"{state}: unchanged PM screen converted on return to live memory: {why or 'extra rows'}"]

    # The title's first mode 6 line is in PM memory. Its first granule holds
    # only bytes from that line, so a single write can mark exactly eight rows.
    ms = next(ms for _, ir, ms in dl_ins(ram, inp.top) if ir & 15 == 6 and ms is not None)
    addr = ms + 1
    if not (0xA300 <= addr < 0xA800 and ms % 8 == 0):
        return [f"{state}: the mode 6 fixture's first screen granule moved"]
    updated = bytearray(ram)
    updated[addr] ^= 0x40
    lib.L.present_pm_wait()
    lib.L.present_mark(addr)
    why = lib.present(bytes(updated), inp, False)
    if why or lib.L.present_marked(addr):
        return [f"{state}: the snapshot build left the screen mark set: {why or hex(addr)}"]
    before = lib.stats()[1]
    why = lib.run(inp)
    count = lib.stats()[1] - before
    if why or count != 8:
        return [f"{state}: live PM screen converted {count} rows after one changed byte: {why or 'expected 8'}"]
    return []


def pm_buffer_check(lib, state, ram, pram, inp, spr0, spr1):
    """A row marked before a VBI lands after it, and only a list selected to build changes."""
    coloured = inp.recoloured()
    for lst, frame in enumerate((inp, coloured, inp)):
        why = lib.present(ram, frame, True, lst)
        if why or lib.decode(lst)[3] != spr0:
            return [f"{state}: cannot initialise PM list {lst}: {why or 'wrong sprites'}"]

    y = next(y for y, (before, after) in enumerate(zip(spr0, spr1)) if before != after)
    row = y + 8
    writes = [a for a in range(0xA300 + row, 0xA800, 256) if ram[a] != pram[a]]
    lib.L.present_pm_before_store(writes[0])
    why = lib.run(inp)
    if why or lib.decode()[3] != spr0:
        return [f"{state}: the VBI before the PM write changed the sprites: {why or 'wrong rows'}"]
    for i, a in enumerate(writes):
        if i:
            lib.L.present_pm_before_store(a)
        lib.L.present_pm_after_store(a, pram[a])
    expected = list(spr0)
    expected[y] = spr1[y]
    for lst, frame in ((0, inp), (2, coloured), (1, inp)):
        before = {i: lib.reader(i)[0](lib.sprites_chip[i], 16 * SPRITE_WORDS)
                  for i in range(3) if i != lst}
        why = lib.run(frame, lst)
        if why or lib.decode(lst)[3] != expected:
            return [f"{state}: PM list {lst} lost the row written after the VBI: {why or 'wrong rows'}"]
        if any(lib.reader(i)[0](lib.sprites_chip[i], len(data)) != data for i, data in before.items()):
            return [f"{state}: PM list {lst}'s build wrote another list's sprite words"]
    return []


def mark_targets(ram, top):
    """A screen byte of the first mode line of each mode in the display list, and its glyph's
    first byte: (address, a new value)."""
    dl = top[0x42] | top[0x43] << 8
    seen, out = set(), []
    chbase = top[0x49]
    for _ in range(200):
        ins = ram[dl]
        dl = (dl & 0xFC00) | ((dl + 1) & 0x3FF)
        mode = ins & 15
        if mode == 1:
            if ins & 0x40:
                break
            dl = ram[dl] | ram[(dl & 0xFC00) | ((dl + 1) & 0x3FF)] << 8
            continue
        if mode == 0:
            continue
        if ins & 0x40:
            ms = ram[dl] | ram[(dl & 0xFC00) | ((dl + 1) & 0x3FF)] << 8
            dl = (dl & 0xFC00) | ((dl + 2) & 0x3FF)
            if mode not in seen:
                seen.add(mode)
                a = ms + 5
                out.append((a, ram[a] ^ 0x05))
                if mode != 8:
                    cb = ((chbase & (0xFC if mode <= 4 else 0xFE)) << 8)
                    code = ram[a] & (0x7F if mode <= 4 else 0x3F)
                    g = cb + code * 8 + 2
                    if g < 0xC000:
                        out.append((g, ram[g] ^ 0x3C))
    return out


if __name__ == "__main__":
    sys.exit(main())
