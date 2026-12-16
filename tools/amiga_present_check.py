#!/usr/bin/env python3
"""The presenter on the A500 against atari800's frames (make test-amiga, docs/runtime.md
"The presenter").

Usage: tools/amiga_present_check.py REFDIR AMIGADIR GDBLOG [--sabotage NAME]

amiga/boot.gdb dumps the copper list the A500 shows and the bitplanes, with their chip addresses
(ALLEYCAT_PRESENT), at two points: the first return from the game's frame wait after game-entry
(the loading screen), and a VBI of the title whose presenter converted nothing, so that every
slot on show comes from the guest memory it dumps at that VBI (present-title-ram.bin). tools/copper_decode.py decodes each into the 384 x 240 frame, as the copper and the
bitplane DMA show it, in 12-bit colours, and each is compared with atari800's colour bytes
through kAtariPalette (src/runtime/palette.h):

- loading: with the reference's frame at game-entry (frame.bin), which must equal its frame 120
  (present-loading): the loading screen is still;
- title: with the reference's frames 1313-1360 (refrun --frames) on the pixels they all agree
  on, less those a player or missile covers at present-title (its pm.bin):
  the title cycles colours and walks a cat, and its pace on the A500 differs (O6), and so does
  what it draws (the guest clock's RANDOM): of each mode line's byte columns, only those whose
  screen byte and the glyph rows it shows are the same in the A500's guest memory, dumped as
  the frame is built (present-title-ram.bin), and the reference's at present-title. The
  display lists must be the same.

Each must compare at least 90% of the frame, with no difference, and the frame's DLIs must be on
the reference's DLI lines (none on the loading screen; the title's: [75, 91, 119, 209], from
irq.log): the copper's requests, or where it requests none (handlers evaluated as band
generators, docs/translator-design.md T17) the list's DLI scanlines (present-<name>-dlilines.bin);
a copper that requests any must request them all. The title's playfield comparison leaves out the A500's own players and
missiles (the cat walks at the A500's pace); the decoded frame, sprites included, must equal the
A500's real video instead. At the next vertical sync the probe dumps the list and sprite blocks
the hardware has latched for that field (present-title-video-*). FS-UAE takes the screenshot
of that field with a one-field `monitor profile` (present-title-field.bin, read with AmigaXDev's
amigaxdev.barto). Each low-resolution pixel is 2 x 2 in
it; the offset is the one that matches best, and then every pixel must match, at least 90% of
the frame's, with sprite pixels among them. --sabotage applies one deliberate error to the
A500's frame, which must fail.
"""
import io
import struct
import zlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "tests"))
import copper_decode  # noqa: E402
import present_diff  # noqa: E402

W, H = copper_decode.W, copper_decode.H
RECORD = re.compile(r"^ALLEYCAT_PRESENT (\S+) copper=(\d+) planes=(\d+) own=(\d+) sprites=(\d+) frames=(\d+) "
                    r"converted=(\d+) requests=(\d+) dlis=(\d+) vblanks=(\d+)$")
SABOTAGES = ("shift", "colour", "dli", "sprite")
PYLIB = os.environ.get("AMIGA_PYLIB", os.path.expanduser("~/.local/share/amiga/pylib"))
TITLE_FRAMES = range(1313, 1361)


def decode(amigadir, name, rec):
    cop = open(os.path.join(amigadir, f"present-{name}-copper.bin"), "rb").read()
    planes = open(os.path.join(amigadir, f"present-{name}-planes.bin"), "rb").read()
    own = open(os.path.join(amigadir, f"present-{name}-own.bin"), "rb").read()
    sprites = open(os.path.join(amigadir, f"present-{name}-sprites.bin"), "rb").read()
    cc, pc, oc, sc = rec["copper"], rec["planes"], rec["own"], rec["sprites"]

    def read(a, n):
        if pc <= a and a + n <= pc + len(planes):
            return planes[a - pc:a - pc + n]
        if oc <= a and a + n <= oc + len(own):
            return own[a - oc:a - oc + n]
        if sc <= a and a + n <= sc + len(sprites):
            return sprites[a - sc:a - sc + n]
        if cc <= a and a + n <= cc + len(cop):
            return cop[a - cc:a - cc + n]
        raise copper_decode.DecodeError(f"a read of ${a:06X} outside the dumps")
    return copper_decode.frame(read, cc)


PF_X = 2 * (48 - 32)          # the normal playfield's first pixel: colour clock 48
MODE = {2: (8, 40, 8), 4: (8, 40, 8), 6: (8, 20, 16), 7: (16, 20, 16), 8: (8, 10, 32)}  # lines, bytes, pixels


