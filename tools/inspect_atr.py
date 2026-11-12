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
    binary_load_stream(body[boot_sectors * 128:], boot_sectors + 1)
    return 0


def binary_load_stream(stream, first_sector):
    """Print the Atari DOS binary-load segments read from the sectors after the boot record.

    A parse of the file, not of what the loader does: the segment that runs past the end of
    the disk is reported, and which segments the boot loader really applies is for the
    reference to prove (docs/source-inventory.md).
    """
    if stream[:2] != b'\xff\xff':
        print(f'sector {first_sector}  no $FFFF binary-load header')
        return
    pos, segments, overrun = 0, [], None
    while pos + 4 <= len(stream):
        start = stream[pos] | stream[pos + 1] << 8
        if start == 0xFFFF:
            pos += 2
            continue
        end = stream[pos + 2] | stream[pos + 3] << 8
        if end < start or pos + 4 + end - start + 1 > len(stream):
            overrun = (pos, start, end)
            break
        segments.append((start, end, stream[pos + 4:pos + 5 + end - start]))
        pos += 5 + end - start
    print(f'sector {first_sector}  binary-load stream: {len(segments)} segments within the disk, '
          f'{sum(e - s + 1 for s, e, _ in segments)} bytes, ending at stream byte {pos} of {len(stream)}')
    for name, vector in (('RUNAD', 0x02E0), ('INITAD', 0x02E2)):
        for start, end, data in segments:
            if start <= vector and vector + 1 <= end:
                value = data[vector - start] | data[vector + 1 - start] << 8
                print(f'            {name} ${value:04X} (segment ${start:04X}-${end:04X})')
    for start, end, _ in segments:
        if start < 0x1000:
            print(f'            low-memory segment ${start:04X}-${end:04X}')
    high = [(s, e) for s, e, _ in segments if s >= 0x1000]
    if high:
        print(f'            other segments span ${min(s for s, _ in high):04X}-'
              f'${max(e for _, e in high):04X}')
    if overrun:
        at, start, end = overrun
        print(f'            header at stream byte {at} (${start:04X}-${end:04X}) runs past the disk')


if __name__ == '__main__':
    sys.exit(main(sys.argv))
