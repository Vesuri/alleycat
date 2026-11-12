"""The two resident images and the annotations (docs/static-map.md).

The images are the reference captures that `make test-image` proves equal to the model built
from the ATR alone (docs/runtime-image.md):

  boot  the RAM at the state `mover` (the first execution of $0400): the boot loader at
        $0700-$087F and the mover at $0400-$0449, both as they run. Survey phase 0.
  game  the RAM at the state `game-entry` (the first execution of $932D), after the move.
        Survey phase 1.

A capture directory holds refrun dumps of those states (tools/map.sh writes it) and the
disk.atr the run booted, whose SHA-256 must be the pinned one (manifest/originals.sha256).
The images are read, never written, and stay in ignored tmp/.
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ANNOTATIONS = REPO / 'annotations'
ATR_NAME = 'Alley_Cat_1983_Synapse_Software_US_k_file.atr'
STATES = {'boot': 'mover', 'game': 'game-entry'}
PHASE = {'boot': 0, 'game': 1}
IMAGES = ('boot', 'game')
# guest code lives in RAM; $C000-$FFFF is the OS ROM and the chip page (T8)
RAM_END = 0xC000


class ImageError(Exception):
    pass


@dataclass(frozen=True)
class Image:
    name: str
    mem: bytes          # 64 KB of guest addresses as captured

    def is_ram(self, addr: int) -> bool:
        return 0 <= addr < RAM_END


def pinned_hash(name: str = ATR_NAME) -> str:
    for line in (REPO / 'manifest/originals.sha256').read_text().splitlines():
        if line.strip() and not line.startswith('#'):
            digest, n = line.split('  ', 1)
            if n == name:
                return digest
    raise ImageError(f'{name} is not in manifest/originals.sha256')


def load(capdir: Path) -> dict[str, Image]:
    capdir = Path(capdir)
    atr = capdir / 'disk.atr'
    if not atr.is_file():
        raise ImageError(f'{atr}: missing (tools/map.sh writes the captures)')
    if hashlib.sha256(atr.read_bytes()).hexdigest() != pinned_hash():
        raise ImageError(f'{atr}: SHA-256 is not the pinned one')
    out = {}
    for name, state in STATES.items():
        ram = (capdir / state / 'ram.bin').read_bytes()
        if len(ram) != 0x10000:
            raise ImageError(f'{capdir / state}/ram.bin is not 64 KB')
        out[name] = Image(name, ram)
    return out


def rows(name: str, root: Path = ANNOTATIONS) -> list[dict]:
    """An annotation table; lines starting with # are comments."""
    with (Path(root) / name).open() as f:
        return list(csv.DictReader(line for line in f if not line.startswith('#')))


def addr(text: str) -> int:
    t = text.strip()
    if not t.startswith('$'):
        raise ImageError(f'{text!r}: an address is written $XXXX')
    return int(t[1:], 16)
