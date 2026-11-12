"""Rough names for the map's code entries (disasm/symbols.csv, docs/static-map.md).

Every routine entry of the static map (a JSR target, a seed, an indirect or handoff target)
without a row in disasm/symbols.csv gets one: `<role>_<address>`, where the role comes from
what the routine's own static body touches (flow from the entry along branches and JMPs, not
into JSR callees or another entry, up to its RTS, RTI or exit). The name is INFERRED; the row's note says what
it rests on. Rows already in the file are never changed, so a name given by analysis stays.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from . import image
from .decode import BRANCHES

SYMBOLS = image.REPO / 'disasm' / 'symbols.csv'
FIELDS = ('address', 'name', 'kind', 'size', 'evidence', 'note')

# (role, test on (access address, is_write)); the first matches give the name, in this order
ROLES = (
    ('sound', lambda a, w: 0xD200 <= a <= 0xD208 and w),
    ('collision', lambda a, w: (0xD000 <= a <= 0xD00F and not w) or a == 0xD01E),
    ('pmg', lambda a, w: (0xD000 <= a <= 0xD011 and w) or 0xA300 <= a <= 0xA7FF),
    ('dli_colour', lambda a, w: 0xD012 <= a <= 0xD01A and w),
    ('colour', lambda a, w: 0x02C0 <= a <= 0x02C8 and w),
    ('joystick', lambda a, w: a in (0x0278, 0x0284)),
    ('console', lambda a, w: a == 0xD01F),
    ('keyboard', lambda a, w: a == 0x02FC),
    ('random', lambda a, w: a == 0xD20A and not w),
    ('display', lambda a, w: a in (0x0230, 0x0231, 0xD402, 0xD403, 0x022F, 0xD400) and w),
    ('charset', lambda a, w: a in (0x02F4, 0xD409) and w),
    ('wsync', lambda a, w: a == 0xD40A),
    ('vcount', lambda a, w: a == 0xD40B),
    ('clock', lambda a, w: 0x0012 <= a <= 0x0014),
    ('screen', lambda a, w: w and (0xB800 <= a <= 0xBBEF or 0xA600 <= a <= 0xA6C7)),
)


def body(g, entry, others=frozenset()):
    """The routine's own instructions: from entry along fall-through, branches and JMP abs,
    stopping at another routine's entry (a tail jump or a fall into it)."""
    seen, work = set(), [entry]
    while work:
        a = work.pop()
        while a in g.insns and a not in seen and (a == entry or a not in others):
            seen.add(a)
            i = g.insns[a]
            if i.mnem in BRANCHES:
                work.append(i.target)
            if i.mnem == 'JMP' and i.mode == 'abs':
                if i.target in g.insns and i.target not in others:
                    work.append(i.target)
                break
            if i.mnem in ('RTS', 'RTI', 'JMP'):
                break
            a += i.size
    return seen


def roles(g, entry, others=frozenset()):
    found = []
    calls_os = set()
    for a in body(g, entry, others):
        i = g.insns[a]
        if a in g.os_calls:
            calls_os.add(g.os_calls[a])
        if i.operand is None or i.mode in ('imm', 'rel', 'imp', 'acc') or i.mnem in ('JMP', 'JSR'):
            continue
        w = i.writes_memory()
        for role, test in ROLES:
            if role not in found and test(i.operand, w):
                found.append(role)
    if 0xE45C in calls_os:
        found.insert(0, 'vbi_install')
    if 0xE462 in calls_os:
        found.insert(0, 'vbi')
    order = [r for r, _ in ROLES]
    return sorted(set(found), key=lambda r: (r not in ('vbi', 'vbi_install'), order.index(r)
                                             if r in order else -1))


def entries(m):
    """(image, address) -> why it is an entry."""
    out = {}
    for name, g in m.cfgs.items():
        for t, why in g.seeds.items():
            if t in g.insns:
                out.setdefault((name, t), why)
        for site, t in sorted(g.calls.items()):
            out.setdefault((name, t), f'JSR target (first site ${site:04X})')
    return out


def rows(m, existing):
    have = {image.addr(r['address']) for r in existing}
    out = []
    ent = entries(m)
    starts = {n: frozenset(a for (k, a) in ent if k == n) for n in image.IMAGES}
    for (name, a), why in sorted(ent.items(), key=lambda kv: kv[0][1]):
        if a in have:
            continue
        g = m.cfgs[name]
        ph = image.PHASE[name]
        ran = a in m.tr.exec[ph]
        r = roles(g, a, starts[name])
        sites = sorted(s for s, t in g.calls.items() if t == a)
        role = '_'.join(r[:2]) if r else 'sub'
        bits = [f'{name} image', why]
        if sites:
            bits.append(f'{len(sites)} JSR sites')
        bits.append(f'touches {", ".join(r)}' if r else 'no chip register or OS variable')
        bits.append('ran on the map runs' if ran else 'never ran on the map runs')
        out.append({'address': f'${a:04X}', 'name': f'{role}_{a:04x}', 'kind': 'code',
                    'size': '', 'evidence': 'INFERRED',
                    'note': '; '.join(bits) + '; make map'})
        have.add(a)
    return out


def merge(m, path: Path = SYMBOLS):
    """symbols.csv with a rough row for every unnamed entry, sorted by address. Existing lines
    are kept byte for byte."""
    lines = path.read_text().splitlines()
    head, body_ = lines[0], lines[1:]
    existing = list(csv.DictReader(io.StringIO('\n'.join(lines) + '\n')))
    if len(existing) != len(body_):
        raise SystemExit(f'{path}: a record spans lines; keep one record per line')
    new = rows(m, existing)
    out = [(image.addr(r['address']), line) for r, line in zip(existing, body_)]
    for r in new:
        f = io.StringIO()
        csv.DictWriter(f, fieldnames=FIELDS, lineterminator='').writerow(r)
        out.append((image.addr(r['address']), f.getvalue()))
    out.sort(key=lambda t: t[0])
    return '\n'.join([head] + [line for _, line in out]) + '\n', len(new)


def missing(m, path: Path = SYMBOLS):
    have = {image.addr(r['address']) for r in csv.DictReader(path.open())}
    return sorted((n, a) for (n, a) in entries(m) if a not in have)
