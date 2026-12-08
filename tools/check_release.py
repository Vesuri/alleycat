#!/usr/bin/env python3
"""Audit the release archive and its members (docs/release.md).

    python3 tools/check_release.py [dist/AlleyCat-<VERSION>.lha] [--plant]

After Secret Weapons of the Luftwaffe's tools/check_release.py at e664ec2
(docs/donor-changes.md). Every member is decoded independently with Lhasa (`lha pq`), its CRC
checked, and must equal its build output (tools/package_release.py's list); the executable
must be the audited ELF's conversion (amigaxdev.release.audit_executable: no DLI cache check
symbols, the ATR check present). No member may be the ATR (O8) or hold any 64-byte block of
it, forward or byte-reversed. Then the HUNK and icon magics, the version and its date in the
executable, the slave, Install and the ReadMe's History, the ReadMe's sections, the slave's
header (flags, memory, quit key) and the Install icon's APPNAME.

--plant: the sabotage. A block of the ATR planted in the executable, forward and reversed,
must be caught.
"""
import argparse
import hashlib
import struct
import subprocess
import tempfile
from pathlib import Path

from package_release import ORIGINAL_HASHES, PREFIX, ROOT, STAMP, crc16, members, release, version

SIZE = 64
DATE = "08.12.2026"
ELF = ROOT / "amiga/out/AlleyCat.elf"
EXE = ROOT / "amiga/out/AlleyCat"


