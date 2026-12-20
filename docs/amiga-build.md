# Amiga build

How the Amiga executable is built, run and probed on the target model (AmigaXDev's new-port
playbook §6 and §10; its port toolchain and headless FS-UAE references). What the program does
is in [runtime](runtime.md): so far, the translated boot from the user's ATR to the game's
entry, and the game on from there with the VBI, the DLIs, the guest clock and the presenter.
`make test-amiga` proves the build, the launch, the quit, the boot and the presented frames.

## Layout

| Path | What |
|---|---|
| `src/platform/amiga/GCCRuntime.cpp` | the program's entry (`_start`), `SysBase`, the C++ heap over `AllocMem` and `FreeMem`, `__cxa_pure_virtual` |
| `src/platform/amiga/main.cpp`, `Takeover.cpp`, `VbiDelivery.cpp`, `RealTime.cpp` | `main`, the takeover, the VBI delivery's C half and real time from the beam ([runtime](runtime.md)) |
| `src/runtime/` | the runtime: the entries the generated program calls, the ATR, the OS, the guest clock ([runtime](runtime.md)) |
| `build/gen/program.o` | the translated program, as `make gen` assembled it (`-m68000 -Felf`) |
| `src/platform/amiga/framework/` | the framework, copied from `$AMIGA_FRAMEWORK` with one local change (`UPSTREAM.md`) |
| `amiga/Makefile` | the build: `out/AlleyCat` (the executable), `out/AlleyCat.elf`, `.map` and `.s`; the OS character set (O9) generated into `build/font/` by `tools/atari_font.py` |
| `amiga/env.sh` | sources the shared environment |
| `amiga/stage.sh` | the machine and the boot volumes, sourced by the three launchers |
| `amiga/run.sh`, `debug.sh`, `diag_run.sh` | the launchers, on the shared `$FSUAE_COMMON` |
| `amiga/boot.gdb` | the boot probe, `diag_run.sh`'s default ([runtime](runtime.md)) |
| `tools/link_audit.sh`, `tools/link_audit_check.sh` | the link audit and its plants |
| `tools/amiga_quit.sh` | the launch checks |
| `tools/amiga_boot.sh`, `tools/amiga_boot_check.py` | the boot check ([runtime](runtime.md)) |
| `tools/amiga_play.sh` | the play check ([runtime](runtime.md), "The keeps") |
| `tools/amiga_alley.sh`, `tools/amiga_alley_check.py` | the alley check ([runtime](runtime.md), "The keeps") |
| `tools/runtime_entries_check.py` | the runtime's chip tables against `translator/chips.py` |
| `tests/ind_read_diff.py` | `rt_ind_r8`, the read through a pointer at `$C000` and above, on the host 68000 core |
| `manifest/amiga.tsv`, `tools/amiga_pins.sh` | the pinned toolchain, emulator and Kickstart, and their check |

Everything under `src/` and `amiga/` is hand-written runtime code: `make gen-check`'s G2 lint
(`translator/check.py lint`) rejects guest-address names in it, C++ included.

## The build

`make amiga` runs `make gen`'s generation, then `cd amiga && . ./env.sh && make`; the
Makefile alone needs `build/gen/program.o` to exist.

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
  - The runtime's assembly (`src/runtime/entries.s`) goes through vasm `-m68000 -no-opt`.
  - The generated program is linked as `make gen` assembled it. Its sections are `.text`,
    `.data` and `.bss`, so the link merges them with the runtime's into the three sections a
    debugger relocates, and its labels (`b_0706`, `g_932D`) are in the ELF for gdb.
  - The pinned ATR's SHA-256 is compiled in from `manifest/originals.sha256`.
  - `-Wno-volatile-register-var`: the OS's inline library calls pass their arguments in
    register variables, which GCC 15 warns about at every call.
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

- `dh1` holds the executable (`ALLEYCAT_EXE` names another) and the user's disk,
  `AlleyCat.atr`: the pinned ATR from `ref/`, checked against `manifest/originals.sha256`.
  `ALLEYCAT_ATR` names another file, or `none` for no disk (the controls).
- `dh0` boots it. Its startup-sequence is `FAILAT 21`, `cd dh1:`, `AlleyCat >out.txt` with
  `ALLEYCAT_ARGS` as the arguments (`QUITAFTER=n`, [runtime](runtime.md)), then an echo of
  `$RC` into `dh1/quit.txt`. `dh0` has no `C:` commands; the program itself writes a refusal's
  or a stop's lines to the shell's window (`*`) as well when its output is not that window.
  - `cd dh1:` and the bare name stay on separate lines: the gdb stub's trigger matches the
    name the shell runs.
  - `FAILAT 21` lets the echo run after a failed load or a nonzero code.
