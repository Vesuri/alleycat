#!/usr/bin/env python3
"""Build the release archive, dist/AlleyCat-<VERSION>.lha (docs/release.md).

    python3 tools/package_release.py [--exe amiga/out/AlleyCat] [--out dist]

After Secret Weapons of the Luftwaffe's tools/package_release.py at e664ec2
(docs/donor-changes.md), with AmigaXDev's amigaxdev.release: LH5, level-0 headers, the
members in name order under "Alley Cat Install/" after its drawer icon, all stamped with
the release date. The members are an explicit list: the executable, the WHDLoad slave, the
Installer script, the ReadMe and four icons (Rescue on Fractalus's, release/icons). No
original byte ships: a member whose SHA-256 is the ATR's is refused here, and
tools/check_release.py looks for any 64-byte block of the ATR in every member.
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ.get("AMIGA_PYLIB", os.path.expanduser("~/.local/share/amiga/pylib")))
from amigaxdev import release  # noqa: E402
from amigaxdev.release import crc16  # noqa: E402,F401  (check_release.py imports it from here)

ROOT = Path(__file__).resolve().parent.parent
PREFIX = "Alley Cat Install"
DATE = (2026, 12, 6)
STAMP = release.dos_stamp(*DATE)
ICONS = ROOT / "release/icons"
ORIGINAL_HASHES = {line.split()[0] for line in (ROOT / "manifest/originals.sha256").read_text().splitlines()
                   if line.strip()}


def version():
    return (ROOT / "VERSION").read_text().strip()


def members(exe):
    return {
        "AlleyCat": Path(exe).read_bytes(),
        "AlleyCat.slave": (ROOT / "build/whdload/AlleyCat.slave").read_bytes(),
        # Installer copies it to both game icons and sets their tools and tool types.
        "AlleyCat.inf": release.installer_icon(ICONS, "Alley Cat", game=True),
        "Install": (ROOT / "release/Install").read_bytes(),
        "Install.info": release.installer_icon(ICONS, "Alley Cat", require=(b"MINUSER=AVERAGE\0",)),
        "ReadMe": (ROOT / "release/ReadMe").read_bytes(),
        "ReadMe.info": release.template_icon(ICONS, "readme.info.b64"),
    }


def drawer_icon():
    return release.template_icon(ICONS, "drawer.info.b64")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--exe", type=Path, default=ROOT / "amiga/out/AlleyCat")
    p.add_argument("--out", type=Path, default=ROOT / "dist")
    args = p.parse_args()
    files = members(args.exe)
    release.refuse_originals(files, ORIGINAL_HASHES)
    archive = release.write(args.out / f"AlleyCat-{version()}.lha",
                            release.archive(PREFIX, files, drawer_icon(), STAMP), refuse_overwrite=True)
    print(f"{archive}: {len(files)} members and the drawer icon, {archive.stat().st_size} bytes")


if __name__ == "__main__":
    main()
