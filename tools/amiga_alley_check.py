#!/usr/bin/env python3
"""The alley's bands on the a1200-030 against atari800's frames (make test-amiga,
tools/amiga_alley.sh, docs/runtime.md "The keeps").

Usage: tools/amiga_alley_check.py REFDIR AMIGADIR TAPE [--sabotage NAME]

The alley's 25 DLIs, one each 8 lines, colour its bands, and are evaluated as band generators
(docs/translator-design.md T17) with main code's stores into their read set kept (the keeps).
tools/a500_tape.py --present dumps, at an alley VBI whose presenter converted nothing, the copper
list on show, its planes, sprite blocks and DLI lines, the guest memory at that VBI
(present-alley-ram.bin) and one field's FS-UAE profile (its screenshot). Its record
(ALLEYCAT_PRESENT alley) is in TAPE. tools/amiga_present_check.py's method, as for the title:

- over frame x 24-359, atari800's visible columns (it holds 0 outside them) and the window the
  a1200-030's AGA shows (outside it the border is black, O15, where the decoded copper list
  shows COLBK as the A500's OCS does):
- the frame decoded from the copper list, the planes and the sprites against atari800's
  present-alley (frame 1560 of the joystick tape, after the stick), on the pixels its frames
  REF_FRAMES all agree on (the alley animates its windows and objects), less those a player or
  missile covers in atari800's frame or the Amiga's (the cat walks at the Amiga's pace), and of
  each mode line's byte columns only those whose screen byte and glyph rows are the same in
  the Amiga's guest memory and the reference's (the guest clock's RANDOM draws other objects);
  at least MIN_SHARE of the frame, no pixel different;
- main code's stores into the DLIs' read set kept in the frame shown (ALLEYCAT_KEEPS: at least
  one byte kept): the bands come from the keeps;
- the frame's DLIs on the reference's DLI lines (irq.log): the copper's requests, or where it
  requests none the list's DLI scanlines; at least one DLI delivered or evaluated;
- the list the profiled field shows (present-alley-video-*.bin: on show at the parked vertical
  sync the field starts from), decoded, sprites included, equal to the Amiga's real video (the
  screenshot), at least 90% of the window's pixels.

--sabotage NAME applies one deliberate error to the Amiga's frame, which must fail: shift (the
frame a pixel left), band (each band from its DLI line on a line late), dli (a DLI line
dropped), sprite (each sprite pixel one to the right).
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "tests"))
import amiga_present_check as A  # noqa: E402
import copper_decode  # noqa: E402
import present_diff  # noqa: E402

W, H = A.W, A.H
STATE = "present-alley"
REF_FRAMES = range(1550, 1581)
MIN_SHARE = 0.70
XS = present_diff.X_WINDOW         # frame x 24-359
SABOTAGES = ("shift", "band", "dli", "sprite")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sab = None
    if "--sabotage" in sys.argv:
        sab = sys.argv[sys.argv.index("--sabotage") + 1]
        args.remove(sab)
        if sab not in SABOTAGES:
            sys.exit(f"amiga_alley_check: unknown sabotage {sab}")
    if len(args) != 3:
        sys.exit(__doc__.strip().splitlines()[3])
    refdir, amigadir, tape = args
    recs = {}
    for ln in open(tape, errors="replace"):
        m = A.RECORD.match(ln.strip())
        if m:
            recs[m.group(1)] = {k: int(m.group(i + 2)) for i, k in enumerate(
                ("copper", "planes", "own", "sprites", "frames", "converted", "requests", "dlis", "vblanks"))}
    if set(recs) != {"alley", "alley-video"}:
        print(f"amiga_alley_check: FAIL the tape recorded {sorted(recs)}, not alley and alley-video")
        return 1
    rec = recs["alley"]
    keeps = None
    for ln in open(tape, errors="replace"):
        m = re.match(r"^ALLEYCAT_KEEPS alley kept=(\d+) back=(\d+)$", ln.strip())
        if m:
            keeps = (int(m.group(1)), int(m.group(2)))
    if keeps is None:
        print("amiga_alley_check: FAIL the tape recorded no keeps for the alley frame")
        return 1
    pal = present_diff.palette()
    frames = [open(os.path.join(refdir, "frames", f"{n:05d}.bin"), "rb").read() for n in REF_FRAMES]
    st = os.path.join(refdir, STATE)
    ref = open(os.path.join(st, "frame.bin"), "rb").read()
    frame, top, _, _ = present_diff.inputs(refdir, STATE)
    if frame not in REF_FRAMES:
        print(f"amiga_alley_check: FAIL {STATE} is frame {frame}, outside {REF_FRAMES}")
        return 1
    ram_r = open(os.path.join(st, "ram.bin"), "rb").read()
    ram_a = open(os.path.join(amigadir, "present-alley-ram.bin"), "rb").read()
    pm = A.pm_cover(refdir, STATE)
    try:
        same = A.input_mask(ram_a, ram_r, top, A.chbase_by_line(refdir, frame, top))
    except ValueError as e:
        print(f"amiga_alley_check: FAIL {e}")
        return 1
    stable = [[all(f[y * W + x] == ref[y * W + x] for f in frames) for x in range(W)] for y in range(H)]
    print(f"alley: {sum(not v for row in stable for v in row)} pixels left out as they change in "
          f"atari800's frames {REF_FRAMES.start}-{REF_FRAMES.stop - 1}, "
          f"{sum(not v for row in same for v in row)} for the Amiga's different screen memory")
    try:
        rgb, _, coper, cover = A.decode(amigadir, "alley", rec)
    except copper_decode.DecodeError as e:
        print(f"amiga_alley_check: FAIL the copper list does not decode: {e}")
        return 1
    want_dli = A.dli_lines(refdir, frame)
    nl = open(os.path.join(amigadir, "present-alley-dlicount.bin"), "rb").read()[0]
    list_dli = list(open(os.path.join(amigadir, "present-alley-dlilines.bin"), "rb").read()[:min(nl, 32)])
    if sab == "shift":
        rgb = [row[1:] + row[:1] for row in rgb]
    if sab == "band":
        for d in want_dli:
            y = d - 8
            if 0 < y < H:
                rgb[y] = list(rgb[y - 1])
    if sab == "dli":
        list_dli = list_dli[1:]
        coper = coper[1:]
    if sab == "sprite":
        rgb = [[row[x - 1] if x and cover[y][x - 1] and not cover[y][x] else
                row[x + 1] if x + 1 < W and cover[y][x] and not cover[y][x - 1] else row[x]
                for x in range(W)] for y, row in enumerate(rgb)]
    n = bad = 0
    rows = set()
    for y in range(H):
        for x in range(*XS):
            if not (stable[y][x] and same[y][x]) or pm[y][x] or cover[y][x]:
                continue
            n += 1
            if rgb[y][x] != pal[ref[y * W + x]]:
                bad += 1
                rows.add(y)
    cop_dli = [c + 8 for c in coper]
    got_dli = cop_dli if cop_dli else list_dli
    print(f"alley: {n} pixels compared ({100 * n / ((XS[1] - XS[0]) * H):.1f}% of the window), {bad} differ; the copper's DLI "
          f"requests at {cop_dli}, the list's DLIs at {list_dli}, the reference's at {want_dli}; "
          f"{rec['frames']} frames built, {rec['dlis']} DLIs delivered, at {rec['vblanks']} "
          f"vertical blanks")
    fails = 0
    if bad:
        print(f"amiga_alley_check: FAIL {bad} pixels differ, on rows {sorted(rows)[:16]}")
        fails += 1
    if n < MIN_SHARE * (XS[1] - XS[0]) * H:
        print(f"amiga_alley_check: FAIL only {n} pixels compared")
        fails += 1
    if got_dli != want_dli or (cop_dli and cop_dli != list_dli):
        print("amiga_alley_check: FAIL the DLIs are not the reference's")
        fails += 1
    print(f"keeps: main code's stores into the DLIs' read set in the frame shown: {keeps[0]} bytes "
          f"kept, {keeps[1]} put back for a DLI")
    if keeps[0] == 0:
        print("amiga_alley_check: FAIL main code stored nothing into the read set in the frame")
        fails += 1
    if rec["dlis"] == 0:
        print("amiga_alley_check: FAIL no DLI was delivered")
        fails += 1
    try:
        vrgb, _, _, vcover = A.decode(amigadir, "alley-video", recs["alley-video"])
        if sab == "sprite":
            vrgb = [[row[x - 1] if x and vcover[y][x - 1] and not vcover[y][x] else
                     row[x + 1] if x + 1 < W and vcover[y][x] and not vcover[y][x - 1] else row[x]
                     for x in range(W)] for y, row in enumerate(vrgb)]
        vn, vbad, vspr, off = A.video(os.path.join(amigadir, "present-alley-field.bin"), vrgb,
                                      vcover, XS)
    except copper_decode.DecodeError as e:
        print(f"amiga_alley_check: FAIL the video's copper list does not decode: {e}")
        return 1
    except (OSError, ValueError, AssertionError) as e:
        print(f"amiga_alley_check: FAIL the real video: {e}")
        return 1
    print(f"video: {vn} screenshot pixels compared at offset {off}, {vbad} differ, {vspr} of them "
          f"sprite pixels ({sum(1 for row in vcover for v in row if v)} in the frame)")
    if vbad or vn < 0.9 * 4 * (XS[1] - XS[0]) * H or not vspr:
        print("amiga_alley_check: FAIL the decoded frame is not the Amiga's real video")
        fails += 1
    if fails:
        return 1
    print("amiga_alley_check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
