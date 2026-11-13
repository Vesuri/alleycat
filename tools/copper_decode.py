"""Decode an Amiga frame from its copper list and bitplanes (docs/runtime.md, "The presenter").

The presenter's output, read back as the display hardware would show it: the copper list's
MOVEs and WAITs give each line's registers, and the bitplanes, fetched from the pointers and
modulos, each pixel's colour index. The result is the 384 x 240 frame atari800 writes, as
12-bit OCS colours and as colour indexes: Atari scanline s (8-247) is Amiga line 44 + s - 8,
and the 320-pixel display window is frame x 32-351; outside it, the border shows COLOR00.

Used by tests/present_diff.py on the host model and by tools/amiga_present_check.py on the A500's
chip memory, through a `read(address, length)` of chip memory.
"""

W, H = 384, 240
TOP = 44                    # the Amiga line of frame row 0
X0 = 32                     # the frame x of the display window's first pixel

# the registers the presenter writes (custom chip offsets)
DIWSTRT, DIWSTOP, DDFSTRT, DDFSTOP = 0x08E, 0x090, 0x092, 0x094
BPLCON0, BPLCON1, BPLCON2, BPL1MOD, BPL2MOD = 0x100, 0x102, 0x104, 0x108, 0x10A
BPLPT = 0x0E0
COLOR00 = 0x180
INTREQ = 0x09C
KNOWN = {DIWSTRT, DIWSTOP, DDFSTRT, DDFSTOP, BPLCON0, BPLCON1, BPLCON2, BPL1MOD, BPL2MOD, INTREQ}
KNOWN |= {BPLPT + i for i in range(24)} | {COLOR00 + 2 * i for i in range(32)}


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


def frame(read, start):
    """The frame: (rgb, index, coper) with rgb and index lists of H rows of W values (index -1 in
    the border), and the copper interrupt requests as frame rows."""
    moves, coper = copper(read, start)
    regs = {}
    by_line = {}
    for line, reg, v in moves:
        by_line.setdefault(line, []).append((reg, v))
    for line in sorted(k for k in by_line if k < TOP):
        for reg, v in by_line[line]:
            regs[reg] = v
    want = {DIWSTRT: (TOP << 8) | 0x81, DIWSTOP: ((TOP + H) & 0xFF) << 8 | 0xC1,
            DDFSTRT: 0x38, DDFSTOP: 0xD0, BPLCON1: 0, BPL1MOD: 0, BPL2MOD: 0}
    for reg, v in want.items():
        if regs.get(reg) != v:
            raise DecodeError(f"register ${reg:03X} is {regs.get(reg)}, the geometry needs ${v:04X}")
    ptr = [regs.get(BPLPT + 4 * p, 0) << 16 | regs.get(BPLPT + 4 * p + 2, 0) for p in range(6)]
    rgb, index = [], []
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
            if reg in (DIWSTRT, DIWSTOP, DDFSTRT, DDFSTOP, BPLCON1, BPL1MOD, BPL2MOD):
                raise DecodeError(f"register ${reg:03X} changes in the display, at line {line}")
        con0 = regs.get(BPLCON0, 0)
        if con0 & 0x8C00:
            raise DecodeError(f"BPLCON0 ${con0:04X}: not lowres single playfield")
        n = (con0 >> 12) & 7
        data = [read(ptr[p], 40) for p in range(n)]
        for p in range(n):
            ptr[p] += 40
        colours = [regs.get(COLOR00 + 2 * i, 0) & 0xFFF for i in range(32)]
        rrow, irow = [colours[0]] * W, [-1] * W
        for x in range(320):
            byte, bit = x >> 3, 7 - (x & 7)
            c = 0
            for p in range(n):
                c |= ((data[p][byte] >> bit) & 1) << p
            rrow[X0 + x] = colours[c]
            irow[X0 + x] = c
        rgb.append(rrow)
        index.append(irow)
    return rgb, index, [line - TOP for line in coper]
