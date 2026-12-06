"""Decode an Amiga frame from its copper list, bitplanes and sprites (docs/runtime.md, "The
presenter").

The presenter's output, read back as the display hardware would show it: the copper list's
MOVEs and WAITs give each line's registers, and the bitplanes, fetched from the pointers and
modulos, each pixel's colour index. The sprites come from the blocks SPRxPT points at, as sprite
DMA fetches them (SPRxPOS and SPRxCTL, then a DATA and DATB word a line from VSTART to VSTOP, then
the next control words), with SPRxPOS moves in the display taking effect from their line; a pixel
of sprite n with colour v shows COLOR16 + 4 * (n / 2) + v, in front of the playfield (BPLCON2
$0024), sprite 0 in front of the others, and only inside the display window (OCS). HSTART is
$80 + x for the window's pixel x (AmigaXDev's hardware reference, MEASURED there). BPLCON1
delays the odd planes' data by its bits 0-3 and the even planes' by bits 4-7, from the line its
MOVE takes effect; the delayed pixels before a line's data are 0 (INFERRED: the shifter has
emptied since the last line's last word, which the presenter keeps 0).
The result is the 384 x 240 frame atari800 writes, as 12-bit OCS colours and as colour indexes:
Atari scanline s (8-247) is Amiga line top + s - 8 (top DIWSTRT's line: 44 on PAL, 22 on NTSC),
and the 336-pixel display window is frame x
24-359, 42 bytes a plane a line; outside it, the border shows COLOR00.

Used by tests/present_diff.py on the host model and by tools/amiga_present_check.py on the A500's
chip memory, through a `read(address, length)` of chip memory.
"""

W, H = 384, 240
# the Amiga line of frame row 0 by the display's standard (DIWSTRT's line, runtime.h's
# kPresentTopPal and kPresentTopNtsc), and the line by which sprite DMA has read the first control
# words there (the vertical blank's end)
TOPS = {44: 25, 22: 20}
X0 = 24                     # the frame x of the display window's first pixel
WIDTH = 336                 # the window's pixels
ROW = WIDTH // 8            # a plane's bytes a line

# the registers the presenter writes (custom chip offsets)
DIWSTRT, DIWSTOP, DDFSTRT, DDFSTOP = 0x08E, 0x090, 0x092, 0x094
BPLCON0, BPLCON1, BPLCON2, BPL1MOD, BPL2MOD = 0x100, 0x102, 0x104, 0x108, 0x10A
BPLCON3 = 0x106             # BRDRBLNK for ECS and AGA; the A500's OCS, decoded here, ignores it
BPLPT = 0x0E0
COLOR00 = 0x180
INTREQ = 0x09C
SPRPT, SPRPOS = 0x120, 0x140
KNOWN = {DIWSTRT, DIWSTOP, DDFSTRT, DDFSTOP, BPLCON0, BPLCON1, BPLCON2, BPLCON3, BPL1MOD, BPL2MOD,
         INTREQ}
KNOWN |= {BPLPT + i for i in range(24)} | {COLOR00 + 2 * i for i in range(32)}
KNOWN |= {SPRPT + 2 * i for i in range(16)} | {SPRPOS + 8 * n for n in range(8)}


class DecodeError(Exception):
    pass


def copper(read, start, limit=8192):
    """The list from `start`: [(line, reg, value)], the line the MOVE takes effect at (the last
    WAIT's, 0 before any), and the INTREQ requests' lines. Lines are Amiga lines."""
    moves, coper = [], []
    line, high = 0, 0
    a = start
    for _ in range(limit):
        w = read(a, 4)
        a += 4
        i1, i2 = w[0] << 8 | w[1], w[2] << 8 | w[3]
        if i1 & 1 == 0:                         # MOVE
            reg = i1 & 0x1FE
            if reg not in KNOWN:
                raise DecodeError(f"a MOVE to ${reg:03X}, which the presenter does not write")
            if reg == INTREQ:
                if i2 != 0x8010:
                    raise DecodeError(f"INTREQ ${i2:04X}")
                coper.append(line)
            else:
                moves.append((line, reg, i2))
            continue
        if i1 == 0xFFFF and i2 == 0xFFFE:       # the end
            return moves, coper
        if i2 & 1:
            raise DecodeError("a SKIP")
        if i2 != 0xFFFE:
            raise DecodeError(f"a WAIT with mask ${i2:04X}")
        v = i1 >> 8
        if i1 == 0xFFDF:                        # the end of line 255
            high = 256
            line = 255
            continue
        v += high
        if v < line:
            raise DecodeError(f"a WAIT for line {v} after line {line}")
        line = v
    raise DecodeError("no end of the copper list")


def sprite_lines(read, ptr, moves_pos, n, SPRITE_FETCH):
    """Sprite n's DMA from its pointer: {Amiga line: (HSTART, DATA, DATB)}, with the SPRxPOS
    moves (line, value) applied from their line."""
    out = {}
    a = ptr
    for _ in range(16):                     # control word pairs: a chain of blocks
        w = read(a, 4)
        a += 4
        pos, ctl = w[0] << 8 | w[1], w[2] << 8 | w[3]
        vstart = (pos >> 8) | ((ctl >> 2) & 1) << 8
        vstop = (ctl >> 8) | ((ctl >> 1) & 1) << 8
        hstart = (pos & 0xFF) << 1 | (ctl & 1)
        if ctl & 0x80:
            raise DecodeError(f"sprite {n}: attached")
        if vstop <= vstart:
            return out
        if vstart <= SPRITE_FETCH:
            raise DecodeError(f"sprite {n}: VSTART {vstart} before its control words are fetched")
        for line in range(vstart, vstop):
            for ml, v in moves_pos:
                if ml == line:
                    if v >> 8 != vstart & 0xFF:
                        raise DecodeError(f"sprite {n}: a SPRxPOS move changes VSTART at line {line}")
                    hstart = (v & 0xFF) << 1 | (hstart & 1)
            d = read(a, 4)
            a += 4
            out[line] = (hstart, d[0] << 8 | d[1], d[2] << 8 | d[3])
    raise DecodeError(f"sprite {n}: no end of its blocks")


