# Runtime

The hand-written runtime the translated program runs on, on the Amiga. The translator's side of
each contract is in [translator design](translator-design.md) (T4–T13), and the build is in [Amiga
build](amiga-build.md). Built so far: the ATR, the guest memory, the OS's cold start and disk
boot, SIOV, the stops, the takeover, and the chip registers the boot writes. With them the
translated boot runs from the boot record's entry to the game's entry at `$932D`, and the guest
RAM there equals the reference's (`make test-amiga`). After `$932D` the game waits for RTCLOK to
change (`wait_frame` at `$733D`), which only the VBI does, and the VBI is not built yet.

## Layout

| Path | What |
|---|---|
| `src/platform/amiga/main.cpp` | the program: the ATR, the guest memory, the cold start, the takeover, the run, the report |
| `src/platform/amiga/Takeover.cpp` | taking the machine and giving it back |
| `src/runtime/runtime.h` | the guest memory, the guest CPU at entry, the stop record, the services' declarations |
| `src/runtime/entries.s` | every entry the generated program references: `rt_run`, the stops, the OS entries, the chip registers' entries and their indexed and pointer paths, `rt_intena` |
| `src/runtime/atr.cpp`, `sha256.cpp` | the ATR through DOS and its SHA-256 check |
| `src/runtime/os.cpp` | the OS's cold start, its disk boot, SIOV |
| `amiga/boot.gdb` | the boot probe |
| `tools/amiga_boot.sh`, `tools/amiga_boot_check.py` | the boot check and its controls |
| `tools/runtime_entries_check.py` | the chip tables against `translator/chips.py` |

## The program

1. **The ATR.** `main` opens `dos.library` and reads `AlleyCat.atr` from the current directory,
   before it takes the machine (O8). Its SHA-256 must be the pinned one: the Makefile compiles
   the digest in from `manifest/originals.sha256`, and only the digest is in the executable.
   A missing file or another disk is refused with a message and return code 20.
2. **The guest memory.** 64 KB from `AllocMem` (`rt_guest`), addressed by generated code as
   `d16(a6)` with `a6 = rt_guest + $8000` (T5).
3. **The cold start** builds what the boot record's code finds, and gives its entry (below).
4. **The takeover**, then `rt_run` from the boot record's run address, looked up in the
   program's dispatch table.
5. Guest code leaves only through a stop. `main` then gives the machine back and prints the
   stop, the guest registers and the vertical blanks counted, with return code 10.

## Running guest code

