# The release

The release archive, its WHDLoad slave, its installer and their checks. The owner's direction
is in [design](design.md) O17; O8 is the rule that no original byte ships.

| Path | What |
|---|---|
| `VERSION` | the version, `0.1` |
| `src/platform/amiga/version.s` | the executable's `$VER: AlleyCat 0.1 (06.12.2026)`, in a retained section, which nothing references |
| `whdload/AlleyCatSlave.s`, `whdload/Makefile` | the slave, a Kickstart 3.1 kickemu, and its test variants, assembled into `build/whdload/` |
| `release/Install` | the Installer 43 script |
| `release/ReadMe` | the user's ReadMe, also shown by the installer |
| `release/icons/` | the four icons, base64 |
| `tools/package_release.py` | `dist/AlleyCat-<version>.lha` |
| `tools/check_release.py` | the archive's audit and its plant |
| `tools/test_whdload.py` | the game under WHDLoad |
| `tools/test_release_installer.py` | the installer under Installer 43, and the installed icon started by Workbench |

The version and its date (`06.12.2026`) are written out in five places: `VERSION`, `version.s`,
the slave's `slv_info` and `$VER`, `Install`'s `$VER` and the ReadMe's History. Nothing is
stamped at build time, so the same sources give the same bytes, and `check_release.py` checks
that the five agree.

## The archive

`dist/AlleyCat-0.1.lha` holds the drawer `Alley Cat Install` and its icon, and in it:

| Member | What |
|---|---|
| `AlleyCat` | the executable, `make amiga`'s `amiga/out/AlleyCat` |
| `AlleyCat.slave` | the slave |
| `AlleyCat.inf` | the game icon, which the installer copies to both game icons |
| `Install`, `Install.info` | the script, and its icon with `APPNAME=Alley Cat` |
| `ReadMe`, `ReadMe.info` | |

The icons are Rescue on Fractalus's at its pinned commit (`whdload/RoF Install.info`, `RoF
Install/Install.info`, `ReadMe.info` and `RoF.inf`): WHDLoad's generic install icons, with no
game art. `package_release.py` packs through AmigaXDev's `amigaxdev.release`: LH5, level-0
headers, the members in name order after the drawer icon, all dated 06.12.2026. It refuses a
member that is the ATR, and refuses to replace an archive that exists.

`check_release.py` decodes every member independently with Lhasa (`lha pq`) and checks its CRC
and that it equals its build output. The executable must be the conversion of the audited ELF
(`amigaxdev.release.audit_executable`): no DLI cache check symbols; `rt_stop`, `rt_run` and the ATR check present.
Then it checks:

- that no member holds a 64-byte block of the ATR, forward or byte-reversed. O9's character
  set is not needed as an exception: no block of the ATR occurs in the executable at all;
- the HUNK and icon magics;
- the five versions;
- the ReadMe's sections, the ATR's SHA-256 and the project's page;
- the slave's header: `NoError`, 512 KB Chip, 1 MB plus the Kickstart image's 512 KB, F10;
- that the slave is no test variant.

`--plant` puts a block of the ATR into the executable, forward and reversed, and must see it
caught.

## The installed drawer

```
Alley Cat.info
Alley Cat/Alley Cat.info            starts data/AlleyCat directly
Alley Cat/Alley Cat (WHDLoad).info  WHDLoad, Slave=AlleyCat.slave, PreLoad
Alley Cat/AlleyCat.slave
Alley Cat/ReadMe, ReadMe.info
Alley Cat/data/AlleyCat
Alley Cat/data/AlleyCat.atr         the user's disk image
```

Both game icons are project icons copied from `AlleyCat.inf`, with a 16 KB stack. Installer
sets their default tools and tool types. As in Comanche, `Alley Cat.info`'s default tool is
`data/AlleyCat`. The WHDLoad icon has no file of its own: WHDLoad takes the slave from its
tool type.

## The Workbench start

The program (`main.cpp`) follows Rescue on Fractalus's Workbench protocol:

1. Before any DOS call it takes Workbench's message, which it replies last, under a Forbid.
2. It makes the tool's drawer current, so `AlleyCat.atr` is found beside the executable.
3. It reads the icon's tool types instead of a command line: the project's for a project
   icon, otherwise the tool's.
4. A Workbench start has no `Output()`. A refusal or a stop shows its first line in a
   requester (`AutoRequest`, V33) instead, after the machine is given back.

The arguments are the same from a Shell and from tool types: `QUITAFTER=n` and `REPORT=file`
for the checks (the latter writes the output to that file), and `VERIFY=file`, which checks a
file against the pinned disk and returns 0 or 20 without starting the game. The installer
checks the user's image with `VERIFY`.

## The slave

`AlleyCatSlave.s` follows Secret Weapons of the Luftwaffe's slave at its pinned commit, without
its Custom options, its own loader and its DontCache list:

- It is a kickemu: `kick31.s`, assembled from the WHDLoad SDK's sources, boots Kickstart 3.1
  in WHDLoad's memory.
- `_bootdos` sets the cache policy: `CACHE`, falling back to `CACHECHIP`'s instruction cache
  without WHDLoad's MMU.
- It loads `data/AlleyCat`, patches it (below), and runs it through `RunCommand` with a 16 KB
  stack, as a Shell would.

The takeover replaces the level-1 to level-3 autovectors at the VBR, which it reads with the
framework's `getVBR` ([runtime](runtime.md), "Takeover"). Under WHDLoad the VBR is WHDLoad's
own, and its vector table is write-protected when WHDLoad runs the MMU (a 68040 or 68060, or
the `MMU` option): on a 68060 the takeover's first vector write was an access fault at the
VBR's `$6C`. WHDLoad forwards those interrupts to the base memory's autovectors, `$64` to
`$6C`, where Kickstart's are. So the slave patches `getVBR` to return 0: its patch list
(`resload_PatchSeg`) turns `movec vbr,d0` into `moveq #0,d0` and a `nop`, as `kick31.s`'s
commented SAD patch does. The executable itself knows nothing of WHDLoad. The patch's offset
comes from the build: `whdload/Makefile` runs `tools/whdload_patches.py` on
`amiga/out/AlleyCat`, which finds the executable's one `movec vbr,d0` (`$4E7A0801`) and writes
its offset through the hunks, as WHDLoad counts them, to `build/whdload/include/patches.i`.
It fails on none or several. So the slaves are built after the executable, and a slave
matches only the executable it was built with; `make release-check` requires the archive's
executable and slave to be the build's.

