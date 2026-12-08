#!/usr/bin/env python3
"""The runtime's chip tables against the translator's register map (make test-amiga).

Usage: tools/runtime_entries_check.py [ENTRIES.S] [--plant | --plant-latch | --plant-timed |
       --plant-inline]

src/runtime/entries.s dispatches indexed and pointer chip accesses (rt_chip_rx, rt_chip_wx)
through a table per chip and direction, by register index. Each table must name, at every
index, the entry translator/chips.py gives that register (`entry()`), or chip_none_w/_r where
the register has no such direction; the page descriptors must carry chips.py's masks. The linker
already proves every entry the program references exists; this proves the indexed path reaches
the same entry as the constant path. Each LATCH, PMLATCH, AUDCLATCH and COLLATCH entry must
latch at its register's index (GTIA $00-$1F, POKEY $20-$2F, PIA $30-$33, ANTIC $40-$4F, from
the address chips.py gives the entry). A DLI's timed entries (TLATCH, translator/chips.py DLI_TIMED) are the same, one for
every register of DLI_TIMED but WSYNC, whose antic_w_wsync_t records index $4A. --plant swaps
two GTIA write entries in a copy, --plant-latch moves COLBK's latch (COLLATCH) to COLPF3's, --plant-timed
COLBK's timed latch, so the check's controls fail. Each register the generated program accesses
inline (chips.py INLINE, T8) must use the byte its entry does: a write's symbol is defined as
rt_chip_latch at the LATCH entry's index, a read's entry is a move of the symbol into d7.
--plant-inline moves rt_latch_consol a byte down. A plant whose text does not occur once tests
nothing: it says so and exits 0, which the Makefile's `!` fails.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from translator import chips  # noqa: E402

TABLE = re.compile(r"^chip_([wr])_(gtia|pokey|pia|antic):$")
LATCH = re.compile(r"^\s+(PM|T|AUDC|COL)?LATCH\s+(\w+),\$([0-9a-fA-F]+)\s*$")
WSYNC_T = re.compile(r"^antic_w_wsync_t:\n\s+movem\.l\s+d0-d1,-\(a7\)\n\s+move\.l\s+#4<<16\|\$4a<<8,d0$",
                     re.M)


def latch_index(a):
    return {0xD0: a & 0x1F, 0xD2: 0x20 | a & 0xF, 0xD3: 0x30 | a & 3, 0xD4: 0x40 | a & 0xF}[a >> 8]


def check_latches(text):
    where = {}
    for page, (chip, mask) in chips.CHIP.items():
        for i in range(mask + 1):
            try:
                where[chips.entry(page << 8 | i, "w")] = page << 8 | i
            except chips.ChipError:
                pass
    bad, n = 0, 0
    timed = set()
    for ln in text.splitlines():
        m = LATCH.match(ln.split(";", 1)[0])
        if not m:
            continue
        n += 1
        name, got = m.group(2), int(m.group(3), 16)
        if m.group(1) == "T":
            timed.add(name)
        if name not in where:
            print(f"entries: FAIL LATCH {name} is no write entry of chips.py")
            bad += 1
        elif got != latch_index(where[name]):
            print(f"entries: FAIL LATCH {name} at ${got:02X}, its register ${where[name]:04X} "
                  f"latches at ${latch_index(where[name]):02X}")
            bad += 1
    want = set(chips.DLI_TIMED) - {"antic_w_wsync"}
    if timed != want:
        print(f"entries: FAIL the TLATCH entries differ from chips.py's DLI_TIMED: "
              f"{sorted(timed ^ want)}")
        bad += 1
    n += 1
    if not WSYNC_T.search(text):
        print("entries: FAIL antic_w_wsync_t does not record WSYNC's index $4A")
        bad += 1
    return bad, n
PAGES = re.compile(r"^chip_([wr])_pages:$")


def check_inline(text):
    bad = 0
    latches = {m.group(2): int(m.group(3), 16) for m in
               (LATCH.match(ln.split(";", 1)[0]) for ln in text.splitlines()) if m}
    for name, sym in sorted(chips.INLINE.items()):
        if "_w_" in name:
            m = re.search(rf"^{sym}\s+equ\s+rt_chip_latch\+\$([0-9a-fA-F]+)\s*$", text, re.M)
            if not m or name not in latches or int(m.group(1), 16) != latches[name]:
                print(f"entries: FAIL {sym} is not {name}'s latch byte "
                      f"({m and m.group(1)}, the entry ${latches.get(name, 0):02X})")
                bad += 1
            if not re.search(rf"^\s+xdef\s+.*\b{sym}\b", text, re.M):
                print(f"entries: FAIL {sym} is not exported")
                bad += 1
        elif not re.search(rf"^{name}:\n\s+move\.b\s+{sym},d7\n\s+rts$", text, re.M):
            print(f"entries: FAIL {name} is not a move of {sym} into d7")
            bad += 1
    return bad, len(chips.INLINE)


def parse(text):
    tables, pages, cur, page = {}, {}, None, None
    for ln in text.splitlines():
        s = ln.split(";", 1)[0].rstrip()
        m, p = TABLE.match(s), PAGES.match(s)
        if m:
            cur, page = (m.group(1), m.group(2)), None
            tables[cur] = []
            continue
        if p:
            page, cur = p.group(1), None
            pages[page] = []
            continue
        if s and not s[0].isspace():
            cur = page = None
            continue
        f = s.split(None, 1)
        if len(f) < 2:
            continue
        if cur and f[0] == "dc.l":
            tables[cur] += [x.strip() for x in f[1].split(",")]
        elif page and f[0] in ("dc.w", "dc.l"):
            pages[page] += [(f[0], [x.strip() for x in f[1].split(",")])]
    return tables, pages


def check(text):
    tables, pages = parse(text)
    bad, n = 0, 0
    for page, (chip, mask) in sorted(chips.CHIP.items()):
        for rw in "wr":
            got = tables.get((rw, chip))
            if got is None or len(got) != mask + 1:
                print(f"entries: FAIL chip_{rw}_{chip}: {0 if got is None else len(got)} "
                      f"entries, chips.py has {mask + 1} registers")
                bad += 1
                continue
            for i in range(mask + 1):
                addr = page << 8 | i
                try:
                    want = chips.entry(addr, rw)
                except chips.ChipError:
                    want = f"chip_none_{rw}"
                n += 1
                if got[i] != want:
                    print(f"entries: FAIL chip_{rw}_{chip}[{i}] (${addr:04X}) is {got[i]}, "
                          f"chips.py says {want}")
                    bad += 1
    for rw in "wr":
        rows = pages.get(rw, [])
        desc = [(rows[k][1][0], rows[k + 1][1][0]) for k in range(0, len(rows) - 1, 2)]
        if len(desc) != 8:
            print(f"entries: FAIL chip_{rw}_pages has {len(desc)} descriptors, not 8 ($D0-$D7)")
            bad += 1
            continue
        for k, (m, table) in enumerate(desc):
            c = chips.CHIP.get(0xD0 + k)
            want = (f"${c[1]:02x}", f"chip_{rw}_{c[0]}") if c else ("0", "0")
            n += 1
            if (m.lower(), table) != want:
                print(f"entries: FAIL chip_{rw}_pages ${0xD0 + k:02X}: {m} {table}, "
                      f"chips.py says {want[0]} {want[1]}")
                bad += 1
    lb, ln = check_latches(text)
    ib, inn = check_inline(text)
    return bad + lb + ib, n + ln + inn


def main(argv):
    args = [a for a in argv[1:] if a not in ("--plant", "--plant-latch", "--plant-timed",
                                         "--plant-inline")]
    path = Path(args[0]) if args else ROOT / "src/runtime/entries.s"
    text = path.read_text()
    plants = {
        "--plant": ("gtia_w_hposp0,gtia_w_hposp1", "gtia_w_hposp1,gtia_w_hposp0"),
        "--plant-latch": ("\tCOLLATCH\tgtia_w_colbk,$1a", "\tCOLLATCH\tgtia_w_colbk,$19"),
        "--plant-timed": ("TLATCH\tgtia_w_colbk,$1a", "TLATCH\tgtia_w_colbk,$19"),
        "--plant-inline": ("rt_latch_consol\tequ\trt_chip_latch+$1f",
                           "rt_latch_consol\tequ\trt_chip_latch+$1e"),
    }
    for flag, (old, new) in plants.items():
        if flag in argv:
            if text.count(old) != 1:
                print(f"entries: FAIL the plant {flag}'s text occurs {text.count(old)} times: "
                      f"nothing planted")
                return 0
            text = text.replace(old, new, 1)
    bad, n = check(text)
    if n == 0 or bad:
        print(f"entries: FAIL {bad} of {n} table entries differ from translator/chips.py")
        return 1
    print(f"entries: ok, {n} table entries, page descriptors and latches follow translator/chips.py")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