- Every run starts without saved state: a state saved while a debug run held the CPU
  makes any build look frozen.

## The launchers

| Script | Does |
|---|---|
| `./run.sh` | windowed, with sound. `WINDOW=none WARP=1` runs it headless; the return code is in `.run/dh1/quit.txt` and the output in `.run/dh1/out.txt`. `JOY1_DEVICE` is the FS-UAE device in joystick port 1 (default `keyboard`: the cursor keys and right Ctrl or Alt; a controller's name for a controller), as in `debug.sh` |
| `./debug.sh [script.gdb]` | the gdb stub and `m68k-amiga-elf-gdb` on the ELF; with a script, gdb runs it after connecting and the script's `quit` status is the exit status. The emulator is stopped on exit |
| `./diag_run.sh [SECONDS]` | headless, gdb running `$GDBSCRIPT` (default `boot.gdb`) in the background into `.run/gdb-out.log`; the deadline (default 30 s) is a ceiling, not a success. `DRIVER` names a command to run instead of gdb, with `DEBUG_PORT`, `ALLEYCAT_RUN`, `ALLEYCAT_ELF` and `GDB` in its environment (`tools/a500_tape.py`); `JOY1_DEVICE` is the FS-UAE device in joystick port 1 (default none; `keyboard` lets the harness's `JOY2_` input drive it) |

`NTSC=1` runs any of them on an NTSC Amiga (the shared FS-UAE launcher's NTSC timing); the
runtime takes the standard from graphics.library at the takeover.

They follow Rescue on Fractalus's, whose `diag_run.sh` is the A500 template, on the shared
launcher. Each starts only its own emulator, records it, and stops only that one. A run's
work directory is `FSUAE_RUN` (default `.run`), relative to `amiga/`.

`boot.gdb` records the guest state and dumps the guest memory at the boot record's entry and at
the game's ([runtime](runtime.md), "The boot check"); its dumps go to `$dumpdir`, by default
`.run`. On the a500 setup the program loads into slow RAM.

## Profiles

`make profile` (`tools/a500_profile.sh`, `tools/a500_profile.py`) gives the A500's cycles by
surface in named scenes of the current build: the instrument of item 25's speed steps.

- **A scene** is an input script run on the A500 setup by `tools/a500_tape.py` to a state, then N
  vertical blanks more, then a number of fields profiled by FS-UAE's `monitor profile` (every
  instruction's cycles). `title` is title+120 for 100 fields, `convert` the title's first
  conversions (title+0, 40 fields), `alley` play+60 for 20 fields with the stick right. The
  profile driver defaults to FS-UAE's deterministic mode. For the longer alley checks use
  `make profile PROFILE_SCENES="alley alley-keys alley-joystick alley-fence"`.
  `alley-keys` aligns at play+1 on a whole-field boundary and captures through the
  last whole field before pause. `alley-joystick` uses the joystick tape's play-relative
  events with the same short window as `alley`. `alley-fence` follows the route driver
  until the cat is moving right toward the first bin at X 48 or above, then profiles
  40 fields with that input held to include the longer waits on the approach.
  `alley-walk-in` and `alley-fence-long` use the same input and alignment as
  `alley` and `alley-fence`, over 400 and 250 fields respectively. These diagnostics
  hold START for up to 70 VBIs and release it before measuring play. The input tests
  use their original START and fire taps. `alley-walk-centre` is the automatic walk-in
  with the stick centred: it profiles from the first playable frame, 10 fields a capture
  and one from X 100 on, until the guest has finished the walk-in at X `$78` and the list
  on show has sprite 0 there, as `tools/a500_walk_in.py` times it, and records the fields
  of the first alley list and of both arrivals. `a500_profile.py demand PROFILE` prices
  an alley profile at the reference's pass rate (1,200 passes in 56 fields, the automatic
  walk-in's, by default): the translated main code and its runtime calls a completed pass,
  the rest of the runtime a served VBI, the presenter's unchanged and changed pictures a
  call, and the field they make with a changed picture each field. The generated
  targets of the Atari OS's deferred VBI dispatch in `annotations/indirect.csv`
  identify handler work when the stack has no delivery frame. [Alley plan](open-work.md)
- **Automatic alley walk-in.** `tools/a500_walk_in.py` leaves the stick centred and times
  the walk from the first Copper list with the alley's 25 DLI requests to sprite 0 at X
  `$78` and the guest clearing its walk-in flag at `$990F`. It counts physical fields and
  reads the guest position, pass and wait counts at field boundaries. After `make amiga`,
  run from `amiga/` with `AMIGA_SETUP=a500` or `a1200-fast`.

  ```sh
  WINDOW=none AMIGA_SETUP=a500 WARP=1 DETERMINISTIC=1 JOY1_DEVICE=keyboard \
    FSUAE_RUN=../tmp/walk-in/a500/run \
    DRIVER='python3 -u ../tools/a500_walk_in.py ../tmp/walk-in/a500/walk.txt' \
    ./diag_run.sh 300
  ```

  Use the unprofiled result for the timing comparison. Add `--profile FILE` to the driver
  to collect one second of instruction and video trace starting 60 PAL fields after the
  first alley list. The sprite position measures the walk-in endpoint. Full-picture
  acceptance compares the scanout separately. [Measurements](design.md#automatic-alley-walk-in)
- **The surfaces.** Each instruction's cycles go to the innermost function of its call stack (the
  stacks rebuilt by AmigaXDev's `amigaxdev.callprofile`) that a surface owns, by the runtime's
  names: the DLIs, the collisions and PM, the presenter, the OS VBI, the sound, the guest clock,
  the waits, the interrupt delivery. Generated code that no surface owns is main code, under
  the delivery the guest's VBI; runtime code that none owns, such as a chip entry, is other.
  The report lists the surfaces' cycles a field, the guest's progress (the passes at
  `reference/budget.tsv`'s pass heads, the title's attract steps at `$577D`) and the frames (the
  vertical blanks served, the frames handed to the presenter, those dropped while it ran, and
  the Copper lists published, emitted or patched). For the title it also reports builds,
  unchanged frames, waits, spins and guest cycles dropped over the capture. The function rows
  give self and inclusive cycles and entries per field.
- **Alley cadence.** The driver uses the harness's exact field boundaries and saves a
  `*.fields.csv` ledger beside each reduction. The ledger counts VBI service and
  accepted or dropped input frames. The presenter entry and return pair a completed build
  with its changed or unchanged result. The traced COP1LC store counts a publication in
  the field where the write occurred. A write in a later field than its source VBI is
  late. Publications whose source preceded the capture are counted as carried, and
  accepted frames whose presenter has yet to return are pending. The profile reports those
  boundaries separately. A field misses the presenter deadline if it serves other than one
  VBI, drops its input, or fails to publish or prove the picture unchanged by the end of the source field.
  This counts each missed field once. The scanout check below also tests the
  physical display. The profile also reports passes, `$66BA` calls, VCOUNT turns per completed
  delay call, waits, spins, dropped guest cycles and DLI, sprite and conversion workload.
  The profile aligns the short window to its requested guest VBI even if an alignment
  field missed delivery. The comparison groups complete `rt_clock_alley` calls by turn
  count and whether they reach `$41`. It prices the translated main code per completed
  pass and reports the costs of reached `$66BA` calls without preempting interrupts.
  For `$76E3` it times the batched replay from the call
  to the cache entry until the batch closes the record or takes the miss path. The report
  counts warm hits, hits that encode the entry, misses and handler evaluations. The comparison
  pairs warm hits by DLI index and step count, using the smaller count for each pair.
  The collision rows give call counts and per-call costs for the scan, candidate selection and
  walk, and price the walk separately at a read and at the VBI. HITCLR uses self cycles because
  the clock tail-calls it. The collision read's inclusive cost includes DLI evaluation.
  The alley reports group `placeDlis` cycles by completed unchanged, recoloured and rebuilt
  presenter calls. The template match, copy, palette pass, patch and emission each report
  inclusive cycles per call and call counts. These costs and the sprite and conversion costs
  exclude preempting interrupt work.
  The inline debug scopes identify PM source selection and HSCROL copy instructions. The
  report counts PM source changes and copied bytes from the stores in those scopes. It
  measures mean and longest elapsed cycles from `presentBuild` to the COP1LC store, including
  intervening interrupts and only counting publications whose build started in the capture.
  The ledger also records the presenter phase at each field boundary and its elapsed
  cycles in that field. The masked build runs from `presentBuild` entry to return.
  `presentCopper` starts the preemptible Copper interval. The convert
  interval runs from `presentConvert` entry to the COP1LC store or the presenter's
  return. The rest of `rt_vbi_present` is reported as present. Elapsed phase times
  include preempting interrupts. A capture can start with an unknown phase until
  an entry or return establishes it. The report groups fields without a VBI by their
  starting phase and gives the longest runs without a pass or publication.
  `python3 tests/alley_profile_check.py` checks field ownership and cycle attribution.
- **Video cadence.** The extended captures used the `alley` and `alley-fence` input and
  alignment, with 400 and 250 fields in consecutive chunks of up to 40. Read the
  Barto screenshots from the raw traces before discarding them. Each screenshot shows
  the field immediately before its trace field, so the gap from sample N to sample N+1
  belongs to ledger field N. Differences between decoded RGB images locate changes.
  For the first-bin approach, the visible cat is the dark silhouette in the
  754-by-576 capture's rectangle x=0–269, y=452–479. Count changes in its binary
  mask with green below 32, over consecutive samples and sliding 50-field windows.
  Thresholds 24 and 40 gave the same approach counts. These counts and the Copper
  publication counts are diagnostic. The 50 FPS gate requires the full displayed
  picture to match the expected picture for every PAL field.
  [Measured cadence](design.md#measured-alley-cadence) [Acceptance](open-work.md)
- **Complete pictures and original workload.** The `alley-scan-walk`,
  `alley-scan-keys` and `alley-scan-bin` scenes use the same title START
  schedule as their NTSC references. Gameplay input uses physical offsets
  from the first whole field after the play PC on both machines. The bin
  scene moves left at offset 60 and right at offset 124. The steered bin scene measures
  the cost when the cat actually reaches the bin on the slow build.

  ```sh
  make atari800
  python3 tools/alley_scanout.py reference alley-scan-walk tmp/scan-walk-ref
  make profile PROFILE_SCENES="alley-scan-walk alley-walk-in"
  python3 tools/alley_scanout.py check tmp/profile/base-alley-scan-walk.pkl.gz \
    tmp/scan-walk-ref tmp/scan-walk.csv
  python3 tools/alley_scanout.py budget tmp/profile/base-alley-scan-walk.pkl.gz \
    tmp/scan-walk-ref build/gen/cycles.csv tmp/scan-walk-budget.csv \
    --steady tmp/profile/base-alley-walk-in.pkl.gz
  ```

  Source field N must complete the reference frame at the same offset under
  O6 and publish or prove reuse by the end of N. The list must be latched in
  physical field N+1. Its screenshot is stored in the Barto record for N+2.
  The checker uses the first Copper DMA instruction at a known game list base,
  the traced COP1LC write or preceding latch for reuse, and the source field's
  deadline. It compares all four Amiga samples of each of the 336 by 240
  game pixels through the runtime's 12-bit palette at the fixed PAL aperture.
  The six guest bytes at the source field's end check pose, motion, walk-in
  state and lives. Host lockstep covers the rest of guest RAM. Missing
  observations, state or input divergence, and any pixel or latch mismatch
  fail a field. The ledger records reference and target passes and the reason
  for each failure. The report gives the longest consecutive failure and
  the fewest current pictures in a rolling 50-field window.

  The budget pairs the NTSC reference's passes with generated instruction
  costs. It prices native calls and ordinary pictures using a steady A500
  capture, so the alley's entry work does not inflate the cost of each pass.
  It charges the shared VBI and beam
  work once per required field, then adds a complete unchanged or changed
  picture's measured service even if the live trace missed it. Unchanged
  pictures are identified by equality of the complete reference raster.
  The first reference field pays for the full emissions and conversions
  observed before the first ordinary changed publication. Later emissions
  contribute to the steady changed-picture price. The A500 samples time
  full Copper emissions separately from conversion and nested IRQ work.
  The budget ledger records the cycles left in each reference field. Its
  load is a projection using measured unit costs.
- **Nearly deterministic.** The A500 model is cycle-exact and the input comes at vertical
  blanks. MEASURED (`a500_profile.py same`): two runs of the alley scene on one build gave the
  same cycles at every one of 2,144 PCs; two of the title differed at 2,317 of 4,212 PCs by 18
  cycles in 2,840,000, with 40 PCs run a different number of times, as the boot reached the
  game's entry at the 371st vertical blank in one and the 372nd in the other. A scene is
  therefore the fixed-work bench for runtime steps, and `a500_profile.py compare` gives a
  step's change by surface. The guest's work in a scene
  changes when main code gets more time, so a step is judged by the changed surface's cycles a
  call, not by the scene's total.
- **The generated code's meter** is `make feasibility`: the reference's instruction counts times
  the lowerings' static cycles, exact and layout-blind ([design](design.md), "Feasibility").
  `RUNTIME="title=tmp/profile/base-title.pkl.gz alley=tmp/profile/base-alley.pkl.gz" make
  feasibility` weighs those screens with the runtime a profile measured
  (`tools/feasibility.py --runtime`):
  - per field, every surface but main code, the guest's VBI and the waits, less the bodies of
    main code's runtime calls, and the translated VBI's static cycles. The DLIs' translated
    code and the interrupts' runtime calls are in the profile's surfaces;
  - per pass, main code's static cycles and its runtime calls, each at its entry's cost a call
    from main code in the profile (`a500_profile.py`'s `main_calls`), else at the inferred 60.
    A call from main code is a user-mode runtime frame right under generated code with no
    surface's frame beneath, so a DLI's evaluation under `rt_dli_eval_call` is not one. Its
    cost leaves out the work under it that is the frame's: the delivery's service, which runs
    in user mode under the code it interrupted, and the collision walk and the DLIs'
    evaluation, which visit each line once a frame, up to the access that needs it or at the
    VBI.

  - the alley's native VCOUNT hook (`rt_hle_pace_alley`, including `rt_clock_alley`) and the
    non-spinning setup in `rt_clock_wait` are valued per call and weighted by calls per
    completed alley pass in the capture. The model uses the reference's pass rate with
    those prices. Non-wait surfaces billed in the body of either call are removed from
    the field cost. Wait polling and frame-wide services retain their existing treatment.

  The runtime's cycles a field are fixed, so the pass rate it gives is the pass budget they
  leave over the cycles a pass.

## make test-amiga

1. `tools/link_audit_check.sh`: a clean object passes the link audit, and each of seven plants
   fails it: `__mulsi3`, `__divdi3`, `__mulsf3`, `_start` not at 0, and, compiled
   `-m68020`, `muls.l` and a scaled index.
2. `tools/runtime_entries_check.py`: the runtime's chip tables and latches, and the inline
   registers' bytes, follow `translator/chips.py`; its plants, two entries swapped, a colour
   latch, a timed latch and an inline byte moved, fail.
   `tests/ind_read_diff.py`: `rt_ind_r8` on the host 68000 core at every address from `$C000`:
   the font from guest memory, the chip page to `rt_chip_rx`, any other ROM address a stop; its
   five plants fail.
3. `make gen`'s generation, then the build, with its link audit.
4. `tools/amiga_quit.sh`: `run.sh` boots an executable headless and in warp, and `quit.txt`
   must give the expected code within 90 s (`QUIT_SECONDS`):
   - with no `AlleyCat.atr`, and with the ATR one byte changed, the build must say so in
     `out.txt` and return 20;
   - a plant whose `main` returns 5, linked from the build's runtime objects, must say `rc 5`;
   - a plant that takes the machine and runs guest code calling an entry that is not built
     (`gtia_w_grafp0`, A = `$42`) must get that stop, with A in its record, give the machine
     back and return 10;
   - the executable cut in half must fail to load (`rc 10`);
   - the build with `QUITAFTER=100` must quit from the VBI, during the boot, saying `quit:`,
     with `rc 0`;
   - on the `a1200-060` setup, the build with `QUITAFTER=2400` must quit from the title with
     `rc 0`, its report showing the DLIs' cache replaying; the control, the build with
     `codeWritten`'s cache flush taken out, must freeze there (a timeout).
5. `tools/amiga_boot.sh`: the boot check, the loading screen and the title against atari800's
   frames, and their controls ([runtime](runtime.md)).
6. `tools/amiga_play.sh`: on the `a1200-030` setup, the joystick tape (`tools/a500_tape.py`):
   the fire button on the title, then the stick right, must reach play and cat-right, run 600
   vertical blanks more and quit with `rc 0`. Its control is the build before a full keeps'
   list evaluated the DLIs due, which stops at the fire button (the list is full).
7. `tools/amiga_alley.sh`: on the `a1200-030` setup, the same tape into the alley; its frame,
   with its 25 DLIs evaluated and main code's stores into their read set kept, against
   atari800's `present-alley`, and against the real video, with four controls
   ([runtime](runtime.md), "The keeps"). The capture checks the DLI count in two consecutive
   frozen inputs. The breakpoint at VBI service entry precedes the final DLI evaluations of
   the frame that ended.
