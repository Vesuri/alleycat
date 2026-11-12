#!/usr/bin/env python3
"""Verify the original ATR against manifest/originals.sha256 and print its header facts.

Usage: tools/inspect_atr.py [ATR]   (default: ref/<the manifest's file name>)
Prints the ATR header, the boot record (sector 1) and the sector count. Exits non-zero on a
hash mismatch or a malformed header; prints, never repairs.
"""
import hashlib
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def manifest():
    entries = {}
    for line in (ROOT / 'manifest/originals.sha256').read_text().splitlines():
        if line.strip() and not line.startswith('#'):
            digest, name = line.split('  ', 1)
            entries[name] = digest
    return entries


def main(argv):
    entries = manifest()
    path = Path(argv[1]) if len(argv) > 1 else ROOT / 'ref' / next(iter(entries))
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    expected = entries.get(path.name)
    print(f'file        {path.name}  {len(data)} bytes')
    print(f'sha256      {digest}')
    if expected != digest:
        print(f'HASH MISMATCH: manifest has {expected}', file=sys.stderr)
        return 1
    magic, paragraphs, sector_size, paragraphs_high = struct.unpack_from('<HHHB', data, 0)
    if magic != 0x0296:
        print(f'NOT AN ATR: magic {magic:#06x}', file=sys.stderr)
        return 1
    header_bytes = (paragraphs | paragraphs_high << 16) * 16
    body = data[16:]
    # The first three sectors are always 128 bytes, also on double-density images.
    sectors = 3 + max(0, len(body) - 384) // sector_size if sector_size != 128 else len(body) // 128
    print(f'sector size {sector_size}')
    print(f'header size {header_bytes} bytes; body {len(body)} bytes; '
          f'{"matches" if header_bytes == len(body) else "DIFFERS"}')
    print(f'sectors     {sectors} in the body')
    flags, boot_sectors, load, init = struct.unpack_from('<BBHH', body, 0)
    print(f'boot record flags ${flags:02X}, {boot_sectors} sectors loaded at ${load:04X}, '
          f'init ${init:04X}, run at ${load + 6:04X}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
