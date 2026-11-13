#!/usr/bin/env python3
"""The presenter's host model against atari800's frames (make test-present, docs/runtime.md
"The presenter").

For each reference frame state (a `frame` state: its RAM and chip latch at the frame's line 0,
and frame.bin, the colour bytes atari800 drew for that frame):

1. The presenter's input, as the A500's delivery gives it, rebuilt from the reference's traces of
   that frame (io.log, irq.log): the latch after the writes before the frame's first DLI, as the
   VBI leaves it, and the latch after the writes up to each next NMI, for each DLI.
2. src/runtime/present.cpp, built for the host (tests/present_shim.cpp), presents it.
3. tools/copper_decode.py decodes the copper list and the planes into the frame, as 12-bit
   colours and colour indexes.
4. Compared with frame.bin, pixel by pixel, except where a player or missile covers the pixel
   (item 18), which the reference's PM memory and registers give:
   - the colour bytes: each pixel's index through the presenter's colour changes, against
     atari800's byte (GTIA ignores bit 0);
   - the 12-bit colours: the copper's, against kAtariPalette of atari800's byte.
5. The marks (T9): a second frame with no marks converts nothing and builds nothing; a marked
   screen byte or glyph converts again the slots that show it, and the frame equals one
   presented from scratch.
6. The colours alone: the frame again, unmarked, with every colour register of the top and of
   each DLI changed, builds the copper list alone (recoloured, nothing converted), and equals
   the frame presented from scratch with those colours.

usage: present_diff.py LIB REFDIR STATE... [--expect-fail]
Last line "present: ok (...)" or "present: FAIL ...".
"""
import ctypes
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import copper_decode  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H = copper_decode.W, copper_decode.H
PLANE = 240 * 40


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


class Lib:
    def __init__(self, path):
        L = ctypes.CDLL(path)
        L.present_init()
        L.present_frame.restype = ctypes.c_char_p
        L.present_planes.restype = ctypes.POINTER(ctypes.c_uint8)
        L.present_copper.restype = ctypes.POINTER(ctypes.c_uint16)
        L.present_marked.restype = ctypes.c_uint8
        self.L = L
        self.planes_chip = ctypes.c_uint32.in_dll(L, "present_planes_chip").value
        self.copper_chip = list((ctypes.c_uint32 * 3).in_dll(L, "present_copper_chip"))

    def present(self, ram, top, dlis, mark_all, list_=0):
        buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(ram)
        self.L.present_memory(buf, 1 if mark_all else 0)
        return self.run(top, dlis, list_)

    def run(self, top, dlis, list_=0):
        self.L.present_top((ctypes.c_uint8 * 0x50).from_buffer_copy(top))
        for s in dlis:
            self.L.present_dli((ctypes.c_uint8 * 0x50).from_buffer_copy(s))
        why = self.L.present_frame(list_)
        return why.decode() if why else None

    def stats(self):
        out = (ctypes.c_uint32 * 8)()
        self.L.present_stats(out)
        return list(out)

    def changes(self):
        n = min(self.stats()[2], 256)
        out = (ctypes.c_uint8 * 7)()
        res = []
        for i in range(n):
            self.L.present_change(i, out)
            res.append((out[0], list(out[1:7])))
        return res

    def reader(self, list_=0):
        planes = bytes(self.L.present_planes()[0:3 * PLANE])
        words = self.L.present_copper(list_)
        cop = bytearray()
        for i in range(4096):
            w = words[i]
            cop += bytes((w >> 8, w & 0xFF))
        cop = bytes(cop)
        pc, cc = self.planes_chip, self.copper_chip[list_]

        def read(a, n):
            if pc <= a and a + n <= pc + len(planes):
                return planes[a - pc:a - pc + n]
            if cc <= a and a + n <= cc + len(cop):
                return cop[a - cc:a - cc + n]
            raise copper_decode.DecodeError(f"a read of ${a:06X} outside the presenter's memory")
        return read, cc

    def decode(self, list_=0):
        read, start = self.reader(list_)
        return copper_decode.frame(read, start)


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


def compare(lib, ref_frame, mask, pal, what):
    """Mismatches of the presented frame against the reference: (bytes, rgb, compared, rows)."""
    rgb, index, _ = lib.decode()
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
            if mask[y][x]:
                continue
            n += 1
            want = ref_frame[y * W + x]
            i = index[y][x]
            got = cols[y][0 if i < 0 else i] if i < 6 else None
            if got is None or (got & 0xFE) != (want & 0xFE):
                bad_b += 1
                rows.setdefault(y, 0)
                rows[y] += 1
            if rgb[y][x] != pal[want]:
                bad_c += 1
    return bad_b, bad_c, n, rows


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    expect_fail = "--expect-fail" in sys.argv
    if len(args) < 3:
        sys.exit(__doc__.strip().splitlines()[-2])
    lib = Lib(args[0])
    refdir = args[1]
    pal = palette()
    failures = []
    total = 0
    for state in args[2:]:
        frame, top, dlis, lines = inputs(refdir, state)
        ram = open(os.path.join(refdir, state, "ram.bin"), "rb").read()
        ref = open(os.path.join(refdir, state, "frame.bin"), "rb").read()
        why = lib.present(ram, top, dlis, True)
        if why:
            failures.append(f"{state}: the presenter stopped: {why}")
            continue
        st = lib.stats()
        _, _, coper = lib.decode()
        mask = pm_mask(ram, regs_by_line(top, dlis, lines))
        masked = sum(sum(r) for r in mask)
        bad_b, bad_c, n, rows = compare(lib, ref, mask, pal, state)
        total += n
        print(f"present: {state} (frame {frame}): {n} pixels compared, {masked} under players "
              f"and missiles; {len(dlis)} DLIs at lines {lines}, the copper's at "
              f"{[c + 8 for c in coper]}; {st[1]} slots converted, {st[2]} colour changes, "
              f"{st[4]} copper words")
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
        why = lib.run(top, dlis)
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
        why = lib.run(rtop, rdlis)
        st1 = lib.stats()
        got = lib.decode()
        why2 = lib.present(ram, rtop, rdlis, True)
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
        lib.present(ram, top, dlis, True)
        # a marked byte of each mode line's screen memory, then its first glyph, changed
        mram = bytearray(ram)
        for probe, (a, v) in enumerate(mark_targets(ram, top)):
            mram[a] = v
            buf = (ctypes.c_uint8 * 0x10000).from_buffer_copy(bytes(mram))
            lib.L.present_memory(buf, 0)
            lib.L.present_mark(a)
            c0 = lib.stats()[1]
            why = lib.run(top, dlis)
            inc = lib.decode()[0]
            c1 = lib.stats()[1]
            if why:
                failures.append(f"{state}: mark ${a:04X}: {why}")
                break
            if lib.L.present_marked(a):
                failures.append(f"{state}: mark ${a:04X} not cleared")
            why = lib.present(bytes(mram), top, dlis, True)
            fresh = lib.decode()[0]
            if inc != fresh:
                failures.append(f"{state}: mark ${a:04X}: the frame differs from one presented "
                                f"from scratch ({c1 - c0} slots converted)")
            if c1 - c0 == 0:
                failures.append(f"{state}: mark ${a:04X} converted nothing")
            # back to the frame's own memory
            lib.present(bytes(mram), top, dlis, True)
        total += 0
    print(f"present: {total} pixels compared over {len(args) - 2} frames")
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
    print(f"present: ok ({total} pixels, {len(args) - 2} frames)")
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
