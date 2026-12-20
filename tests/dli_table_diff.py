"""The table handlers' tables (make test-present, docs/translator-design.md T17 point 1, O14)
against their generated code: each table that `make gen` emits into program.s (dli_table_index,
parallel to dli_eval_table) is held to its handler's translated code, run whole on the host 68000
core as tests/dli_gen.py runs it, for every counter value c (0-31) from random guest memory with
the counter's byte c.

For each run: the code's timed writes (their end in the handler's counted cycles, 4 cycles, the
latch index and the value) are the row's, in order, each value the row's constant or the byte at
its source; the counter's byte is c + 1 after it and every other byte outside the stack page is
unchanged. Each table's reader map is the one its rows give, and every source lies in the DLIs'
read set (keep_read_ranges) and outside the OS's RAM ($0000-$047F).

--plant P mutates the parsed tables before the comparison; each plant must fail (--expect-fail):
end (a write one cycle late), source (a source one byte on), const (a source taken for a
constant), drop (a row's last write dropped), reader (a reader bit cleared), row (each row taken
for the next counter value's).
"""
from __future__ import annotations

import argparse
import random
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO))
import dli_gen  # noqa: E402
import m68k_diff as D  # noqa: E402

COUNTERS = 32
OS_RAM_END = 0x0480
PLANTS = ("end", "source", "const", "drop", "reader", "row")


def words(lines: list[str], i: int) -> tuple[list[tuple[str, int]], int]:
    """The dc lines from lines[i] to the next label: (size, value) each; and the index after."""
    out = []
    while i < len(lines) and lines[i].startswith("\t"):
        m = re.match(r"\tdc\.([bwl])\t(.*)$", lines[i])
        if not m:
            break
        for v in m.group(2).split(","):
            v = v.strip()
            out.append((m.group(1), int(v[1:], 16) if v.startswith("$") else
                        int(v) if v.lstrip("-").isdigit() else v))
        i += 1
    return out, i


def parse(program: Path) -> tuple[dict, list[tuple[int, int]]]:
    """program.s's tables, {handler: (counter, rows, readers)}, rows [[(end, latch, const, src)]],
    readers {address: bits}; and its keep_read_ranges."""
    lines = program.read_text().splitlines()
    at = {ln.split(":")[0]: k for k, ln in enumerate(lines) if re.match(r"^\w+:", ln)}

    def block(label: str) -> list[tuple[str, int]]:
        k = at[label]
        rest = lines[k].split(":", 1)[1]
        first = [rest] if rest.strip() else []
        got, _ = words(first + lines[k + 1:], 0)
        return got

    ev = [v for s, v in block("dli_eval_table")][0::2]
    count = block("dli_eval_count")[0][1]
    ev = ev[:count]
    index = [v for s, v in block("dli_table_index")][:count]
    tables = {}
    for h, lab in zip(ev, index):
        if lab == 0:
            continue
        head = block(lab)
        counter, nreaders = head[0][1], head[1][1]
        rows_raw = block(f"{lab}_rows")[:2 * COUNTERS * 2]
        writes_raw = block(f"{lab}_writes")
        readers_raw = block(f"{lab}_readers")[:3 * nreaders]
        writes = [tuple(v for _, v in writes_raw[k:k + 4]) for k in range(0, len(writes_raw), 4)]
        rows = []
        for c in range(COUNTERS):
            first, n = rows_raw[3 * c][1], rows_raw[3 * c + 1][1]
            rows.append([writes[first + j] for j in range(n)])
        readers = {readers_raw[3 * k][1]: readers_raw[3 * k + 2][1] for k in range(nreaders)}
        tables[h] = (counter, rows, readers)
    ranges = [tuple(v for _, v in block("keep_read_ranges")[2 * k:2 * k + 2])
              for k in range(block("keep_read_count")[0][1])]
    return tables, ranges


def derived(rows: list) -> dict[int, int]:
    """The reader map rows give."""
    out: dict[int, int] = {}
    for c, row in enumerate(rows):
        for end, latch, const, src in row:
            if not const:
                out[src] = out.get(src, 0) | 1 << c
    return out


def plant(tables: dict, p: str) -> None:
    """Plant p into the parsed tables, at the first place it changes; but for the reader plant,
    the reader map then the one the rows give, so the runs find the plant."""
    planted(tables, p)
    if p != "reader":
        for h, (counter, rows, readers) in tables.items():
            tables[h] = (counter, rows, derived(rows))


