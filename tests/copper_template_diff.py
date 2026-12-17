#!/usr/bin/env python3
"""The Copper template against full emission, including all three lists and their owners.

Synthetic display memory supplies mode 2 and mode 4 pixels and a player with two positions.
The comparison decodes the resulting Copper lists, planes and sprites, including timing changes
to the DLI, main code's write on the same line, and a store to the display list itself.
"""
import argparse
import ctypes
import os
from pathlib import Path
import tempfile

from place_cache_diff import PRESENT, build
from present_diff import Input, Lib
from copper_decode import DecodeError


PLANTS = {
    "offset": ("(uint8_t*)words + s->offset)", "(uint8_t*)words + s->offset - 2)"),
    "mixed": ("colourSource(slot.hi) & 0xF0", "lo & 0xF0"),
    "source": ("source[r] = offset;", "source[r] = (uint16_t)(offset + 4);"),
    "compact-timing": ("uint16_t end = pokeEnd(s);", "uint16_t end = (uint16_t)(pokeEnd(s) + 114);"),
    "col-split": ("if (in.ncol != s_splitCol)\n        return false;",
                  "if (in.ncol != s_splitCol)\n        return true;"),
    "col-layout": ("if (mainColourKey(in.col[k]) != s_mainColourKeys[k])",
                   "if (mainColourKey(in.col[k]) != s_mainColourKeys[k] && false)"),
    "split-gen": ("s_splitSourceGen == s_bandSourceGen && s_splitN == s_nband",
                  "s_splitSourceGen != 0 && s_splitN == s_nband"),
    "timing-key": ("if (!id.timing || id.timing != c.timing)", "if (!id.timing || !c.timing)"),
    "record-key": ("if (was != now)\n                return false;",
                   "if (!was != !now)\n                return false;"),
    "copied-dlis": ("s_listDlis[list] = s_listDlis[from];", "(void)list;"),
    "copied-planes": ("| plane[2]) + delta;", "| plane[2]); (void)delta;"),
    "position": ("words[t.pos[k]] = value;", "(void)words;"),
    "delay": ("words[t.delay[k]] = value;", "(void)words;"),
    "palette-current": ("if (!samePalette)\n        s_paletteCurrent = 0;", "(void)samePalette;"),
    "dlist-mark": ("if (r.marked && !granulesDirty(r.addr >> 3, (uint16_t)(r.addr + r.n - 1) >> 3))",
                   "if (r.marked)"),
}