def dl_next(a, n=1):
    return (a & 0xFC00) | ((a + n) & 0x3FF)


def walk(ram, dl):
    """The display list's mode lines: (instruction, screen address), to JVB."""
    out = []
    for _ in range(240):
        ins = ram[dl]
        dl = dl_next(dl)
        mode = ins & 15
        if mode == 1:
            if ins & 0x40:
                out.append((ins, None))
                return out
            dl = ram[dl] | ram[dl_next(dl)] << 8
            out.append((ins, None))
            continue
        ms = None
        if mode and ins & 0x40:
            ms = ram[dl] | ram[dl_next(dl)] << 8
            dl = dl_next(dl, 2)
        out.append((ins, ms))
    return out


IO_W = re.compile(r"^w instructions=\d+ frame=(\d+) line=(\d+) cycle=(\d+) pc=\$\w+ "
                  r"addr=\$D409 value=\$(\w+)")


def chbase_by_line(refdir, frame, top):
    """CHBASE on each frame line (scanline 8 + y) as atari800 drew it: the top's, then each DLI's
    write from its scanline if its 4-cycle store started before cycle 28, else from the next."""
    nmis = [(int(f["line"]), int(f["cycle"])) for f in
            (dict(kv.split("=") for kv in ln.split()[1:])
             for ln in open(os.path.join(refdir, "irq.log")) if ln.startswith("nmi "))
            if int(f["frame"]) == frame and int(f["nmist"][1:], 16) & 0x80]
    first = min(nmis) if nmis else (999, 0)
    at = []
    for ln in open(os.path.join(refdir, "io.log")):
        m = IO_W.match(ln)
        if m and int(m.group(1)) == frame:
            line, cyc = int(m.group(2)), int(m.group(3))
            if (line, cyc) > first and line < 248:
                at.append((line + (cyc - 4 >= 28), int(m.group(4), 16)))
    out, v, k = [], top[0x49], 0
    at.sort(key=lambda w: w[0])
    for y in range(H):
        while k < len(at) and at[k][0] <= y + 8:
            v = at[k][1]
            k += 1
        out.append(v)
    return out


