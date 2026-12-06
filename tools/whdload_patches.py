#!/usr/bin/env python3
"""Write the WHDLoad slave's patch offsets for the built executable (docs/release.md).

    python3 tools/whdload_patches.py amiga/out/AlleyCat build/whdload/include/patches.i

The slave's patch list (whdload/AlleyCatSlave.s, resload_PatchSeg) addresses the program by
offsets through its hunks in order, as WHDLoad reports them and a disassembler shows the
relocated program. The one patch is getVBR's movec vbr,d0 ($4E7A0801): the executable must hold
exactly one, in a code hunk, else no file is written.
"""
import struct
import sys
from pathlib import Path

HUNK_HEADER, HUNK_CODE, HUNK_DATA, HUNK_BSS = 0x3F3, 0x3E9, 0x3EA, 0x3EB
HUNK_RELOC32, HUNK_SYMBOL, HUNK_END = 0x3EC, 0x3F0, 0x3F2
MOVEC_VBR_D0 = b"\x4e\x7a\x08\x01"


def hunks(data):
    """(type, header size in bytes, body) of each hunk, in order."""
    def lw(o):
        return struct.unpack(">I", data[o:o + 4])[0]
    if lw(0) != HUNK_HEADER:
        raise SystemExit("not an Amiga executable")
    o = 4
    while lw(o):
        o += 4 + 4 * lw(o)
    count, o = lw(o + 4), o + 16
    sizes = [(lw(o + 4 * i) & 0x3FFFFFFF) * 4 for i in range(count)]
    o += 4 * count
    out = []
    while len(out) < count:
        kind = lw(o) & 0x3FFFFFFF
        if kind in (HUNK_CODE, HUNK_DATA):
            n = lw(o + 4) * 4
            out.append((kind, sizes[len(out)], data[o + 8:o + 8 + n]))
            o += 8 + n
        elif kind == HUNK_BSS:
            out.append((kind, sizes[len(out)], b""))
            o += 8
        elif kind == HUNK_RELOC32:
            o += 4
            while lw(o):
                o += 8 + 4 * lw(o)
            o += 4
        elif kind == HUNK_SYMBOL:
            o += 4
            while lw(o):
                o += 8 + 4 * (lw(o) & 0xFFFFFF)
            o += 4
        elif kind == HUNK_END:
            o += 4
        else:
            raise SystemExit(f"unexpected hunk type ${kind:X}")
    return out


def main():
    exe, out = Path(sys.argv[1]), Path(sys.argv[2])
    hits, base = [], 0
    for kind, size, body in hunks(exe.read_bytes()):
        if kind == HUNK_CODE:
            hits += [base + i for i in range(0, len(body) - 3, 2) if body[i:i + 4] == MOVEC_VBR_D0]
        base += size
    if len(hits) != 1:
        raise SystemExit(f"{exe}: {len(hits)} movec vbr,d0, not the one getVBR")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(f"; From {exe.name} by tools/whdload_patches.py: do not edit.\n"
                   f"GETVBR_MOVEC = ${hits[0]:X}\n")
    print(f"{out}: getVBR's movec vbr,d0 at ${hits[0]:X}")


if __name__ == "__main__":
    main()