def planted(tables: dict, p: str) -> None:
    for h, (counter, rows, readers) in sorted(tables.items()):
        if p == "row":
            tables[h] = (counter, rows[1:] + rows[:1], readers)
            return
        if p == "reader":
            if readers:
                a = min(readers)
                readers[a] &= readers[a] - 1
                return
            continue
        for row in rows:
            for j, (end, latch, const, src) in enumerate(row):
                if p == "end":
                    row[j] = (end + 1, latch, const, src)
                    return
                if p == "drop":
                    row.pop()
                    return
                if not const and latch != 0x4A and p == "source":
                    row[j] = (end, latch, const, src + 1)
                    return
                if not const and latch != 0x4A and p == "const":
                    row[j] = (end, latch, 1, src & 0xFF)
                    return
    raise SystemExit(f"dli-table: plant {p} found no place")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gen", required=True, help="the map's images (tests/dli_gen.py)")
    ap.add_argument("--program", default=str(REPO / "build/gen/program.s"))
    ap.add_argument("--cases", type=int, default=4, help="random memories a counter value")
    ap.add_argument("--plant", choices=PLANTS)
    ap.add_argument("--expect-fail", action="store_true")
    opt = ap.parse_args(argv)
    program, cases = Path(opt.program), opt.cases
    tables, ranges = parse(program)
    if not tables:
        print("dli-table: FAIL program.s emits no table")
        return 1
    if opt.plant:
        plant(tables, opt.plant)
    gen = dli_gen.from_args([f"--gen={opt.gen}"])
    rng = random.Random(0x7AB1E)
    bad: list[str] = []
    runs = writes = 0

    def in_set(a: int) -> bool:
        return any(lo <= a <= hi for lo, hi in ranges)

    for h, (counter, rows, readers) in sorted(tables.items()):
        want = derived(rows)
        for src in want:
            if src < OS_RAM_END or not in_set(src):
                bad.append(f"${h:04X}: source ${src:04X} outside the read set or in the OS's RAM")
        if want != readers:
            a = min(set(want) ^ set(readers) or {x for x in want if want[x] != readers[x]})
            bad.append(f"${h:04X}: reader map at ${a:04X}: {readers.get(a, 0):08X}, its rows give "
                       f"{want.get(a, 0):08X}")
        for c in range(COUNTERS):
            for k in range(cases):
                if bad:
                    break
                mem = bytearray(rng.randbytes(0x10000))
                mem[counter] = c
                why = gen.run(h, bytes(mem))
                runs += 1
                if why:
                    bad.append(f"${h:04X} counter {c}: the handler's run: {why}")
                    break
                got = gen.writes
                row = [(end, 4, latch, src if const else mem[src])
                       for end, latch, const, src in rows[c]]
                writes += len(got)
                if got != row:
                    j = next((i for i, (x, y) in enumerate(zip(got, row)) if x != y),
                             min(len(got), len(row)))
                    bad.append(f"${h:04X} counter {c} case {k}: write {j} "
                               f"{got[j] if j < len(got) else None} from the code, "
                               f"{row[j] if j < len(row) else None} from the table "
                               f"({len(got)} and {len(row)} writes)")
                    break
                after = gen.c.read(D.GUEST, 0x10000)
                diff = [a for a in range(0x10000) if after[a] != mem[a] and a >> 8 != 1]
                if diff != [counter] or after[counter] != (c + 1) & 0xFF:
                    bad.append(f"${h:04X} counter {c}: memory after the run differs at "
                               f"{', '.join(f'${a:04X}' for a in diff[:4])}")
                    break
    expect_fail = opt.expect_fail
    what = (f"{len(tables)} tables, {' '.join(f'${h:04X}' for h in sorted(tables))}, "
            f"{COUNTERS} counter values, {runs} runs, {writes} writes")
    if bad:
        for b in bad[:6]:
            print(f"dli-table: {b}")
        if expect_fail:
            first = bad[0].replace("(", "[").replace(")", "]")
            print(f"dli-table: ok, the plant fails ({first})")
            return 0
        print(f"dli-table: FAIL ({what})")
        return 1
    if expect_fail:
        print(f"dli-table: FAIL, the plant passes ({what})")
        return 1
    print(f"dli-table: ok ({what})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
