#!/usr/bin/env python3
"""The presenter's host model against atari800's frames (make test-present, docs/runtime.md
"The presenter").

For each reference frame state (a `frame` state: its RAM and chip latch at the frame's line 0,
frame.bin, the colour bytes atari800 drew for that frame, and pm.bin, each scanline's players
and missiles as GTIA drew them, with the objects on each colour clock):

1. The presenter's input, as the A500's delivery gives it, rebuilt from the reference's traces of
   that frame (io.log, irq.log): the latch after the writes before the frame's first DLI, as the
   VBI leaves it, and the latch after the writes up to each next NMI, for each DLI; and the HPOS
   and SIZE writes, the VBI's into the top, a DLI handler's as that DLI's, main code's at their
   line and cycle (presentPmWrite), told apart by the interrupts' entries and RTIs. PM memory is
   given as ANTIC fetched it on each line (pm.bin's GRAFP0-3 and GRAFM): the game rewrites it
   while the frame is drawn, and the A500 reads it at the next VBI.
2. src/runtime/present.cpp, built for the host (tests/present_shim.cpp), presents it.
3. tools/copper_decode.py decodes the copper list, the planes and the sprites into the frame, as
   12-bit colours, colour indexes and the sprites on each pixel.
4. Compared with frame.bin, pixel by pixel:
   - the colour bytes: each pixel's index through the presenter's colour changes, against
     atari800's byte (GTIA ignores bit 0);
   - the 12-bit colours: the copper's, against kAtariPalette of atari800's byte;
   and the objects on each pixel of the display window (frame x 32-351), the sprites' as the
   presenter maps them, against pm.bin's: the sprite words and positions. A copper line may
   hold no more than MOVE_BUDGET MOVEs after its WAIT in the display.
5. The marks (T9): a second frame with no marks converts nothing and builds nothing; a marked
   screen byte or glyph converts again the slots that show it, and the frame equals one
   presented from scratch.
6. The colours alone: the frame again, unmarked, with every colour register of the top and of
   each DLI changed, builds the copper list alone (recoloured, nothing converted), and equals
   the frame presented from scratch with those colours.

--sprites STATE,...: frames whose playfield the presenter cannot show yet (the rooms' HSCROL):
the sprites alone (presentSpritesFor, with the reference's DLI lines), steps 1-4 on the pixels a
player or missile covers.

usage: present_diff.py LIB REFDIR [STATE...] [--sprites STATE,...] [--expect-fail]
Last line "present: ok (...)" or "present: FAIL ...".
"""
import ctypes
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import copper_decode  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H = copper_decode.W, copper_decode.H
PLANE = 240 * 40
COLOURS = 16                # the presenter's colour indexes (runtime.h, kPresentColours)
SPRITE_WORDS = 2 + 2 * 240 + 2
# The colour index of each sprite colour register (present.cpp's kColourReg)
REG_ENTRY = {17: 6, 18: 7, 21: 8, 22: 9, 25: 10, 26: 11, 27: 12, 29: 13, 30: 14, 31: 15}
# pm.bin: per scanline 8-247, 32 bytes of registers, then the objects on each colour clock from
# colour clock 32 (tools/atari800/refrun.c)
PM_REGS, PM_REC = 32, 32 + 192
X_WINDOW = (32, 352)        # the A500's display window, in frame x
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
    """The latch as the VBI leaves it, and after each DLI; the DLIs' scanlines."""
    d = os.path.join(refdir, state)
    info = dict(l.split(None, 1) for l in open(os.path.join(d, "info.txt")).read().splitlines())
    if info["reason"] != "frame":
        raise SystemExit(f"present: {state} is not a frame state")
    frame = int(info["frame"])
    latch = read_latch(os.path.join(d, "chips.txt"))
    top, dlis, lines = None, [], []
    for _, kind, a, v in frame_events(refdir, frame):
        if kind == 0:
            if v & 0x80:                        # NMIST: a DLI
                if top is None:
                    top = bytes(latch)
                else:
                    dlis.append(bytes(latch))
                lines.append(a)
            else:                               # the VBI: the frame's display is over
                break
            continue
        i = latch_index(a)
        if i is not None:
            latch[i] = v
    if top is None:
        top = bytes(latch)
    else:
        dlis.append(bytes(latch))
    return frame, top, dlis, lines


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