def pm_cover(refdir, state):
    """The pixels a player or missile covers in atari800's frame (pm.bin)."""
    recs = present_diff.pm_records(refdir, state)
    return [[recs[y][present_diff.PM_REGS + x // 2] != 0 for x in range(W)] for y in range(H)]


def input_mask(ram_a, ram_r, top, chbase):
    """The pixels whose screen bytes and glyph rows are the same in both guest memories."""
    mask = [[True] * W for _ in range(H)]
    dl = top[0x42] | top[0x43] << 8
    lines = walk(ram_r, dl)
    if walk(ram_a, dl) != lines:
        raise ValueError(f"the display lists at ${dl:04X} differ")
    s, ms = 8, 0
    for ins, lms in lines:
        mode = ins & 15
        if mode == 1:
            if ins & 0x40:
                break
            s += 1
            continue
        if mode == 0:
            s += ((ins >> 4) & 7) + 1
            continue
        if mode not in MODE:
            raise ValueError(f"mode {mode} in the display list")
        if lms is not None:
            ms = lms
        h, nbytes, w = MODE[mode]
        # HSCROL (modes 2 and 4, present.cpp): ANTIC fetches 48 bytes, and the plane's byte p (from
        # x 24, a character before the playfield's PF_X) shows fetched byte p + 3 - HSCROL / 4,
        # 2 x (HSCROL % 4) pixels later: fetched byte k at character k - 4 + HSCROL / 4. HSCROL is
        # the DLIs' (any value), so a byte leaves out each column it can reach: characters k - 4
        # ... k - 1, their pixels and the next 6
        hs = bool(ins & 0x10)
        if hs and mode not in (2, 4):
            raise ValueError(f"HSCROL on mode {mode}")
        fetch = 48 if hs else nbytes
        for j in range(h):
            y = s + j - 8
            if not 0 <= y < H:
                continue
            cb = (chbase[y] & (0xFC if mode <= 4 else 0xFE)) << 8
            for k in range(fetch):
                a = (ms & 0xF000) | ((ms + k) & 0x0FFF)
                same = ram_a[a] == ram_r[a]
                if same and mode != 8:
                    code = ram_r[a] & (0x7F if mode <= 4 else 0x3F)
                    g = cb + code * 8 + (j // 2 if mode == 7 else j)
                    same = ram_a[g] == ram_r[g]
                if not same:
                    cols = range(k - 4, k) if hs else (k,)
                    for c in cols:
                        for x in range(PF_X + c * w, PF_X + (c + 1) * w + (6 if hs else 0)):
                            if 0 <= x < W:
                                mask[y][x] = False
        ms = (ms & 0xF000) | ((ms + fetch) & 0x0FFF)
        s += h
    return mask


def png_rgb(data):
    """An 8-bit RGB PNG's pixels: (width, height, rows of (r, g, b))."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("the screenshot is no PNG")
    pos, idat, hdr = 8, b"", None
    while pos + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            hdr = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
        pos += 12 + n
    if hdr is None:
        raise ValueError("the screenshot PNG has no header")
    w, h, depth, ctype, _, _, interlace = hdr
    if depth != 8 or ctype not in (2, 6) or interlace:
        raise ValueError(f"a PNG of depth {depth}, colour type {ctype}, interlace {interlace}")
    bpp = 3 if ctype == 2 else 4
    raw, stride, prev, rows, o = zlib.decompress(idat), w * bpp, bytearray(w * bpp), [], 0
    for _ in range(h):
        f, line = raw[o], bytearray(raw[o + 1:o + 1 + stride])
        o += 1 + stride
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b, c = prev[i], prev[i - bpp] if i >= bpp else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append([(line[x * bpp] >> 4) << 8 | (line[x * bpp + 1] >> 4) << 4 | line[x * bpp + 2] >> 4
                     for x in range(w)])
        prev = line
    return w, h, rows


def video(path, rgb, cover, xs=(0, W)):
    """The decoded frame against the screenshot, over frame columns xs: (pixels compared,
    differing, sprite pixels, offset)."""
    sys.path.insert(0, PYLIB)
    from amigaxdev import barto
    fields = barto.load(path).fields
    if not fields or not fields[-1].shot:
        raise ValueError("the profile holds no screenshot")
    w, h, shot = png_rgb(fields[-1].shot)
    best = None
    for oy in range(-40, 60):
        for ox in range(-80, 60):
            n = bad = 0
            for y in range(40, 200, 7):
                for x in range(max(40, xs[0]), min(340, xs[1]), 11):
                    sx, sy = 2 * x + ox, 2 * y + oy
                    if 0 <= sx < w and 0 <= sy < h:
                        n += 1
                        bad += shot[sy][sx] != rgb[y][x]
            if n > 500 and (best is None or bad < best[0]):
                best = (bad, ox, oy)
    _, ox, oy = best
    n = bad = spr = 0
    for y in range(H):
        for x in range(*xs):
            for d in range(4):
                sx, sy = 2 * x + ox + (d & 1), 2 * y + oy + (d >> 1)
                if 0 <= sx < w and 0 <= sy < h:
                    n += 1
                    bad += shot[sy][sx] != rgb[y][x]
                    spr += cover[y][x] != 0
    return n, bad, spr, (ox, oy)


def dli_lines(refdir, frame):
    return [a for _, kind, a, v in present_diff.frame_events(refdir, frame) if kind == 0 and v & 0x80]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sab = None
    if "--sabotage" in sys.argv:
        sab = sys.argv[sys.argv.index("--sabotage") + 1]
        args.remove(sab)
        if sab not in SABOTAGES:
            sys.exit(f"amiga_present_check: unknown sabotage {sab}")
    if len(args) != 3:
        sys.exit(__doc__.strip().splitlines()[2])
    refdir, amigadir, log = args
    recs = {}
    for ln in open(log, errors="replace"):
        m = RECORD.match(ln.strip())
        if m:
            recs[m.group(1)] = {k: int(m.group(i + 2)) for i, k in enumerate(
                ("copper", "planes", "own", "sprites", "frames", "converted", "requests", "dlis", "vblanks"))}
    if set(recs) != {"loading", "title", "title-video"}:
        print(f"amiga_present_check: FAIL the probe recorded {sorted(recs)}, expected loading, title and title-video")
        return 1
    pal = present_diff.palette()
    fails = 0

    # the reference: the loading screen, still; the title's pixels that do not change
    ge = open(os.path.join(refdir, "game-entry", "frame.bin"), "rb").read()
    pl = open(os.path.join(refdir, "present-loading", "frame.bin"), "rb").read()
    if ge != pl:
        print("amiga_present_check: FAIL the reference's loading screen is not still "
              "(game-entry and present-loading differ)")
        return 1
    frames = [open(os.path.join(refdir, "frames", f"{n:05d}.bin"), "rb").read() for n in TITLE_FRAMES]
    title_ref = frames[0]
    st = os.path.join(refdir, "present-title")
    frame, top, dlis, lines = present_diff.inputs(refdir, "present-title")
    ram_r = open(os.path.join(st, "ram.bin"), "rb").read()
    ram_a = open(os.path.join(amigadir, "present-title-ram.bin"), "rb").read()
    pm = pm_cover(refdir, "present-title")
    try:
        same = input_mask(ram_a, ram_r, top, chbase_by_line(refdir, frame, top))
    except ValueError as e:
        print(f"amiga_present_check: FAIL title: {e}")
        return 1
    title_mask = [[all(f[y * W + x] == title_ref[y * W + x] for f in frames) and not pm[y][x]
                   and same[y][x] for x in range(W)] for y in range(H)]
    print(f"title: {sum(not v for row in same for v in row)} pixels left out for the A500's "
          f"different screen memory")
    cases = (("loading", ge, [[True] * W for _ in range(H)], []),
             ("title", title_ref, title_mask, dli_lines(refdir, frame)))

    for name, ref, mask, want_dli in cases:
        try:
            rgb, _, coper, cover = decode(amigadir, name, recs[name])
        except copper_decode.DecodeError as e:
            print(f"amiga_present_check: FAIL {name}: the copper list does not decode: {e}")
            fails += 1
            continue
        if sab == "shift" and name == "title":
            rgb = [row[1:] + row[:1] for row in rgb]
        if sab == "colour" and name == "loading":
            rgb = [[v ^ 0x010 if v == rgb[100][100] else v for v in row] for row in rgb]
        if sab == "dli" and name == "title":
            coper = coper[1:]
        n = bad = 0
        rows = set()
        for y in range(H):
            for x in range(W):
                if not mask[y][x] or (name == "title" and cover[y][x]):
                    continue
                n += 1
                if rgb[y][x] != pal[ref[y * W + x]]:
                    bad += 1
                    rows.add(y)
        cop_dli = [c + 8 for c in coper]
        nl = open(os.path.join(amigadir, f"present-{name}-dlicount.bin"), "rb").read()[0]
        list_dli = list(open(os.path.join(amigadir, f"present-{name}-dlilines.bin"),
                             "rb").read()[:min(nl, 32)])
        if sab == "dli" and name == "title":
            list_dli = list_dli[1:]
        got_dli = cop_dli if cop_dli else list_dli
        r = recs[name]
        print(f"{name}: {n} pixels compared ({100 * n / (W * H):.1f}%), {bad} differ; the copper's "
              f"DLI requests at {cop_dli}, the list's DLIs at {list_dli}, the reference's at "
              f"{want_dli}; {r['frames']} frames "
              f"built, {r['dlis']} DLIs delivered, at {r['vblanks']} vertical blanks")
        if bad:
            print(f"amiga_present_check: FAIL {name}: {bad} pixels differ, on rows {sorted(rows)[:16]}")
            fails += 1
        if n < 0.9 * W * H:
            print(f"amiga_present_check: FAIL {name}: only {n} pixels compared")
            fails += 1
        if got_dli != want_dli or (cop_dli and cop_dli != list_dli):
            print(f"amiga_present_check: FAIL {name}: the DLIs are not the reference's")
            fails += 1
        if name == "title" and r["dlis"] == 0:
            print("amiga_present_check: FAIL title: no DLI was delivered")
            fails += 1
        if name == "title":
            try:
                rgb, _, _, cover = decode(amigadir, "title-video", recs["title-video"])
                if sab == "shift":
                    rgb = [row[1:] + row[:1] for row in rgb]
                if sab == "sprite":             # each sprite pixel one to the right
                    rgb = [[row[x - 1] if x and cover[y][x - 1] and not cover[y][x] else
                            row[x + 1] if x + 1 < W and cover[y][x] and not cover[y][x - 1] else row[x]
                            for x in range(W)] for y, row in enumerate(rgb)]
                vn, vbad, vspr, off = video(os.path.join(amigadir, "present-title-field.bin"), rgb, cover)
            except (OSError, ValueError, AssertionError, copper_decode.DecodeError) as e:
                print(f"amiga_present_check: FAIL title: the real video: {e}")
                fails += 1
                continue
            print(f"video: {vn} screenshot pixels compared at offset {off}, {vbad} differ, {vspr} of "
                  f"them sprite pixels ({sum(1 for row in cover for v in row if v)} in the frame)")
            if vbad or vn < 0.9 * 4 * W * H or not vspr:
                print("amiga_present_check: FAIL title: the decoded frame is not the A500's real video")
                fails += 1
    if fails:
        return 1
    print("amiga_present_check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