def frame(read, start):
    """The frame: (rgb, index, coper, sprites) with rgb, index and sprites lists of H rows of W
    values: index -1 in the border, 17-31 where a sprite shows (its colour register); sprites the
    bits of the sprites with a pixel there (bit n sprite n, front or not, and bit 8 + n when
    that pixel is colour 3); the copper interrupt requests as frame rows. frame.playfield then
    holds the playfield's own colour index of each pixel, as index without the sprites."""
    moves, coper = copper(read, start)
    regs = {}
    by_line = {}
    for line, reg, v in moves:
        by_line.setdefault(line, []).append((reg, v))
    diw = [v for line, reg, v in moves if reg == DIWSTRT]
    TOP = diw[0] >> 8 if diw else None
    if TOP not in TOPS:
        raise DecodeError(f"DIWSTRT {diw[:1]}: the display's top is neither PAL's nor NTSC's")
    SPRITE_FETCH = TOPS[TOP]
    for line in sorted(k for k in by_line if k < TOP):
        for reg, v in by_line[line]:
            regs[reg] = v
    want = {DIWSTRT: (TOP << 8) | 0x81, DIWSTOP: ((TOP + H) & 0xFF) << 8 | 0xD1,
            DDFSTRT: 0x38, DDFSTOP: 0xD8, BPLCON1: 0, BPL1MOD: 0, BPL2MOD: 0}
    for reg, v in want.items():
        if regs.get(reg) != v:
            raise DecodeError(f"register ${reg:03X} is {regs.get(reg)}, the geometry needs ${v:04X}")
    ptr = [regs.get(BPLPT + 4 * p, 0) << 16 | regs.get(BPLPT + 4 * p + 2, 0) for p in range(6)]
    # the sprites: their pointers before the first control-word fetch, their moves in the display
    sprites = []
    for n in range(8):
        hi, lo = SPRPT + 4 * n, SPRPT + 4 * n + 2
        if any(reg in (hi, lo) and line >= SPRITE_FETCH for line, reg, v in moves):
            raise DecodeError(f"sprite {n}: SPRxPT moves after line {SPRITE_FETCH}")
        if any(reg == SPRPOS + 8 * n and line < TOP for line, reg, v in moves):
            raise DecodeError(f"sprite {n}: a SPRxPOS move before the display")
        if hi not in regs or lo not in regs:
            raise DecodeError(f"sprite {n}: no pointer")
        mp = [(line, v) for line, reg, v in moves if reg == SPRPOS + 8 * n]
        sprites.append(sprite_lines(read, regs[hi] << 16 | regs[lo], mp, n, SPRITE_FETCH))
    if regs.get(BPLCON2) != 0x0024:
        raise DecodeError(f"BPLCON2 {regs.get(BPLCON2)}: the sprites' priority is not $0024")
    rgb, index, cover, playfield = [], [], [], []
    for y in range(H):
        line = TOP + y
        for reg, v in by_line.get(line, []) if line >= TOP else []:
            regs[reg] = v
            if BPLPT <= reg < BPLPT + 24:
                p = (reg - BPLPT) // 4
                if (reg - BPLPT) % 4 == 0:
                    ptr[p] = (v << 16) | (ptr[p] & 0xFFFF)
                else:
                    ptr[p] = (ptr[p] & 0xFFFF0000) | v
            if reg in (DIWSTRT, DIWSTOP, DDFSTRT, DDFSTOP, BPL1MOD, BPL2MOD):
                raise DecodeError(f"register ${reg:03X} changes in the display, at line {line}")
        con0 = regs.get(BPLCON0, 0)
        if con0 & 0x8C00:
            raise DecodeError(f"BPLCON0 ${con0:04X}: not lowres single playfield")
        n = (con0 >> 12) & 7
        data = [read(ptr[p], ROW) for p in range(n)]
        for p in range(n):
            ptr[p] += ROW
        con1 = regs.get(BPLCON1, 0)
        delay = [(con1 >> (4 if p & 1 else 0)) & 15 for p in range(n)]
        colours = [regs.get(COLOR00 + 2 * i, 0) & 0xFFF for i in range(32)]
        rrow, irow, srow = [colours[0]] * W, [-1] * W, [0] * W
        for x in range(WIDTH):
            c = 0
            for p in range(n):
                d = x - delay[p]
                if d >= 0:
                    c |= ((data[p][d >> 3] >> (7 - (d & 7))) & 1) << p
            rrow[X0 + x] = colours[c]
            irow[X0 + x] = c
        prow = list(irow)
        for sn in range(7, -1, -1):         # sprite 0 last: in front
            got = sprites[sn].get(line)
            if not got:
                continue
            hstart, da, db = got
            for k in range(16):
                v = ((db >> (15 - k)) & 1) << 1 | ((da >> (15 - k)) & 1)
                if not v:
                    continue
                x = hstart + k - 0x80       # the window's pixel
                if not 0 <= x < WIDTH:
                    continue
                reg = 16 + 4 * (sn >> 1) + v
                rrow[X0 + x] = colours[reg]
                irow[X0 + x] = reg
                srow[X0 + x] |= 1 << sn | (v == 3) << (8 + sn)
        rgb.append(rrow)
        index.append(irow)
        cover.append(srow)
        playfield.append(prow)
    frame.playfield = playfield
    return rgb, index, [line - TOP for line in coper], cover