def pm_inputs(refdir, state, frame, ram):
    """The HPOS and SIZE registers the VBI leaves (latch index: value); the frame's writes outside
    the VBI as presentPmWrite takes them: (dli or 0xFF, WSYNCs or line, cycle, register, value);
    and the DLIs that write a colour register after a WSYNC, whose colours show a line later than
    the presenter's DLI model (item 20)."""
    top, writes, late = {}, [], set()
    stack, dlis = [], 0
    for _, _, kind, f in frame_trace(refdir, (frame - 1, frame)):
        fr = int(f["frame"])
        if kind == "nmi":
            nmist = int(f["nmist"][1:], 16)
            if fr == frame and nmist & 0x40:       # the frame's VBI: its display is over
                break
            if nmist & 0x80:
                stack.append(["dli", dlis if fr == frame else None, 0])
                if fr == frame:
                    dlis += 1
            else:
                stack.append(["vbi", None, 0])
        elif kind in ("irq", "brk"):
            stack.append([kind, None, 0])
        elif kind == "rti":
            if stack:
                stack.pop()
        elif kind == "w" and fr == frame:
            a = int(f["addr"][1:], 16)
            ctx, k, wsyncs = stack[-1] if stack else ("main", None, 0)
            if a == 0xD40A and ctx == "dli":
                stack[-1][2] += 1
                continue
            if a & 0xFF00 == 0xD000 and 0x12 <= (a & 0x1F) <= 0x1B and ctx == "dli" and wsyncs:
                late.add(k)
            if a & 0xFF00 != 0xD000 or (a & 0x1F) > 0x0C:
                continue
            reg, v = a & 0x1F, int(f["value"][1:], 16)
            if ctx == "vbi":
                top[reg] = v
            elif ctx == "dli":
                writes.append((k, wsyncs, 0, reg, v))
            elif ctx == "main":
                pc = int(f["pc"][1:], 16)
                if ram[pc] not in STORE_CYCLES:
                    raise SystemExit(f"present: {state}: an HPOS or SIZE write by opcode "
                                     f"${ram[pc]:02X} at ${pc:04X}")
                start = int(f["cycle"]) - STORE_CYCLES[ram[pc]]
                writes.append((0xFF, int(f["line"]), start, reg, v))
            else:
                raise SystemExit(f"present: {state}: an HPOS or SIZE write in an {ctx} handler")
    return top, writes, late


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