class CompactLib(Lib):
    def __init__(self, path):
        super().__init__(path)
        self.timings = {}
        self.records = {}

    def collect(self, inp):
        self.L.present_top((ctypes.c_uint8 * 0x50).from_buffer_copy(inp.top))
        for latch, x0, steps in inp.dlis:
            self.L.present_dli_begin((ctypes.c_uint8 * 0x50).from_buffer_copy(latch), x0)
            stream, timing, elapsed = bytearray(), [], 0
            for kind, reg, value, cycles in steps:
                elapsed += cycles
                if kind in (2, 3):
                    op = reg | (0x80 if cycles == 5 else 0)
                    stream.extend((0x80 | elapsed >> 8, elapsed & 255, value, op))
                    timing.append((elapsed, op, value if reg in (0x40, 0x44) else 0))
            self.L.present_dli_compact(bytes(stream), len(stream) // 4)
            # This fixture supplies matching latches at each DLI, so it emits no jump prefix.
            key = tuple(timing)
            self.L.present_dli_identity(self.timings.setdefault(key, len(self.timings) + 1),
                                        self.records.setdefault(bytes(stream), len(self.records) + 1))
            self.L.present_dli_end()
        for w in inp.pm:
            self.L.present_pm_write(*w)
        for w in inp.col:
            self.L.present_col_write(*w)


def compare(t: Lib, f: Lib):
    ram = bytearray(0x10000)
    ram[0x9000:0x900A] = bytes([0xC2, 0x00, 0xB8, 0x82, 0x44, 0x80, 0xB8, 0x41, 0, 0x90])
    ram[0x5000:0x5400] = bytes((i * 31 >> 2) & 255 for i in range(1024))
    ram[0xB800:0xB900] = bytes(range(256))
    ram[0xA410:0xA422] = b"\xD5" * 18
    top = bytearray(0x50)
    top[0], top[0x1B], top[0x1D] = 0x52, 0x11, 2
    top[0x40], top[0x43], top[0x47], top[0x49] = 0x3A, 0x90, 0xA0, 0x50
    for epoch in range(29):
        list_ = (1, 2, 0)[epoch % 3]  # a copy from 2 to 0 crosses a 64K boundary downward
        frame = min(epoch, 24)    # the last inputs move only the player
        top[0x17], top[0x18] = 0x34 + (frame % 8) * 2, 0x52
        top[0x1A] = 0x80 + (frame % 8) * 2
        top[0x12] = 0x26 + (frame % 8) * 2
        if frame in (4, 12):
            ram[0x9004 if frame == 4 else 0x9000] = 0x54 if frame == 4 else 0xC4
            for lib in t, f:
                lib.L.present_mark(0x9000)
        # The DLI's last value can be the same as at the top. On its write's line main code
        # takes precedence, so both the write's shape and the order matter for the next line.
        v = 0x52 if frame % 3 == 0 else 0x62 + (frame % 8) * 2
        first = [(0, 0, 0, 4 if frame < 16 else 98), (2, 0x18, v, 5)]
        second = [(0, 0, 0, 4), (2, 0x17, 0xA2 + (frame % 8) * 2, 4),
                  (2, 0x44, 1 + (min(frame, 18) // 3) % 3, 4), (3, 0x4A, 0, 4),
                  (2, 0x00, 0x70, 4)]
        latch = bytearray(top)
        latch[0x18] = v
        colours = [(16 if frame != 10 else 18, 3, 0x17, 0x94 + 2 * (frame % 4))]
        inp = Input(top, [(top, 32, first), (latch, 32, second)],
                    [(20, 5, 0, 0x56 + epoch)], colours if frame < 14 else [])
        untouched = {i: t.reader(i)[0](t.copper_chip[i], 8192) for i in range(3) if i != list_}
        for lib in t, f:
            why = lib.present(ram, inp, frame == 0, list_)
            if why:
                return f"frame {frame} stopped: {why}"
        if any(t.reader(i)[0](t.copper_chip[i], 8192) != old for i, old in untouched.items()):
            return f"frame {frame} wrote a Copper buffer still owned by the display"
        want = f.decode(list_)
        try:
            if t.decode(list_) != want:
                return f"frame {frame}, list {list_}: decoded Copper output differs"
        except DecodeError as err:
            return f"frame {frame}, list {list_}: {err}"
        if t.changes() != f.changes():
            return f"frame {frame}, list {list_}: palette state by line differs"
        dli, expected = ctypes.create_string_buffer(32), ctypes.create_string_buffer(32)
        n = t.L.present_list_dlis(list_, dli)
        want_n = f.L.present_list_dlis(list_, expected)
        if n != want_n or dli.raw[:n] != expected.raw[:want_n]:
            return f"frame {frame}, list {list_}: the DLI schedule differs"
    if t.L.present_patched() < 6:
        return f"only {t.L.present_patched()} list patches reached"
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tmp", type=Path)
    ap.add_argument("--plant", choices=PLANTS)
    ap.add_argument("--expect-fail", action="store_true")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="copper-template-", dir=a.tmp) as work:
        d = Path(work)
        source = PRESENT
        if a.plant:
            source = d / "plant.cpp"
            old, new = PLANTS[a.plant]
            code = PRESENT.read_text()
            if code.count(old) != 1:
                raise SystemExit(f"copper-template: plant {a.plant} has no unique site")
            source.write_text(code.replace(old, new))
        build(source, d / "template.dylib")
        build(PRESENT, d / "complete.dylib", "-DCOPPER_TEMPLATE_OFF", "-DPLACE_CACHE_OFF")
        for mode in "0", "1":
            os.environ["PRESENT_COPY"] = mode
            # A fresh copy of each library starts with all templates and list contents empty.
            t, f = (d / f"{name}{mode}.dylib" for name in ("template", "complete"))
            t.write_bytes((d / "template.dylib").read_bytes())
            f.write_bytes((d / "complete.dylib").read_bytes())
            why = compare(CompactLib(str(t)), Lib(str(f)))
            if why:
                print(f"copper-template: {'plant fails' if a.expect_fail else 'FAIL'} ({why})")
                return 0 if a.expect_fail else 1
    print("copper-template: FAIL plant survived" if a.expect_fail else "copper-template: ok (58 frames)")
    return int(a.expect_fail)


if __name__ == "__main__":
    raise SystemExit(main())
