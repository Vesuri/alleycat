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
  on, less those a player or missile covers at present-title (tests/present_diff.py's mask):
  the title cycles colours and walks a cat, and its pace on the A500 differs (O6), and so does
  what it draws (the guest clock's RANDOM): of each mode line's byte columns, only those whose
  screen byte and the glyph rows it shows are the same in the A500's guest memory, dumped as
  the frame is built (present-title-ram.bin), and the reference's at present-title. The
  display lists must be the same.

Each must compare at least 90% of the frame, with no difference, and the copper's DLI requests
must be on the reference's DLI lines (none on the loading screen; the title's: [75, 91, 119,
209], from irq.log). --sabotage applies one deliberate error to the A500's frame, which must fail.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "tests"))
import copper_decode  # noqa: E402
import present_diff  # noqa: E402

W, H = copper_decode.W, copper_decode.H
RECORD = re.compile(r"^ALLEYCAT_PRESENT (\S+) copper=(\d+) planes=(\d+) frames=(\d+) "
                    r"converted=(\d+) requests=(\d+) dlis=(\d+) vblanks=(\d+)$")
SABOTAGES = ("shift", "colour", "dli")
TITLE_FRAMES = range(1313, 1361)


def decode(amigadir, name, rec):
    cop = open(os.path.join(amigadir, f"present-{name}-copper.bin"), "rb").read()
    planes = open(os.path.join(amigadir, f"present-{name}-planes.bin"), "rb").read()
    cc, pc = rec["copper"], rec["planes"]

    def read(a, n):
        if pc <= a and a + n <= pc + len(planes):
            return planes[a - pc:a - pc + n]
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


def input_mask(ram_a, ram_r, regs_lines):
    """The pixels whose screen bytes and glyph rows are the same in both guest memories."""
    mask = [[True] * W for _ in range(H)]
    top = regs_lines[0]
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
        for j in range(h):
            y = s + j - 8
            if not 0 <= y < H:
                continue
            cb = (regs_lines[y][0x49] & (0xFC if mode <= 4 else 0xFE)) << 8
            for k in range(nbytes):
                a = (ms & 0xF000) | ((ms + k) & 0x0FFF)
                same = ram_a[a] == ram_r[a]
                if same and mode != 8:
                    code = ram_r[a] & (0x7F if mode <= 4 else 0x3F)
                    g = cb + code * 8 + (j // 2 if mode == 7 else j)
                    same = ram_a[g] == ram_r[g]
                if not same:
                    for x in range(PF_X + k * w, PF_X + (k + 1) * w):
                        mask[y][x] = False
        ms = (ms & 0xF000) | ((ms + nbytes) & 0x0FFF)
        s += h
    return mask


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
                ("copper", "planes", "frames", "converted", "requests", "dlis", "vblanks"))}
    if set(recs) != {"loading", "title"}:
        print(f"amiga_present_check: FAIL the probe recorded {sorted(recs)}, not loading and title")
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
    regs_lines = present_diff.regs_by_line(top, dlis, lines)
    pm = present_diff.pm_mask(ram_r, regs_lines)
    try:
        same = input_mask(ram_a, ram_r, regs_lines)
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
            rgb, _, coper = decode(amigadir, name, recs[name])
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
                if not mask[y][x]:
                    continue
                n += 1
                if rgb[y][x] != pal[ref[y * W + x]]:
                    bad += 1
                    rows.add(y)
        got_dli = [c + 8 for c in coper]
        r = recs[name]
        print(f"{name}: {n} pixels compared ({100 * n / (W * H):.1f}%), {bad} differ; the copper's "
              f"DLI requests at {got_dli}, the reference's at {want_dli}; {r['frames']} frames "
              f"built, {r['dlis']} DLIs delivered, at {r['vblanks']} vertical blanks")
        if bad:
            print(f"amiga_present_check: FAIL {name}: {bad} pixels differ, on rows {sorted(rows)[:16]}")
            fails += 1
        if n < 0.9 * W * H:
            print(f"amiga_present_check: FAIL {name}: only {n} pixels compared")
            fails += 1
        if got_dli != want_dli:
            print(f"amiga_present_check: FAIL {name}: the DLI requests are not the reference's")
            fails += 1
        if name == "title" and r["dlis"] == 0:
            print("amiga_present_check: FAIL title: no DLI was delivered")
            fails += 1
    if fails:
        return 1
    print("amiga_present_check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