def pm_compare(cover, recs):
    """Pixels of the display window whose objects differ from pm.bin's, the pixels with an
    object there, and the object pixels outside the window (the A500 does not show them)."""
    bad, n, outside, rows = 0, 0, 0, set()
    for y in range(H):
        cov = recs[y][PM_REGS:]
        for x in range(W):
            want = cov[x // 2]
            if not X_WINDOW[0] <= x < X_WINDOW[1]:
                outside += want != 0
                continue
            got = objects(cover[y][x])
            n += want != 0 or got != 0
            if got != want:
                bad += 1
                rows.add(y)
    return bad, n, outside, rows


class Lib:
    def __init__(self, path):
        L = ctypes.CDLL(path)
        L.present_init()
        L.present_frame.restype = ctypes.c_char_p
        L.present_planes.restype = ctypes.POINTER(ctypes.c_uint8)
        L.present_copper.restype = ctypes.POINTER(ctypes.c_uint16)
        L.present_marked.restype = ctypes.c_uint8
        self.L = L
        L.present_sprites.restype = ctypes.POINTER(ctypes.c_uint16)
        L.present_sprites_for.restype = ctypes.c_char_p
        self.L = L
        self.planes_chip = ctypes.c_uint32.in_dll(L, "present_planes_chip").value
        self.copper_chip = list((ctypes.c_uint32 * 3).in_dll(L, "present_copper_chip"))
        self.sprites_chip = list((ctypes.c_uint32 * 3).in_dll(L, "present_sprites_chip"))

    def present(self, ram, top, dlis, mark_all, list_=0, pm=()):
        buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(ram)
        self.L.present_memory(buf, 1 if mark_all else 0)
        return self.run(top, dlis, list_, pm)

    def collect(self, top, dlis, pm):
        self.L.present_top((ctypes.c_uint8 * 0x50).from_buffer_copy(top))
        for s in dlis:
            self.L.present_dli((ctypes.c_uint8 * 0x50).from_buffer_copy(s))
        for w in pm:
            self.L.present_pm_write(*w)

    def run(self, top, dlis, list_=0, pm=()):
        self.collect(top, dlis, pm)
        why = self.L.present_frame(list_)
        return why.decode() if why else None

    def sprites_for(self, ram, top, dlis, pm, lines, list_=0):
        buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(ram)
        self.L.present_memory(buf, 1)
        self.collect(top, dlis, pm)
        ls = (ctypes.c_uint8 * max(1, len(lines)))(*lines)
        why = self.L.present_sprites_for(list_, ls, len(lines))
        return why.decode() if why else None

    def stats(self):
        out = (ctypes.c_uint32 * 11)()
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
        planes = bytes(self.L.present_planes()[0:3 * PLANE])
        cop = words_bytes(self.L.present_copper(list_), 4096)
        spr = words_bytes(self.L.present_sprites(list_), 8 * SPRITE_WORDS)
        pc, cc, sc = self.planes_chip, self.copper_chip[list_], self.sprites_chip[list_]

        def read(a, n):
            for base, mem in ((pc, planes), (cc, cop), (sc, spr)):
                if base <= a and a + n <= base + len(mem):
                    return mem[a - base:a - base + n]
            raise copper_decode.DecodeError(f"a read of ${a:06X} outside the presenter's memory")
        return read, cc

    def decode(self, list_=0):
        read, start = self.reader(list_)
        return copper_decode.frame(read, start)


def words_bytes(words, n):
    out = bytearray()
    for i in range(n):
        w = words[i]
        out += bytes((w >> 8, w & 0xFF))
    return bytes(out)


def regs_by_line(top, dlis, lines):
    """The latch in effect on each Atari scanline: the top's, then each DLI's from the line after."""
    out = []
    cur, k = top, 0
    for s in range(8, 248):
        while k < len(dlis) and k < len(lines) and lines[k] + 1 <= s:
            cur = dlis[k]
            k += 1
        out.append(cur)
    return out


def pm_mask(ram, regs_lines):
    """The frame pixels a player or missile covers (single-line resolution, by DMA)."""
    mask = [[False] * W for _ in range(H)]
    for y in range(H):
        s = y + 8
        r = regs_lines[y]
        dmactl, gractl, pmbase = r[0x40], r[0x1D], r[0x47]
        single = dmactl & 0x10
        if single:
            base = (pmbase & 0xF8) << 8
            mis, pl = base + 0x300 + s, [base + 0x400 + n * 0x100 + s for n in range(4)]
        else:
            base = (pmbase & 0xFC) << 8
            mis, pl = base + 0x180 + s // 2, [base + 0x200 + n * 0x80 + s // 2 for n in range(4)]
        objs = []
        if (dmactl & 0x08) and (gractl & 0x02):
            for n in range(4):
                w = (1, 2, 1, 4)[r[0x08 + n] & 3]
                objs.append((r[0x00 + n], ram[pl[n]], 8, w))
        if (dmactl & 0x04) and (gractl & 0x01):
            m = ram[mis]
            for n in range(4):
                w = (1, 2, 1, 4)[(r[0x0C] >> (2 * n)) & 3]
                objs.append((r[0x04 + n], (m >> (2 * n)) & 3, 2, w))
        for hpos, data, bits, w in objs:
            for k in range(bits):
                if data & (1 << (bits - 1 - k)):
                    for c in range(hpos + k * w, hpos + (k + 1) * w):
                        for x in (2 * (c - 32), 2 * (c - 32) + 1):
                            if 0 <= x < W:
                                mask[y][x] = True
    return mask


def compare(lib, ref_frame, mask, pal, what, only=None):
    """Mismatches of the presented frame against the reference: (bytes, rgb, compared, rows).
    mask: pixels left out; only: the pixels compared, when given."""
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
        for x in range(W):
            if mask and mask[y][x] or only and not only[y][x]:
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


def state_inputs(refdir, state):
    """A state's presenter input: the frame, the top (its HPOS and SIZE as the VBI leaves them),
    the DLIs' latches and lines, the HPOS and SIZE writes, the guest memory with PM memory as
    fetched, pm.bin's records, frame.bin, and the scanlines whose colours a DLI writes after a
    WSYNC (item 20: left out of the colour comparison)."""
    frame, top, dlis, lines = inputs(refdir, state)
    d = os.path.join(refdir, state)
    latch = read_latch(os.path.join(d, "chips.txt"))
    ram = open(os.path.join(d, "ram.bin"), "rb").read()
    vbi, pm, late = pm_inputs(refdir, state, frame, ram)
    top = bytearray(top)
    for r in range(0x0D):
        top[r] = vbi.get(r, latch[r])
    recs = pm_records(refdir, state)
    ram = pm_memory(ram, recs)
    ref = open(os.path.join(d, "frame.bin"), "rb").read()
    late_lines = sorted(lines[k] + 1 for k in late if k < len(lines))
    return frame, bytes(top), dlis, lines, pm, ram, recs, ref, late_lines


def check_sprites(lib, state, frame, pm, recs, failures):
    """The objects on each pixel against pm.bin's, and the copper lines' MOVEs; a summary."""
    st = lib.stats()
    cover = lib.decode()[3]
    bad, n, outside, rows = pm_compare(cover, recs)
    if bad:
        rs = sorted(rows)
        failures.append(f"{state}: {bad} pixels' players and missiles differ from atari800's, on "
                        f"{len(rs)} rows {rs[:12]}")
    if st[10] > MOVE_BUDGET:
        failures.append(f"{state}: a copper line holds {st[10]} MOVEs after its WAIT, more than "
                        f"{MOVE_BUDGET}")
    mains = sum(1 for w in pm if w[0] == 0xFF)
    return (f"{n} pixels with players or missiles in the window, {outside} outside it; "
            f"{st[8]} sprite lines, {st[9]} sprite moves, {len(pm)} HPOS and SIZE writes "
            f"({mains} in main code), at most {st[10]} MOVEs a line")


def main():
    argv = sys.argv[1:]
    sprite_states = []
    if "--sprites" in argv:
        i = argv.index("--sprites")
        sprite_states = [x for x in argv[i + 1].split(",") if x]
        del argv[i:i + 2]
    expect_fail = "--expect-fail" in argv
    args = [a for a in argv if not a.startswith("--")]
    if len(args) < 2:
        sys.exit(__doc__.strip().splitlines()[-2])
    lib = Lib(args[0])
    refdir = args[1]
    pal = palette()
    failures = []
    total = 0
    for state in args[2:]:
        frame, top, dlis, lines, pm, ram, recs, ref, late = state_inputs(refdir, state)
        if late:
            failures.append(f"{state}: a DLI writes a colour after a WSYNC (lines {late}), which "
                            f"the full comparison does not leave out")
        why = lib.present(ram, top, dlis, True, pm=pm)
        if why:
            failures.append(f"{state}: the presenter stopped: {why}")
            continue
        st = lib.stats()
        _, _, coper, _ = lib.decode()
        bad_b, bad_c, n, rows = compare(lib, ref, None, pal, state)
        total += n
        print(f"present: {state} (frame {frame}): {n} pixels compared; {len(dlis)} DLIs at lines "
              f"{lines}, the copper's at {[c + 8 for c in coper]}; {st[1]} slots converted, "
              f"{st[2]} colour changes, {st[4]} copper words")
        print(f"present: {state}: {check_sprites(lib, state, frame, pm, recs, failures)}")
        if bad_b or bad_c:
            rs = sorted(rows)
            failures.append(f"{state}: {bad_b} colour bytes and {bad_c} 12-bit colours differ, "
                            f"on {len(rs)} rows {rs[:12]}")
        if [c + 8 for c in coper] != lines[:len(coper)] or len(coper) != len(lines):
            failures.append(f"{state}: the copper's DLI lines {[c + 8 for c in coper]} are not "
                            f"the reference's {lines}")

        # the marks: nothing marked converts nothing, and the frame is unchanged
        before = lib.decode()[0]
        conv0 = lib.stats()[1]
        same0 = lib.stats()[7]
        why = lib.run(top, dlis, pm=pm)
        conv1 = lib.stats()[1]
        if why or conv1 != conv0 or lib.decode()[0] != before or lib.stats()[7] != same0 + 1:
            failures.append(f"{state}: a frame without marks converted {conv1 - conv0} slots "
                            f"or built a list")
        # the colours alone: COLBK and COLPF0-3 changed in the top and in every DLI
        def recolour(latch):
            b = bytearray(latch)
            for i in (0x16, 0x17, 0x18, 0x19, 0x1A):
                b[i] ^= 0x24
            return bytes(b)
        rtop, rdlis = recolour(top), [recolour(d) for d in dlis]
        st0 = lib.stats()
        why = lib.run(rtop, rdlis, pm=pm)
        st1 = lib.stats()
        got = lib.decode()
        why2 = lib.present(ram, rtop, rdlis, True, pm=pm)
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
        lib.present(ram, top, dlis, True, pm=pm)
        # a marked byte of each mode line's screen memory, then its first glyph, changed
        mram = bytearray(ram)
        for probe, (a, v) in enumerate(mark_targets(ram, top)):
            mram[a] = v
            buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(bytes(mram))
            lib.L.present_memory(buf, 0)
            lib.L.present_mark(a)
            c0 = lib.stats()[1]
            why = lib.run(top, dlis, pm=pm)
            inc = lib.decode()[0]
            c1 = lib.stats()[1]
            if why:
                failures.append(f"{state}: mark ${a:04X}: {why}")
                break
            if lib.L.present_marked(a):
                failures.append(f"{state}: mark ${a:04X} not cleared")
            why = lib.present(bytes(mram), top, dlis, True, pm=pm)
            fresh = lib.decode()[0]
            if inc != fresh:
                failures.append(f"{state}: mark ${a:04X}: the frame differs from one presented "
                                f"from scratch ({c1 - c0} slots converted)")
            if c1 - c0 == 0:
                failures.append(f"{state}: mark ${a:04X} converted nothing")
            # back to the frame's own memory
            lib.present(bytes(mram), top, dlis, True, pm=pm)

    for state in sprite_states:
        frame, top, dlis, lines, pm, ram, recs, ref, late = state_inputs(refdir, state)
        why = lib.sprites_for(ram, top, dlis, pm, lines)
        if why:
            failures.append(f"{state}: the presenter stopped: {why}")
            continue
        summary = check_sprites(lib, state, frame, pm, recs, failures)
        only = [[X_WINDOW[0] <= x < X_WINDOW[1] and recs[y][PM_REGS + x // 2] != 0
                 and y + 8 not in late for x in range(W)] for y in range(H)]
        left = sum(1 for y in range(H) if y + 8 in late
                   for x in range(*X_WINDOW) if recs[y][PM_REGS + x // 2])
        bad_b, bad_c, n, rows = compare(lib, ref, None, pal, state, only=only)
        total += n
        print(f"present: {state} (frame {frame}, sprites alone): {n} pixels compared, {left} on "
              f"lines {late} left out (a DLI's colours after its WSYNC: item 20); {summary}")
        if bad_b or bad_c:
            rs = sorted(rows)
            failures.append(f"{state}: {bad_b} colour bytes and {bad_c} 12-bit colours of players "
                            f"and missiles differ, on {len(rs)} rows {rs[:12]}")

    nstates = len(args) - 2 + len(sprite_states)
    print(f"present: {total} pixels compared over {nstates} frames")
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
                a = ms + 3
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