Kickstart 1.3, as in Rescue on Fractalus and Revs, does not do: on a 68020 or better the
runtime flushes the code it writes with `CacheClearE`, and `cpuAdapt` calls `CacheClearU`,
both exec V37.

The game's return code becomes WHDLoad's message. 0 is a normal return. 20 means it could not
start: the ATR is missing or wrong. Any other code means a stop: "Alley Cat stopped". The quit
key is F10, which the game's key table does not use; the left mouse button quits the game
itself.

`make -C whdload test` builds `QuitTest.slave`: it passes `QUITAFTER=1500` and sends the
game's output to `data/report`. `memfree` adds kick31.s's low-water marks (`MEMFREE`), saved
to `data/memfree` after the return.

### Memory

`CHIPMEMSIZE` is `$80000` and `FASTMEMSIZE` `$100000`. `MemFree.slave` on the a1200-030
setup, 1,500 vertical blanks from the start into the title (2026-12-06): the lowest largest
free chunk was 253,408 bytes of Chip and 370,000 of Fast. Under WHDLoad the machine needs
the 1.5 MB of ExpMem, the Kickstart image included, and the 512 KB of Chip RAM, plus
WHDLoad's own memory.

## The checks

`make release-check` runs the archive's audit and its plant. `make test-whdload` runs
`tools/test_whdload.py` on the a1200-030 setup, and its `mmu` mode on the a1200-060 setup, with
Kickstart 3.1 from a directory drive and WHDLoad 20.1:

| Mode | Pass |
|---|---|
| `quit` | `QuitTest.slave`: the game's report says it quit by `QUITAFTER` at vertical blank 1500, WHDLoad says "Return OK", and the caches hold the slave's contract (CACR `2011` without the MMU) |
| `mmu` | as `quit`, on the a1200-060 setup, and WHDLoad's report shows its MMU on (`TC`). Its plant (`--plant`), the slave's replacement changed back to the `movec`, fails with the access fault at the VBR's `$6C` |
| `noatr` | no `data/AlleyCat.atr`: the slave's "could not start" and no normal return |
| `badatr` | the ATR with one byte changed: the same |
| `memfree` | as `quit`, and prints the low-water marks (above) |

`make test-release-installer` runs `tools/test_release_installer.py` on the same setup. It
drives Commodore's Installer 43.3 on the package's `Install`, with Kickstart 3.1, the Workbench
2.04 floppy's commands and Workbench. Each requester is replaced by its answer and a marker
file, so the modes cover the script's flow; the requesters' wording and layout are checked by
eye.

| Mode | What it checks |
|---|---|
| `fresh` | the source image has a space in its name; it is checked by `VERIFY` and installed |
| `bad-atr` | the first image, with one byte changed, is refused and asked for again |
| `keep` | Keep and Use existing: the image is not asked for, the program is updated, the drawer's other files are kept |
| `replace` | a damaged installed image is replaced |
| `remove` | the old drawer is removed |
| `no-whdload` | the install completes and says WHDLoad is missing |
| `icon` | after a fresh install, Workbench starts a copy of `Alley Cat.info` from `WBStartup`, with the tool types `QUITAFTER=1500 REPORT=report` and the default tool's full path; the game's report says it quit by `QUITAFTER` at vertical blank 1500 |
| `icon-noatr` | the same without the image: the report gives the refusal |

Every mode checks the installed tree exactly: the program and the slave equal the package's,
the image equals the ATR, and both icons have their default tools, tool types and stack.
`--sabotage` runs four plants in `Install` (the direct icon's tool, the slave tool type, the
image unchecked, the image asked for under Use existing), each of which must fail its mode.

Traps the harness hit:

- Installer 43 hangs before its first form when the script has no `welcome`: the harness
  keeps it as `(if 0 (welcome))`.
- `textfile` replaces its file, it does not append to it. A marker written twice is one
  marker, so each answer writes its own.

## Building a release

`make release`, from a clean tree, does the whole release:

1. `make gen`, then a clean build of the executable;
2. the slaves;
3. `dist/AlleyCat-<version>.lha`;
4. its audit and plant.

A version bump changes the five places above, the slave's and the archive's dates in
`package_release.py` and `check_release.py`, and the ReadMe's History. Publishing the
archive is a separate step, which the owner asks for.