def atr():
    digest, name = (ROOT / "manifest/originals.sha256").read_text().split()[:2]
    data = (ROOT / "ref" / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == digest, f"ref/{name} is not the pinned ATR"
    return data


def original_blocks():
    """Every aligned 64-byte block of the ATR with more than 8 distinct bytes, both ways."""
    data, out = atr(), set()
    for a in range(0, len(data) - SIZE + 1, SIZE):
        b = data[a:a + SIZE]
        if len(set(b)) > 8:
            out.update((b, b[::-1]))
    assert len(out) > 600, "the ATR's blocks are missing"
    return out


def contains_block(data, blocks):
    # Any aligned block of the ATR occurs whole in data, so slide by one over data.
    return any(data[i:i + SIZE] in blocks for i in range(len(data) - SIZE + 1))


def convert(elf):
    """amiga/Makefile's conversion: elf2hunk -s (manifest/amiga.tsv pins it)."""
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "AlleyCat"
        subprocess.run(["elf2hunk", str(elf), str(out), "-s"], check=True, capture_output=True)
        return out.read_bytes()


def plant():
    blocks = original_blocks()
    image = EXE.read_bytes()
    assert not contains_block(image, blocks), "the executable already holds ATR bytes"
    block = next(iter(sorted(blocks)))
    for planted in (block, block[::-1]):
        mid = len(image) // 2 + 3
        assert contains_block(image[:mid] + planted + image[mid:], blocks), "plant missed"
    print("SABOTAGE PASS: a block of the ATR planted in the executable is caught, forward and reversed")


def decode(archive, expected):
    raw = archive.read_bytes()
    pos, payloads = 0, {}
    while pos < len(raw) and raw[pos]:
        size = raw[pos]
        header = raw[pos + 2:pos + 2 + size]
        assert len(header) == size and sum(header) & 255 == raw[pos + 1], "bad header checksum"
        assert header[:5] == b"-lh5-" and header[18] == 0, "expected level-zero LH5"
        packed, unpacked = struct.unpack_from("<II", header, 5)
        assert struct.unpack_from("<I", header, 13)[0] == STAMP, "wrong release date"
        n = header[19]
        assert size == 22 + n
        name_in = header[20:20 + n].decode("ascii").replace("\\", "/")
        if name_in == PREFIX + ".info":
            name = "@drawer"
        else:
            assert name_in.startswith(PREFIX + "/"), "wrong installation drawer: " + name_in
            name = name_in[len(PREFIX) + 1:]
        assert name in set(expected) | {"@drawer"} and name not in payloads, "unexpected or duplicate: " + name
        pos += size + 2
        assert len(raw[pos:pos + packed]) == packed, "truncated payload"
        data = subprocess.run(["lha", "pq", str(archive.resolve()), name_in], check=True,
                              capture_output=True).stdout
        assert len(data) == unpacked and crc16(data) == struct.unpack_from("<H", header, 20 + n)[0], \
            "bad payload CRC: " + name
        payloads[name] = data
        pos += packed
    assert raw[pos:] == b"\0" and set(payloads) == set(expected) | {"@drawer"}, "wrong archive contents"
    return payloads


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("archive", type=Path, nargs="?")
    p.add_argument("--plant", action="store_true")
    args = p.parse_args()
    if args.plant:
        return plant()
    archive = args.archive or ROOT / f"dist/AlleyCat-{version()}.lha"
    expected = members(EXE)
    payloads = decode(archive, expected)
    for name, data in expected.items():
        assert payloads[name] == data, "member differs from its build output: " + name
    assert payloads["@drawer"] == release.template_icon(ROOT / "release/icons", "drawer.info.b64")
    release.audit_executable(
        ELF, EXE, convert,
        diagnostic_patterns=[r"g_dliCheck(ed|Bad)"], runtime_symbols=["rt_stop", "rt_run", "_Z7atrLoadPKcR3AtrRS0_"])
    blocks = original_blocks()
    for name, data in payloads.items():
        assert hashlib.sha256(data).hexdigest() not in ORIGINAL_HASHES, "original file: " + name
        assert not contains_block(data, blocks), "ATR bytes in " + name
    for name in ("AlleyCat", "AlleyCat.slave"):
        assert payloads[name][:4] == b"\0\0\3\xf3", "not an Amiga HUNK executable: " + name
    for name, kind in (("AlleyCat.inf", 4), ("ReadMe.info", 4), ("Install.info", 4), ("@drawer", 2)):
        assert payloads[name][:4] == b"\xe3\x10\0\1" and payloads[name][48] == kind, "bad icon: " + name
    v = version().encode()
    stamp = b" " + v + b" (" + DATE.encode() + b")"
    assert b"$VER: AlleyCat" + stamp in payloads["AlleyCat"], "version: AlleyCat"
    assert b"$VER: AlleyCat.slave" + stamp in payloads["AlleyCat.slave"], "version: AlleyCat.slave"
    assert b"Version" + stamp in payloads["AlleyCat.slave"], "version: the slave's info"
    assert b"$VER: Install" + stamp in payloads["Install"], "version: Install"
    assert b"version" + stamp + b":" in payloads["ReadMe"], "version: the ReadMe's History"
    for heading in (b"THIS IS A PRE-ALPHA", b"What to expect:", b"Requirements:", b"Installation:",
                    b"Starting:", b"Controls:", b"Quitting:", b"History:", b"Credits:", b"Contact:",
                    b"36d0b662bb2b068a18c26d4f903438d549a4635c3251fcbe04d3c1ae427b24a6",
                    b"https://github.com/Vesuri/alleycat"):
        assert heading in payloads["ReadMe"], heading
    # WHDLoadSlave header, whdload.i: flags +14, BaseMem +16, keyexit +31, ExpMem +32.
    slave = payloads["AlleyCat.slave"]
    signature = b"\x70\xff\x4e\x75WHDLOADS"
    assert slave.count(signature) == 1, "ambiguous WHDLoad header"
    h = slave.index(signature)
    assert struct.unpack_from(">H", slave, h + 14)[0] & 0x02 == 0x02, "the slave must set NoError"
    assert struct.unpack_from(">I", slave, h + 16)[0] == 0x80000, "expected 512 KiB Chip"
    assert struct.unpack_from(">I", slave, h + 32)[0] == 0x180000, "expected 1 MiB game plus 512 KiB Kickstart"
    assert slave[h + 31] == 0x59, "F10 must be the quit key"
    assert b"QUITAFTER" not in slave and b"memfree" not in slave, "a test slave"
    assert b"APPNAME=Alley Cat\0" in payloads["Install.info"]
    assert not any(n.lower().endswith((".atr", ".xex", ".rom")) for n in payloads)
    print(f"PASS: {archive.name}: {len(payloads)} LH5 members; independent decompression, CRCs, build "
          "identity, the audited executable, no ATR bytes, versions, the slave's header and the icons")


if __name__ == "__main__":
    main()
