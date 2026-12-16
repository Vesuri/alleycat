#!/usr/bin/env python3
"""Run the mode 6/7 scanline writer on the host 68000 core and the C presenter."""

import argparse
import ctypes as C
from pathlib import Path
import struct
import tempfile

import m68k_core as M


SOURCE = Path(__file__).resolve().parents[1] / "src/runtime/present_text.s"
CODE, DONE, TABLE = 0x1000, 0x2000, 0x3000
CHARS, FONT, ROW, STACK = 0x5000, 0x6000, 0x8002, 0x14000
PLANE, WIDTH = 10080, 42
SAVED = [*(f"d{i}" for i in range(2, 8)), *(f"a{i}" for i in range(2, 7))]
PLANTS = {
    "plane": ("10081(a0)", "10083(a0)"),
    "glyph": ("lsl.w\t#3,d1", "lsl.w\t#2,d1"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library")
    parser.add_argument("--plant", choices=PLANTS)
    parser.add_argument("--expect-fail", action="store_true")
    parser.add_argument("--tmp")
    args = parser.parse_args()
    source = SOURCE.read_text()
    body = source[source.index("rt_present_text_row:"):source.index("\t.size")]
    # GAS and vasm share the instruction syntax. The ELF directives stay in the Amiga build.
    body = "\n".join(line.split("|", 1)[0] for line in body.splitlines())
    if args.plant:
        before, after = PLANTS[args.plant]
        if body.count(before) != 1:
            parser.error(f"plant {args.plant} needs one source match")
        body = body.replace(before, after)
    with tempfile.TemporaryDirectory(dir=args.tmp) as tmp:
        code = M.assemble(f"\torg\t${CODE:x}\nrt_present_text_planes equ ${TABLE:x}\n{body}\n",
                          Path(tmp) / "text.bin")

    lib = C.CDLL(args.library)
    table = (C.c_uint16 * (4 * 256 * 4)).in_dll(lib, "rt_present_text_planes")
    row_type = C.c_uint8 * (2 * PLANE + WIDTH + 2)
    lib.rt_present_text_row.argtypes = (C.c_void_p, C.POINTER(C.c_uint16), C.c_void_p)
    lib.rt_present_text_row.restype = None
    core = M.Core()
    core.map(0, 0x20000)
    core.write(CODE, code)
    core.write(TABLE, struct.pack(f">{len(table)}H", *table))
    core.write(STACK, struct.pack(">4I", DONE, ROW, CHARS, FONT))

    filled = bytes([0xA5]) * C.sizeof(row_type)
    rows = 0
    for group in range(4):
        # Exercise all glyph bytes, with neighbouring glyph rows deliberately different.
        font = bytes((64 * group + i // 8 + 17 * (i % 8)) % 256 for i in range(512))
        core.write(FONT, font)
        for shift in range(4):
            for start in range(0, 64, 20):
                columns = [(start + i) % 64 for i in range(20)]
                chars = [(((i + shift) % 4) << 8) | c for i, c in enumerate(columns)]
                expected = bytearray(filled)
                for plane in range(3):
                    line = bytearray(WIDTH)
                    for i, ch in enumerate(chars):
                        if ((ch >> 8) + 1) & (1 << plane):
                            bits = f"{font[8 * columns[i]]:08b}"
                            pixels = int("".join(b * 2 for b in bits), 2)
                            line[2 * i + 1:2 * i + 3] = pixels.to_bytes(2, "big")
                    at = 1 + plane * PLANE
                    expected[at:at + WIDTH] = line
                host = row_type.from_buffer_copy(filled)
                lib.rt_present_text_row(C.byref(host, 1), (C.c_uint16 * 20)(*chars), font)
                if bytes(host) != expected:
                    print(f"present-text: FAIL C output at row {rows}")
                    return 1
                core.write(CHARS, struct.pack(">20H", *chars))
                core.write(ROW - 1, filled)
                for i, reg in enumerate(SAVED):
                    core.w(reg, 0xCAFE0000 + i)
                why = core.run(CODE, DONE, sp=STACK, count=1000)
                if why:
                    print(f"present-text: FAIL 68000 fault at row {rows}: {why}")
                    return 1
                if core.r("a7") != STACK + 4 or any(
                    core.r(reg) != 0xCAFE0000 + i for i, reg in enumerate(SAVED)
                ):
                    print("present-text: FAIL 68000 calling convention")
                    return 1
                rows += 1
                if core.read(ROW - 1, len(filled)) != expected:
                    print(f"present-text: {'ok, the plant fails' if args.expect_fail else 'FAIL'} "
                          f"({rows} rows, 68000 planes differ)")
                    return 0 if args.expect_fail else 1
    if args.expect_fail:
        print("present-text: FAIL the plant was not detected")
        return 1
    print(f"present-text: ok ({rows} rows, all glyph bytes and colours)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