`rt_run(label)` saves the C registers and enters `label` with `rt_cpu`'s A, X, Y, S and P in the
translator's places (T4, T6, T7): A, X and Y in `d0`–`d2` (X and Y zero-extended), S as `a4 =
rt_guest + $0101 + S`, C in X, N in `d3`, Z as `d4` (0 when Z is set), V, D and I in `G_V`,
`G_D` and `G_I`. It also sets `rt_native_top`, where the boot-to-game handoff puts `a7` (T10).

**The stops.** Every way out of guest code is a named stop. Each one saves `d0`–`a6` into
`rt_stop`, records its kind, and returns from `rt_run` with `a7` as `rt_run` saved it:

| Kind | From |
|---|---|
| stop site, dispatch, return, code write, BRK | the generated program's `rt_stop_*` (T10–T14), with the guest address in `d7` |
| not built yet | an entry whose service or chip model does not exist yet: its name and the 68000 address of the call |
| no chip register | an indexed or pointer access to a chip-page address without a register in that direction, or a ROM access (T8) |
| a service stopped | `rt_stop_service`, from C: a request the service does not implement |
| the entry returned | a native `rts` out of the entry label, which no guest code makes |

The report gives a call's address as `.text+$offset`, which is its address in
`amiga/out/AlleyCat.elf`. `make test-amiga`'s stop plant runs this path on the target: guest code
calls an entry that is not built, and the record, the handback and the return code must follow
([Amiga build](amiga-build.md)).

## The OS cold start

`osColdStart` (`os.cpp`) builds the RAM that AltirraOS leaves when it enters the boot record's
code (O7), in two parts:

- **The constants** are AltirraOS's state after its cold start and its disk boot, by name:
  vectors, shadows, the zero-page IOCB, the handler table, the IOCBs, the screen editor's display
  list and cursor, the stack above S. MEASURED at the reference's boot-loader state.
- **What comes from the ATR** is computed from it, by the OS's boot semantics:
  - the boot sectors, read through SIOV into CASBUF (`$0400`), each copied to BOOTAD onwards;
  - DFLAGS, DBSECT (counted down to 0), BOOTAD and DOSINI from the boot record;
  - BUFADR = BOOTAD + 128 × the sector count;
  - RAMLO = BOOTAD + 6, the entry;
  - and, from SIOV, the DCB's sector, the command frame and the checksum.

  MEASURED: a variant disk (another DOSINI, four boot sectors, and different sectors 2–4)
  changes exactly DOSINI, BUFADR, CHKSUM, CAUX1 and DAUX1. Besides those, it changes only RTCLOK
  and page one below S.
- **The registers at the entry** are the reference's: A `$07`, X `$F9`, Y `$FF`, S `$FB`, P
  `$30`. They were the same with the variant disk.

RTCLOK, ATRACT, CDTMV1 and page one below S stay as the cold start leaves them. The VBI and
SIO's timeout move them on the reference, inside the named OS ranges of the [runtime
image](runtime-image.md).

## SIO

`os_siov` (`entries.s`) arrives as the guest's `JSR $E459`. It calls `rt_os_siov` (`os.cpp`),
pulls the return address the JSR pushed and returns natively, with Y = DSTATS and N and Z from
it. A and X are kept. C and V are not passed: they are dead after the boot's only call site (T6).

`rt_os_siov` serves a disk read from the ATR:

- **The request** must be a 128-byte read from D1: (DDEVIC + DUNIT − 1 = `$31`, DCOMND `$52`,
  DSTATS `$40`). Anything else, or a sector the disk does not have, is a loud stop. MEASURED:
  the boot reads nothing else ([runtime image](runtime-image.md)).
- **The sector** goes to DBUF, every store marking its granule (T9).
- **SIO's state** is left as SIO leaves it:
  - the command frame: CDEVIC, CCOMND, CAUX1–2;
  - CHKSUM: the sum with the carry added back, which gives the reference's values for sectors
    3 and 258 and the variant's sector 4;
  - BUFRLO and BFENLO at DBUF + 128;
  - STATUS and DSTATS `$01`.

## The chip registers

The generated program reaches every chip register through its entry (T8, `translator/chips.py`):
a write's value in `d7.b`, a read's result in `d7.b`. An indexed or pointer access arrives at
`rt_chip_wx`, `rt_chip_rx`, `rt_ind_w8` or `rt_ind_r8` with the guest address in `d6.w`. Every
entry keeps the registers other than `d6`, `d7`, `a0` and `a1`.

- **The indexed path** decodes the page's register mask and jumps to the same entry as a
  constant address. The tables follow `chips.py` (`tools/runtime_entries_check.py`).
- **Built:** the three writes the boot makes: PMBASE, GRACTL and SKCTL. They latch their
  value in `rt_chip_latch`, which the presenter and the serial model will read.
- **Every other entry is a loud stop**, named "not built yet", as are SETVBV and XITVBV.
- **A pointer access** in the chip page goes to the indexed path. Any other is a stop: a ROM
  read, since the font is not loaded yet, and a store into ROM.
- **`rt_intena`** is the Amiga's INTENA (`$DFF09A`), an absolute symbol, for T13's masked
  shifts.

## Takeover

Rescue on Fractalus's plumbing ([donor changes](donor-changes.md)). After the DOS work, it saves
the View, the copper's start-up list (`copinit`), DMACON and INTENA, before writing any of them.
Then it turns off copper, bitplane and sprite DMA, leaving only the border colour, black. It
masks the blitter interrupt, replaces exec's whole VERTB vector with a handler that clears its
request and counts the vertical blanks, and turns off multitasking with `Forbid`.

`handBack` undoes this in the reverse order:

1. VERTB off;
2. the display off;
3. the copper back on `copinit`, run at once, with BPLCON3 set by hand;
4. the vector restored;
5. DMACON and INTENA as saved;
6. `Permit`, then the View.

## The boot check

`make test-amiga` runs `tools/amiga_boot.sh`:

1. The reference runs to boot-loader and game-entry, NTSC.
2. `amiga/diag_run.sh` runs `amiga/boot.gdb`, which breaks at the first instruction of `b_0706`
   and of `g_932D`. At each, it records A, X, Y, S, D and I and dumps the 64 KB of guest memory
   (`a6 − $8000`).
3. `tools/amiga_boot_check.py` checks the recorded states. Both must be recorded, and at each:
   - the RAM must equal the reference's under the runtime image's rule: a differing byte passes
     only inside a named OS range, written there by the OS;
   - A, X, Y and S must equal the reference's, and D and I its P's.

   The other flags are not compared. The program keeps only the flags live at a leader (T6),
   and `make test-host` compares those.
4. The controls, each of which must fail:
   - `tabmap`: a cold-start constant the game reads (lives);
   - `sector`: a moved sector shifted by a byte;
   - `coldst`: the loader's COLDST;
   - `x`: the X register.

MEASURED: both states equal the reference outside the named ranges. At boot-loader only RTCLOK+2
and page one below S differ. At game-entry RTCLOK, ATRACT, CDTMV1 and page one below S also
differ. The boot makes 255 sector reads, as on the reference.
