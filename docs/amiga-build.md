# Amiga build

How the Amiga executable is built, run and probed on the target model (AmigaXDev's new-port
playbook §6 and §10; its port toolchain and headless FS-UAE references). The program is still
empty: it returns to DOS with code 0. `make test-amiga` proves the build and the run.

## Layout

| Path | What |
|---|---|
| `src/platform/amiga/GCCRuntime.cpp` | the program's entry (`_start`), `SysBase`, the C++ heap over `AllocMem` and `FreeMem`, `__cxa_pure_virtual` |
| `src/platform/amiga/main.cpp` | `main` |
| `src/platform/amiga/framework/` | the framework, copied unchanged from `$AMIGA_FRAMEWORK` (`UPSTREAM.md`) |
| `amiga/Makefile` | the build: `out/AlleyCat` (the executable), `out/AlleyCat.elf`, `.map` and `.s` |
| `amiga/env.sh` | sources the shared environment |
| `amiga/stage.sh` | the machine and the boot volumes, sourced by the three launchers |
| `amiga/run.sh`, `debug.sh`, `diag_run.sh` | the launchers, on the shared `$FSUAE_COMMON` |
| `amiga/main.gdb` | `diag_run.sh`'s default probe |
| `tools/link_audit.sh`, `tools/link_audit_check.sh` | the link audit and its plants |
| `tools/amiga_quit.sh` | the quit check |
| `manifest/amiga.tsv`, `tools/amiga_pins.sh` | the pinned toolchain, emulator and Kickstart, and their check |

Everything under `src/` and `amiga/` is hand-written runtime code: `make gen-check`'s G2 lint
(`translator/check.py lint`) rejects guest-address names in it, C++ included.

## The build

`make amiga`, or `cd amiga && . ./env.sh && make`.

- **Pins:** the build first checks the compilers, the assembler, the linker, vasm, `elf2hunk`
  and the toolchain's CRT against their SHA-256 pins in `manifest/amiga.tsv`. Each launch
  checks FS-UAE and the a500 setup's Kickstart the same way.
  - A run on another emulator (`$FSUAE`) or machine (`AMIGA_SETUP`) says it is unpinned and
    checks the rest.
- **Flags:** the toolchain's common set: `-m68000 -msoft-float -O2 -fomit-frame-pointer`,
  `-ffunction-sections -fdata-sections` linked with `--gc-sections`, and `-g` always, since
  the debuggers read the ELF.
  - The framework's assembly goes through vasm `-m68010 -no-opt`; the one 68010 instruction
    is `getVBR`'s `movec`.
  - `elf2hunk -s` writes the executable without its symbol table.
- **Paths:** the recipes use paths relative to `amiga/`, because the repository's own path
  may contain spaces. The toolchain's (`~/.local`) has none, as GCC needs.
- **Rebuilds:** make tracks headers (`-MMD`) but not `-D` values or `OPT`; `make clean` after
  changing them.
- **The entry:** the toolchain's `_start` (`gcc8_c_support.c`) discards `main`'s return code.
  The Makefile renames it (`-D_start=alleyCatUnusedSharedStart`), and `GCCRuntime.cpp`'s
  `_start` runs the same constructors and destructors and returns `main`'s code, so that a
  refusal before takeover (error 20) reaches the shell.
- **The link audit** (`tools/link_audit.sh`) runs on every link and deletes the ELF on a
  failure:
  - `_start` must be at 0 in `.text`, where DOS enters;
  - no 32-bit multiply or divide helper, no 64-bit helper and no soft-float helper may be
    defined or referenced;
  - no 68010 or later instruction or addressing mode may be in the disassembly.

## The machine and the boot volumes

`stage.sh` selects AmigaXDev's `a500` setup unless `AMIGA_SETUP` names another: an OCS A500
with a 7 MHz cycle-exact 68000, 512 KB Chip and 512 KB slow RAM (owner decision O5), on
Kickstart 3.1, which boots directory drives.

- `dh1` holds the executable (`ALLEYCAT_EXE` names another).
- `dh0` boots it. Its startup-sequence is `FAILAT 21`, `cd dh1:`, `AlleyCat`, then an echo of
  `$RC` into `dh1/quit.txt`.
  - `cd dh1:` and the bare name stay on separate lines: the gdb stub's trigger matches the
    name the shell runs.
  - `FAILAT 21` lets the echo run after a failed load or a nonzero code.
- Every run starts without saved state: a state saved while a debug run held the CPU
  makes any build look frozen.

## The launchers

| Script | Does |
|---|---|
| `./run.sh` | windowed, with sound. `WINDOW=none WARP=1` runs it headless; the return code is in `.run/dh1/quit.txt` |
| `./debug.sh [script.gdb]` | the gdb stub and `m68k-amiga-elf-gdb` on the ELF; with a script, gdb runs it after connecting and the script's `quit` status is the exit status. The emulator is stopped on exit |
| `./diag_run.sh [SECONDS]` | headless, gdb running `$GDBSCRIPT` (default `main.gdb`) in the background into `.run/gdb-out.log`; the deadline (default 30 s) is a ceiling, not a success |

They follow Rescue on Fractalus's, whose `diag_run.sh` is the A500 template, on the shared
launcher. Each starts only its own emulator, records it, and stops only that one. A run's
work directory is `FSUAE_RUN` (default `.run`), relative to `amiga/`.

`main.gdb` breaks at `main`'s first instruction (`ALLEYCAT_MAIN`), then at the return
address main was entered with (`ALLEYCAT_RETURNED`, with d0). gdb's `finish` cannot do the
second, since `main` is the outermost frame it knows. On the a500 setup, the program loads
into slow RAM (`main` at `$C17890`, the return at `$C17866`).

## make test-amiga

1. `tools/link_audit_check.sh`: a clean object passes the link audit, and each of seven plants
   fails it: `__mulsi3`, `__divdi3`, `__mulsf3`, `_start` not at 0, and, compiled
   `-m68020`, `muls.l` and a scaled index.
2. The build, with its link audit.
3. `tools/amiga_quit.sh`: `run.sh` boots the executable headless and in warp, and
   `quit.txt` must say `rc 0` within 90 s (`QUIT_SECONDS`). The controls must not:
   - a plant whose `main` returns 5, linked from the build's runtime objects, must say `rc 5`;
   - the executable cut in half must fail to load (`rc 10`).
