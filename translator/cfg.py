"""Recursive descent over one resident image (docs/static-map.md).

Seeds, all from annotations/: `entries.csv` (the boot and game entries), the targets of
`indirect.csv` (JMP (abs) sites, the OS's vector jumps into guest code and RTS dispatch, each
traced) and the targets of `handoffs.csv` (a jump from one image into the other). Follows
fall-through, branches, JMP abs and JSR; stops at RTS, RTI and JMP (abs). Never sweeps
linearly.

- A JSR is assumed to return to the instruction after it; the map check holds every traced
  RTS against those return sites (an RTS elsewhere is an `rts-dispatch` row of indirect.csv).
- A JMP or JSR into the OS ROM must be an entry of `os.csv` of its kind (call or jump).
- A JMP from one image to the other must be a row of `handoffs.csv`.
- A site of `stops.csv` is not decoded or followed: the translator emits a loud stop there.
  The map check holds that no stop site runs.
- Overlapping instructions, flow out of RAM, an undecoded opcode and BRK raise CfgError (all
  of them, after the descent).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import image
from .decode import BRANCHES, DecodeError, Insn, decode


class CfgError(Exception):
    pass


@dataclass
class Annotations:
    entries: dict[str, dict[int, str]]                  # image -> address -> reason
    os: dict[int, tuple[str, str]]                      # ROM address -> (name, call|jump)
    handoffs: dict[tuple[str, int], tuple[str, int]]    # (image, site) -> (image, target)
    indirect: dict[tuple[str, int], tuple[str, list[int]]]  # (image, site) -> (kind, targets)

    @classmethod
    def load(cls, root: Path = image.ANNOTATIONS) -> 'Annotations':
        a = image.addr
        entries: dict[str, dict[int, str]] = {n: {} for n in image.IMAGES}
        for r in image.rows('entries.csv', root):
            entries[r['image']][a(r['address'])] = r['reason']
        os_ = {a(r['address']): (r['name'], r['kind']) for r in image.rows('os.csv', root)}
        hand = {(r['image'], a(r['site'])): (r['target_image'], a(r['target']))
                for r in image.rows('handoffs.csv', root)}
        ind = {}
        p = Path(root) / 'indirect.csv'
        if p.exists():
            for r in image.rows('indirect.csv', root):
                ind[(r['image'], a(r['site']))] = (r['kind'], [a(t) for t in r['targets'].split()])
        return cls(entries, os_, hand, ind)


@dataclass
class Cfg:
    image: image.Image
    insns: dict[int, Insn] = field(default_factory=dict)
    body: dict[int, int] = field(default_factory=dict)          # operand byte -> its start
    seeds: dict[int, str] = field(default_factory=dict)
    succ: dict[int, list[int]] = field(default_factory=dict)    # static non-sequential successors
    os_calls: dict[int, int] = field(default_factory=dict)      # site -> ROM entry
    handoffs: dict[int, tuple[str, int]] = field(default_factory=dict)
    indirect_sites: dict[int, Insn] = field(default_factory=dict)
    calls: dict[int, int] = field(default_factory=dict)         # JSR site -> RAM target
    stops: dict[int, str] = field(default_factory=dict)         # stop sites reached -> reason
    errors: list[str] = field(default_factory=list)

    def owner(self, addr: int) -> int | None:
        """The start of the static instruction holding the byte, if any."""
        if addr in self.insns:
            return addr
        return self.body.get(addr)

    def return_sites(self) -> set[int]:
        out = {s + 3 for s in self.calls}
        out |= {s + 3 for s in self.os_calls if self.insns[s].mnem == 'JSR'}
        return out


def load_stops(root: Path = image.ANNOTATIONS) -> dict[tuple[str, int], str]:
    return {(r['image'], image.addr(r['site'])): r['reason'] for r in image.rows('stops.csv', root)}


def build(img: image.Image, ann: Annotations, stops: dict[tuple[str, int], str] | None = None) -> Cfg:
    g = Cfg(img)
    stops = stops or {}
    work: list[tuple[int, str]] = []

    def seed(addr: int, why: str):
        g.seeds.setdefault(addr, why)
        work.append((addr, why))

    for addr, why in ann.entries[img.name].items():
        seed(addr, why)
    for (name, site), (kind, targets) in ann.indirect.items():
        if name == img.name:
            for t in targets:
                seed(t, f'{kind} ${site:04X}')
    for (name, site), (tname, t) in ann.handoffs.items():
        if tname == img.name:
            seed(t, f'handoff {name} ${site:04X}')

    def flow(addr: int, why: str):
        while True:
            if not img.is_ram(addr):
                raise CfgError(f'{img.name} ${addr:04X}: flow outside RAM ({why})')
            if addr in g.insns or addr in g.stops:
                return
            if (img.name, addr) in stops:
                g.stops[addr] = stops[(img.name, addr)]
                return
            if addr in g.body:
                raise CfgError(f'{img.name} ${addr:04X}: start inside ${g.body[addr]:04X} ({why})')
            try:
                n = decode(img.mem, addr)
            except DecodeError as e:
                raise CfgError(f'{img.name} {e} ({why})') from None
            for k in range(addr + 1, addr + n.size):
                if k in g.insns or k in g.body:
                    raise CfgError(f'{img.name} ${addr:04X}: overlaps ${k:04X} ({why})')
            if n.mnem == 'BRK':
                raise CfgError(f'{img.name} ${addr:04X}: BRK reached (T14) ({why})')
            for k in range(addr + 1, addr + n.size):
                g.body[k] = addr
            g.insns[addr] = n
            why = f'${addr:04X}'
            nxt = addr + n.size
            if n.mnem in BRANCHES:
                g.succ[addr] = [n.target]
                work.append((n.target, why))
            elif n.mnem in ('JMP', 'JSR') and n.mode == 'abs':
                t = n.target
                g.succ[addr] = [t]
                if (img.name, addr) in ann.handoffs:
                    g.handoffs[addr] = ann.handoffs[(img.name, addr)]
                    g.succ[addr] = []
                    return
                if not img.is_ram(t):
                    want = 'call' if n.mnem == 'JSR' else 'jump'
                    if t not in ann.os or ann.os[t][1] != want:
                        raise CfgError(f'{img.name} ${addr:04X}: {n.text()} into the ROM is not an '
                                       f'os.csv {want} entry')
                    g.os_calls[addr] = t
                    if n.mnem == 'JMP':
                        return
                else:
                    if n.mnem == 'JSR':
                        g.calls[addr] = t
                    work.append((t, why))
                    if n.mnem == 'JMP':
                        return
            elif n.mnem == 'JMP':           # JMP (abs)
                g.indirect_sites[addr] = n
                g.succ[addr] = list(ann.indirect.get((img.name, addr), ('', []))[1])
                return
            elif n.mnem in ('RTS', 'RTI'):
                return
            addr = nxt

    while work:
        addr, why = work.pop()
        try:
            flow(addr, why)
        except CfgError as e:
            g.errors.append(str(e))
    return g


def build_all(images: dict[str, image.Image], ann: Annotations,
              stops: dict[tuple[str, int], str] | None = None) -> dict[str, Cfg]:
    return {n: build(images[n], ann, stops) for n in image.IMAGES}
