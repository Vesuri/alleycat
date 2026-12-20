# Runtime

The hand-written runtime the translated program runs on, on the Amiga. The translator's side of
each contract is in [translator design](translator-design.md) (T4–T13), and the build is in [Amiga
build](amiga-build.md). Built so far: the ATR, the guest memory, the OS's cold start and disk
boot, SIOV, the stops, the takeover, the VBI with the OS's VBI services, SETVBV and XITVBV, the
quit, the chip registers the game writes, pacing (the guest clock, RANDOM, VCOUNT, WSYNC and
the waits), the DLIs, the presenter, the collision model, and the sound. With them the translated boot runs from the boot
record's entry to the game's entry at `$932D`, and the guest RAM there equals the reference's
(`make test-amiga`). The VBI then advances RTCLOK, so the game gets past `wait_frame`
(`$733D`) and reads RANDOM on the guest clock. The loading screen and the title, with its DLIs,
show as atari800 shows them.

## Layout

| Path | What |
|---|---|
| `src/platform/amiga/main.cpp` | the program: the ATR, the guest memory, the cold start, the takeover, the run, the report |
| `src/platform/amiga/Takeover.cpp` | taking the machine and giving it back |
| `src/platform/amiga/Input.cpp` | the joystick, the console keys and the keyboard into the input state |
| `src/platform/amiga/VbiDelivery.cpp` | the VBI delivery's C half: the quit, NMIEN, the OS's VBI, the deferred VBI's label, the sound's and the presenter's run, the DLI's handler |
| `src/platform/amiga/Display.cpp` | the presenter's chip memory, its DMA and the copper interrupt, COP1LC |
| `src/runtime/present.cpp`, `present_text.s`, `palette.h` | the presenter: the display-list walk, the conversions, the copper list |
| `src/runtime/collide.cpp` | the collision model: P0PL–P3PL and M0PL–M3PL by scanline |
| `src/runtime/sound.cpp` | the sound: POKEY's channels as Paula's voices |
| `src/platform/amiga/Audio.cpp` | the sound's chip memory, Paula's channels and the LED filter |
| `src/runtime/runtime.h` | the guest memory, the guest CPU at entry, the stop record, the services' declarations |
| `src/runtime/entries.s` | every entry the generated program references: `rt_run`, the stops, the OS entries, the chip registers' entries and their indexed and pointer paths, `rt_intena`; and the level-3 autovector, `rt_level3` |
| `src/runtime/atr.cpp`, `sha256.cpp` | the ATR through DOS and its SHA-256 check |
| `src/runtime/os.cpp` | the OS's cold start, its disk boot, SIOV |
| `src/runtime/vbi.cpp` | the OS's VBI services: the NMI dispatch of a VBI, stages 1 and 2, SETVBV, the keyboard IRQ |
| `src/runtime/chips.cpp` | the chip registers as the C services see them |
| `src/runtime/labels.cpp` | the program's labels by guest address (its dispatch table) |
| `src/runtime/clock.cpp` | guest time, VCOUNT, WSYNC, RANDOM, the pacing rows' turns and the waits (T16) |
| `src/platform/amiga/RealTime.cpp` | real time from the vertical blanks counted and the beam |
| `tools/pace_check.sh`, `tests/pace_diff.py`, `tests/pace_shim.cpp`, `tests/clock_entry_diff.py`, `tests/clock_fast_diff.py` | `make test-pace`: the rows against the loops they replace, the clock against its definitions, the clock's entries' masking, the hook's turns and RANDOM without C |
| `amiga/boot.gdb` | the boot probe |
| `tools/amiga_boot.sh`, `tools/amiga_boot_check.py` | the boot check and its controls |
| `tools/amiga_play.sh` | the play check: the joystick tape on the `a1200-030` setup |
| `tools/amiga_input.sh`, `tools/amiga_input_check.py` | `make test-input`: the keys and joystick tapes on the `a1200-030` setup with their controls, and the alley's pacing against the reference's |
| `tools/amiga_route.sh`, `tools/amiga_route_check.py` | `make test-route`: the route on the `a1200-030` setup, steered into a room, Oops!, a life lost and game over, with the speed and the pacing |
| `tools/a500_steer.py` | the route's driver: steers the cat closed loop from the game's memory to the route's goals |
| `tools/amiga_alley.sh`, `tools/amiga_alley_check.py` | the alley check: its bands from the keeps on the `a1200-030` setup against atari800's |
| `tools/os_check.sh`, `tests/os_diff.py`, `tests/os_shim.cpp` | `make test-os`: the VBI services against the ROM |
| `tools/runtime_entries_check.py` | the chip tables against `translator/chips.py` |
| `tools/a500_tape.py` | an input script on an FS-UAE setup, with the states it reaches, and a screen's frame dumped (`--present`) |
| `tools/atari_font.py` | the OS character set (O9) from the pinned atari800 tarball, into `build/font/` |
| `tools/present_check.sh`, `tests/present_diff.py`, `tests/present_shim.cpp`, `tests/access_entry_diff.py`, `tests/access_log_diff.py`, `tests/access_shim.cpp` | `make test-present`: the presenter's host model against atari800's frames, and the access log's entries and resolution |
| `tools/collide_check.sh`, `tests/collide_diff.py`, `tests/collide_shim.cpp` | `make test-collide`: the collision model against atari800's collision reads |
| `tools/sound_check.sh`, `tests/sound_diff.py`, `tests/sound_stream_diff.py`, `tests/sound_shim.cpp`, `tests/sound_divider.c`, `tests/pokey_oracle.c`, `tests/audc_entry_diff.py` | `make test-sound`: the sound against atari800's sound engine, and the AUDC entries |
| `tools/copper_decode.py` | a frame from a copper list and its bitplanes, as the display shows it |
| `tools/amiga_present_check.py` | the A500's presented frames against atari800's |

## The program

1. **The ATR.** `main` opens `dos.library` and reads `AlleyCat.atr` from the current directory
   (from Workbench, the tool's drawer: [release](release.md), "The Workbench start"), before
   it takes the machine (O8). Its SHA-256 must be the pinned one: the Makefile compiles
   the digest in from `manifest/originals.sha256`, and only the digest is in the executable.
   A missing file or another disk is refused with a message and return code 20.
2. **The guest memory.** 64 KB from `AllocMem` (`rt_guest`), addressed by generated code as
   `d16(a6)` with `a6 = rt_guest + $8000` (T5).
3. **The cold start** builds what the boot record's code finds, and gives its entry (below).
4. **The takeover**, then `rt_run` from the boot record's run address, looked up in the
   program's dispatch table.
5. Guest code leaves only through a stop. `main` then gives the machine back and prints the
   stop, the guest registers and the vertical blanks counted. The return code is 0 after a
   quit and 10 after any other stop.

**Quitting.** The left mouse button quits: the VBI sees it and stops guest code (below). The
argument `QUITAFTER=n` quits at the n-th vertical blank instead, for the checks; `amiga/run.sh`
passes `ALLEYCAT_ARGS` as the arguments. `REPORT=file` writes the output to that file, and
`VERIFY=file` only checks that file against the pinned disk (0 or 20). From Workbench the
arguments are the icon's tool types, and a refusal or a stop shows in a requester ([release](release.md)).

## Running guest code

`rt_run(label)` saves the C registers and enters `label` with `rt_cpu`'s A, X, Y, S and P in the
translator's places (T4, T6, T7): A, X and Y in `d0`–`d2` (X and Y zero-extended), S as `a4 =
rt_guest + $0101 + S`, C in X, N in `d3`, Z as `d4` (0 when Z is set), V, D and I in `G_V`,
`G_D` and `G_I`. It also sets `rt_native_top`, where the boot-to-game handoff puts `a7` (T10).

**The stops.** Every way out of guest code is a named stop. Each one saves `d0`–`a6` into
`rt_stop`, records its kind, and returns from `rt_run` with `a7` as `rt_run` saved it:

| Kind | From |
|---|---|
| stop site, dispatch, stack-page store, code write, BRK | the generated program's `rt_stop_*` (T10–T14), with the guest address in `d7` |
| not built yet | an entry whose service or chip model does not exist yet: its name and the 68000 address of the call |
| no chip register | an indexed or pointer access to a chip-page address without a register in that direction, or a ROM access (T8) |
| a service stopped | `rt_stop_service`, from C: a request the service does not implement; or the VBI service, the same way |
| quit | the VBI: the left mouse button, or `QUITAFTER` |
| the entry returned | a native `rts` out of the entry label, which no guest code makes |

The report gives a call's address as `.text+$offset`, which is its address in
`amiga/out/AlleyCat.elf`. For a stop from the VBI it gives the instruction the VBI interrupted. `make test-amiga`'s stop plant runs this path on the target: guest code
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
- **The OS character set** is AltirraOS's, at `$E000` (O9): `tools/atari_font.py` takes it
  from the pinned atari800 tarball into `build/font/font.cpp` at build time. The presenter shows
  it at CHBASE `$E0`, and the game copies glyphs from it.
- **The registers at the entry** are the reference's: A `$07`, X `$F9`, Y `$FF`, S `$FB`, P
  `$30`. They were the same with the variant disk.
- **NMIEN** is `$40`, the VBI only. DERIVED: RTCLOK advances through the boot on the reference,
  and no DLI runs before the game sets NMIEN.

From there the VBI moves RTCLOK, ATRACT and CDTMV1 on, as on the reference, but not in step
with it: both stay inside the named OS ranges of the [runtime image](runtime-image.md).

## SIO

`os_siov` (`entries.s`) arrives as the guest's `JSR $E459`. It calls `rt_os_siov` (`os.cpp`),
pulls the return address the JSR pushed and returns natively, with Y = DSTATS and N and Z from
it. A and X are kept. C and V are not passed: they are dead after the boot's only call site (T6).
The VBI is masked during the C call, since C code need not keep `a4`, the guest's S, which the
delivery reads. A masked VBI waits and runs after it.

`rt_os_siov` serves a disk read from the ATR:

- **The request** must be a 128-byte read from D1: (DDEVIC + DUNIT − 1 = `$31`, DCOMND `$52`,
  DSTATS `$40`). Anything else, a buffer that meets the stack page (T10: the guest's return
  addresses are guarded at the stores), or a sector the disk does not have, is a loud stop.
  MEASURED: the boot reads nothing else ([runtime image](runtime-image.md)).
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
entry keeps the registers other than `d6`, `d7`, `a0` and `a1`. A store into PM memory calls
`rt_pm_store` first, which logs it (T9; below, "The access log" and "Collisions").

- **The indexed path** decodes the page's register mask and jumps to the same entry as a
  constant address. The tables follow `chips.py` (`tools/runtime_entries_check.py`).
- **Writes that hold a value** latch it in `rt_chip_latch`: GTIA `$00–$1F`, POKEY `$20–$2F`,
  PIA `$30–$33`, ANTIC `$40–$4F`. These are every write the game makes (`make survey`) but
  WSYNC, NMIEN and HITCLR, and the boot's PMBASE, GRACTL and SKCTL (RANDOM reads SKCTL's and
  AUDCTL's latch). The presenter, the sound and
  the serial and keyboard model will read the latch. `tools/runtime_entries_check.py` holds each
  latch's index against the register's address in `chips.py`.
- **HPOS and SIZE** (`$00–$0C`) latch and are recorded for the presenter (`PMLATCH`,
  `rt_present_pm`): main code's write at its guest time's scanline and cycle in the NTSC frame,
  and the deferred VBI's into the frame's top if a DLI took it already (else the latch is taken
  at the delivery's end). A DLI handler's goes through its timed entry (below).
- **AUDC** (`$21`, `$23`, `$25`, `$27`) latches; main code's write into or out of volume-only
  (bit 4 of the value or of the latch) is also recorded for the sound (`AUDCLATCH`,
  `rt_sound_audc`, O16) at a5's guest time, the latch and the record with the VBI masked. A
  handler's write latches, and into or out of volume-only sets `g_soundVo`, which sends the
  frame to the sound's check.
- **A DLI's writes** of the registers the presenter reads go to their timed entries
  (`<entry>_t`, `TLATCH`, T16 point 8), which latch as the untimed one and record the write as
  a step of the DLI at the handler's count, `a5 − d6 − rt_dli_a5`, the end of its 4 cycles
  (`rt_present_dli_w`). `antic_w_wsync_t` records WSYNC. An indexed store goes to
  `rt_chip_wx_t`, which runs the register's entry and then records it, 5 cycles
  (`rt_present_dli_wx`); one the presenter does not read stops, POKEY's sound passes. A chip
  store through a pointer in a DLI stops. Main code's time is a5's, its
  block's end: DERIVED by `tools/pm_write_lag.py`, at most 40 counted cycles after any HPOS or
  SIZE store, 97 machine cycles at the largest K, under one scanline.
- **NMIEN** latches too, and the VBI's and the DLIs' gates read it.
- **HITCLR and the collision reads** (P0PL–P3PL, M0PL–M3PL) go to the collision model at their
  guest time (below, "Collisions").
- **CONSOL** reads the console keys (below, "Input"). Outside DLI code the generated program
  reads `rt_in_consol` and writes CONSOL's latch byte, `rt_latch_consol`, itself (T8, "Inline
  registers"); `tools/runtime_entries_check.py` holds them to the entries' bytes. **ALLPOT** reads `$FF`, MEASURED in the
  game on every tape (read once through a drawing routine's pointer).
- **RANDOM, VCOUNT and WSYNC** read and move the guest clock (below, "Pacing").
- **A read through a pointer** at `$E000–$E3FF` reads the OS character set from guest memory
  (T8, O9); `rt_ind_r8` stops on any other ROM address. `tests/ind_read_diff.py` (`make
  test-amiga`) runs the entry on the host 68000 core at every address from `$C000`, with five
  plants.
- **Every other entry is a loud stop**, named "not built yet". The game never reads the
  playfield collision registers (M0PF–P3PF). Only the OS reads the other read registers (the controllers, the keyboard, IRQST, NMIST), and the
  game never writes GRAFP0–3, GRAFM, VDELAY, the serial port's registers or PIA.
- **The C services** (`chips.cpp`) write through the same latch. PORTA, TRIG0, KBCODE, SKSTAT
  and IRQST read the input state (below, "Input"); a write of IRQEN with bit 6 clear ends the
  keyboard's request. The other reads give a machine with nothing else plugged in: POT0–7
  `$E4`, TRIG1–3 1, PORTB `$FF`, the light pen 0 and NMIST `$5F`. MEASURED on the reference at
  game-entry, through the shadows the VBI copies them to; NMIST at every VBI on the tapes. A
  read without a value stops.
- **A pointer access** in the chip page goes to the indexed path. Any other is a stop: a ROM
  read through a pointer, and a store into ROM.
- **`rt_intena`** is the Amiga's INTENA (`$DFF09A`), an absolute symbol, for T13's masked
  shifts.

## Pacing

T16 and O10 ([translator design](translator-design.md), [design](design.md)): main code runs at
the original's NTSC cycle time, an NTSC frame each displayed frame (50 Hz on PAL, 60 Hz on NTSC:
O6), and the runtime waits at the delay loops. `clock.cpp` holds the
policy; `entries.s` the entries; `RealTime.cpp` the Amiga's time.

- **Guest time** is NTSC machine cycles, a 32-bit count and a 16-bit fraction: `g_guest + (a5 −
  d6) × K`. `a5` counts translated main code's 6502 cycles (the translator's leas), `d6` is
  what the access's block counts after the access, and K the current screen's machine cycles
  per counted cycle, × 65,536 (MEASURED by `make feasibility`: alley 158,196, rooms 142,513,
  title 109,220, fishbowl 167,947, other 120,448). The products are exact, in 16 × 16
  multiplies. For a counted offset that fits a word, the fractional product includes
  the origin's fraction before its upper word is added to the whole cycles.
  With an integer multiplier of two the whole-cycle product is an addition.
- **Folds** move `a5`'s count into `g_guest` and zero `a5`: at every VBI (`rt_level3`, with the
  current K, `a3` lowered by the count) and at every wait (with the row's K, which becomes the
  current one). The clock's entries mask the VBI while they read `a5` and `g_guest` in main code;
  in a handler they leave INTENA as it is (`make test-pace`, below).
- **Real time** is the vertical blanks counted since the takeover × one NTSC frame (29,868
  machine cycles: O6 runs an NTSC frame each displayed frame), plus the beam's position, a
  colour clock 29,868 / 71,051 of a cycle on PAL (313 lines of 227) and 29,868 / 59,833 on NTSC
  (263 lines of 227 and every other line's one more), rounded down, so the frame's last stays
  short of the next. A VERTB pending but not yet counted counts once the beam is in the new
  frame's first half. `realNow` uses a line-start table for each standard and 16-bit products
  for the whole-frame count and horizontal beam position. The standard is graphics.library's
  (`DisplayFlags`) at the takeover,
  which sets real time's frame, the presenter's top line and the sound's periods by it; the
  report's `display` line gives it.
- **VCOUNT**: the guest time's line in its NTSC frame (29,868 cycles, lines of 114), halved.
  VCOUNT, timed writes and collisions reuse the most recently found frame boundary.
  A timestamp in the following frame advances the boundary by one frame. Other misses
  compute the phase from the whole timestamp. A word multiply and shift give the exact
  line. [Timing contract](translator-design.md#t16-pacing-and-the-timing-surfaces-decided)
- **WSYNC**: guest time moves to the next line's start.
- **RANDOM**: POKEY's 17-bit polynomial at the guest time, atari800's table and read
  ([donor changes](donor-changes.md)); `$FF` with SKCTL's low bits clear; AUDCTL's poly9 is a
  loud stop. In the deferred VBI and in a DLI, the time is the delivery's guest time plus the
  real time since. VCOUNT there is a loud stop. WSYNC in the deferred VBI (the love screen's,
  `$4143`) moves nothing, as the handler's time is not guest time; a DLI's WSYNC is a step for
  the presenter ("The DLIs").
- **`a5` in a DLI** counts the handler's cycles from the interrupted value, for its timed
  writes; the delivery restores it, so guest time does not see them (K counts the NTSC
  interrupts' share).
- **The rows** (`translator/hle.py`): `rt_hle_pace_alley` runs the alley delay loop's turns
  that do not read `$41` natively and leaves the turn that does to the translated code;
  `rt_hle_pace_room` the rooms' DEX/BPL loop, `rt_hle_pace_fishbowl` the fishbowl's DEX/BNE
  loop. The waits `rt_hle_wait_alley`, `_room`, `_title` and `_fishbowl` are cold calls from the
  hooks, taken when `a5` reaches `a3`. At the title's hook `rt_hle_skip_title` runs first: when
  the coming pass is idle it runs k passes at once, k at most the attract counter and at most
  the passes that fit in `a3` − `a5`, the guest time real time had reached at the last wait
  ([translator design](translator-design.md) T16), so that idle polling costs main code
  nothing and the skip never runs ahead of real time.
- **The alley delay** uses the guest clock's 16.16 stride to find the first turn in
  VCOUNT `$41`'s interval or the last turn of the pass. Once a call has left the frame of its
  read (`rt_alley_frame`, [timing contract](translator-design.md#t16-pacing-and-the-timing-surfaces-decided)),
  the entry finds them from `a5` without C until the window passes or guest time is set anew;
  RANDOM in main code reads the polynomial at its guest time without C too. It keeps the clock's fractional
  precision and wrap and leaves the translated turn, including any `$66BA` call, at the
  same guest time. The regular stride takes its advances from an exact table. MEASURED at
  play+60 on the PAL A500, 20-turn `rt_clock_alley` calls with no `$41` hit took 2,367 and
  1,444 inclusive cycles each (24 parent and 23 current calls). In the keys capture comparable
  calls cost 2,358 and 1,456 cycles (224 and 173 calls). [Timing contract](translator-design.md#t16-pacing-and-the-timing-surfaces-decided)
- **The wait** folds and samples real time once. Behind by more than one NTSC frame, the lag
  past one frame is dropped (O10), and `a3` becomes the lag / K, the count at which guest time
  can next be ahead. Guest time ahead of real time spins until real time reaches it. The wait
  entry calls `rt_clock_spin` with the VBI masked, and the VBI is enabled
  between them, where the registers are the guest's (`a5` 0, `a3` the limit, A and X, C in X).
  An interrupt inside C code would take C's `a3` and `a5` for the guest's, fold a pointer into
  guest time and lower C's `a3` (MEASURED: the title's first spin did, before the loop).
- **The wait** also hands the presenter PM memory as the pass left it ("The presenter").
- **Unpaced screens.** Where no wait has run for 4 VBIs, the VBI sets guest time to real time;
  the first wait of a paced screen does the same. Without this, the screens without a row,
  which wait on RTCLOK at the 68000's speed, ran guest time 3.5 times ahead of real time on the
  boot (MEASURED, before the rule).
- **The report** prints guest and real time, the waits, spins and dropped cycles per row, the
  `$66BA` calls, the real time at the last wait and whether a row waited in the last 4 VBIs,
  the unpaced VBIs and the RANDOM, VCOUNT and WSYNC counts.

`tools/a500_profile.py compare` prices the main-code calls separately from the collision walk
and other work billed per field. MEASURED in the PAL A500 keys-to-pause captures, before and
after the phase and lowering changes:

| Entry | Calls per completed pass before | Cycles per call before | Calls per completed pass after | Cycles per call after |
|---|---:|---:|---:|---:|
| Alley VCOUNT hook | 1.02 | 2,651 | 1.02 | 1,757 |
| Wait setup | 0.14 | 6,341 | 0.13 | 6,738 |
| Keep | 2.74 | 608 | 2.09 | 1,164 |
| PM store | 1.18 | 1,465 | 1.42 | 1,478 |
| RANDOM | 0.30 | 1,457 | 0.32 | 1,470 |
| HPOSP0 | 0.10 | 2,029 | 0.10 | 1,774 |
| HPOSP1 | 0.10 | 2,027 | 0.10 | 1,749 |
| P0PL | 0.59 | 2,239 | 0.54 | 2,002 |
| P1PL | 0.59 | 2,257 | 0.54 | 2,048 |
| HITCLR | 0.30 | 1,946 | 0.27 | 1,678 |

The 20-field play+60 capture went from 25 to 23 passes, 16 to 17 VBIs served, 7 to 8 dropped
presentations and 7 to 6 late publications. The keys capture went from 228 passes in 230 fields
to 176 in 240, with 27 and 18 fields without a VBI, 103 and 122 dropped presentations and 68 and
77 late publications. In the 40-field fence captures both builds ran 30 passes, with 35 and
23 VBIs served, 18 and 14 drops and 10 and 8 late publications. The windows had different
display and collision work. [Profile scenes](amiga-build.md#profiles) [Budget](design.md#feasibility)
- **The rates** (T16 point 7), the report's `rate` line: per row, sums over stretches of
  consecutive waits of that row with no other row's wait and no unpaced VBI between: the real
  time from the previous wait's start (its spin included), the guest time from the previous
  wait's end, and the passes (`rt_passes`: the alley's at a pass's last turn in
  `rt_clock_alley`, the rooms' and the fishbowl's in `rt_hle_pace_room` and
  `rt_hle_pace_fishbowl`; the title's are not counted); and the
  alley's `$66BA` calls. Passes a second are passes over real time; `$66BA` calls an alley frame
  are calls over the real time's NTSC frames.

MEASURED by `make profile`, 100 A500 fields from title+120 before and after the clock changes.
`realNow` took 1,618.5 and 677.6 inclusive 68000 cycles a call. The wait sampled it 166 times
in 132 calls before, and once per call in 275 calls after. Out-of-line `timeScale` calls fell
from 1,405 to 100 after the beam calculation and the interrupt-handler RANDOM path stopped
calling it. The VBI's fold alone called it 100 times in each window, at 362.7 and 342.1 cycles
a call. The title made 145 and 205 attract steps, presented 77 and 86 frames, and dropped 23
and 14.

`make test-pace` (`tools/pace_check.sh`):

1. `clock.cpp` built for the host with `tests/pace_shim.cpp`, which fakes real time.
2. The boot tape to its play state, for the alley's RAM.
3. `tests/pace_diff.py`: the program with the rows and without them, assembled with
   `entries.s`'s pacing entries, on the host 68000 core, the host `clock.cpp` behind the clock's
   entries on both sides:
   - `pace_alley` from `$55FB` to `$560F` over X and the clock at random, half of the cases
     shortly before VCOUNT `$41`: the `$66BA` calls with their X and clock, A, X, the clock, S
     and memory must be equal;
   - the delay search against a separate turn-by-turn VCOUNT oracle over fractional
     boundaries, frame and counter wrap, and strides inside and outside the fast path.
     The oracle also checks the last-turn and hit counters, with rounding and wrap plants;
   - `pace_room` for every A: A, X and the clock;
   - `pace_fishbowl` for every X: A, X and the clock;
   - the three hooks to the next leader, due and not due; the wait entries: the registers and
     the X bit kept, `a5` 0, `a3` the limit, and between the spin's calls the guest's A, X,
     `a3`, `a5` and C;
   - the flags live at the exits are compared too, and MEASURED none are;
   - the clock's functions against Python: the time scale exactly (half its random counts below
     2^17, plus signed 32-bit and 16-bit limb boundaries), VCOUNT, RANDOM against the
     polynomial's bit recurrence (s[n+17] = s[n] ⊕ s[n+5], from all ones), WSYNC, the wait's
     spin, drop, limit and real-time sample count, the unpaced rule and the fold's end before
     it (`g_vbiFold`), the deferred VBI, an HPOS or SIZE write (`rt_present_pm`): main code's at
     the guest time's scanline and cycle, a handler's to the presenter's handler path, and an AUDC write
     (`rt_sound_audc`): main code's to the sound at its guest time with its channel and value,
     a handler's to nothing.
4. The plants, each of which must fail: eight in the runtime's text and the rows (the room's
   bound, the alley's X, the wait's X bit, the spin's A and X, the room's pass count, a turn's
   cycles, the fishbowl's 256 turns for X 0 and its pass count), and 27 in `clock.cpp`.
5. `tests/clock_entry_diff.py`: `entries.s`'s clock entries (the CLOCK macro: VCOUNT, RANDOM,
   WSYNC) on the host 68000 core, the C functions stubbed: the call gets `a5` and `d6.w`, d7's
   low byte its value, the other registers and the stack kept; in main code INTENA `$4000`
   during the call and `$C000` after; in a handler (`g_inVbi` or `g_inDli`) INTENA never
   written. A DLI evaluated as a band generator runs under the main-code access's mask, and the
   entries' unmask let a VBI in there (MEASURED on the a1200-030 setup in the fishbowl: `$8BEF`
   reads RANDOM, and a VBI swapped the frame under the next DLI's handler; the presenter stopped
   on its steps). Five plants: the handler test, the unmask, the mask, `g_inDli` left out, the
   value.
6. `tests/irq_entry_diff.py`: `rt_level12` and the head of `rt_level3` on the host 68000 core,
   the custom chips' registers as memory and INTENA with its set/clear writes ("Takeover",
   below). `rt_level12` starts as exec's RTE leaves it, with VERTB and COPER owed or not, and a
   VBI comes at an instruction boundary drawn at random where the mask lets it in, and is owed:
   back to user mode nothing stays owed and every owed enable is on; back to an interrupt the
   owed bits and INTENA are kept. `rt_level3` with INTENAR's master enable clear returns at once
   and writes nothing; with it set, COPER goes to the DLI's path, VERTB to the VBI's, anything
   else is dropped as the blitter's. Two plants: the mask raised after the owed test, the master
   enable's test left out.
7. `tests/clock_fast_diff.py`: the alley hook's turns from `rt_alley_frame` and RANDOM without
   C, cut from `entries.s` and run on the host 68000 core with their data, the host `clock.cpp`
   behind their C calls and the frame it fills copied back: sequences of reads from a guest
   time at random, as main code makes them, with VBI folds (paced and not), WSYNCs, waits (of
   the alley's row and others') and now and then a read before the last, each against definitions computed in the test (the first turn
   at VCOUNT `$41` or the last turn's VCOUNT at full precision; the polynomial's bit
   recurrence at the read's whole cycle): VCOUNT, X, `a5`, the pass and `$66BA` counts, RANDOM
   and its count, INTENA, the kept registers. Every kind of read must occur without C. Nine
   plants in `entries.s` (the turns' rounding, VCOUNT's reciprocal, `r0`, the next frame, the
   frame's start, the pass count, RANDOM's carry, fold and reset) and eight in `clock.cpp` (the
   fill's `c0`, its next window, the wrap, the fold's move, the frame made again at an unpaced
   VBI and at a wait that sets guest time anew, the drop at WSYNC).

MEASURED: 400 alley cases with 226 `$66BA` calls (137 cases call it), 256 room cases, 256 fishbowl
cases, 64 hook and 64 wait-entry cases, 3,200 each of the scale and RANDOM/VCOUNT cases, 400 WSYNC,
400 HPOS and SIZE write and 400 wait cases, 400 cases of each interrupt entry (38 with a VBI in
`rt_level12`, 221 with the master enable clear): no mismatch, and every plant failing. On the A500
the title is paced by its row (the boot check, below).

## The VBI

**The delivery** (T13). `rt_level3` (`entries.s`) owns the level-3 autovector while the machine
is taken. At VERTB it clears the request and counts the vertical blank. While guest code runs
(`rt_vbi_on`, set by `rt_run` just before the entry and cleared first thing on every stop's
way out), it also:

1. saves every register, and G_V, G_D and G_I. The exception frame keeps the SR, so the
   interrupted X (the carry), N and Z come back with `rte`;
2. calls `rt_vbi_service` (`VbiDelivery.cpp`) with the interrupted A, X, Y, D and I. It checks
   the quit first; then the collision model walks the rest of the frame that ended
   (`collideFrame`, below, "Collisions"); then, if NMIEN bit 6 is set, it runs the OS's VBI
   (`osVbi`);
3. if the OS's VBI names a deferred VBI, runs its label, found in the program's dispatch table:
   - with the registers and flags the ROM leaves at `JMP (VVBLKD)`, `a6` the guest, and `a4`
     6 bytes below the interrupted S, for the 6502's frame and the dispatch's A, X and Y. Those
     6 bytes are not written (T13);
   - the handler returns natively, from its RTI or through `os_xitvbv`;
4. records the registers the next frame starts with, and presents the frame that ended (below,
   "The presenter");
5. restores everything, as the RTI's P and XITVBV's pulls would, and returns to the interrupted
   instruction.

**Nesting** (T13). The OS's VBI runs at IPL 3. The deferred VBI and the presenter run at IPL 2,
so a DLI's copper interrupt preempts them, as the Atari's NMIs preempt the VBI. In the
presenter, which holds no guest register, the DLI takes the registers the VBI saved. VERTB is
masked in the deferred VBI and the presenter's walk and sprite preparation. It is enabled
during Copper generation and conversion. A preempting VBI runs the OS's VBI and the deferred
VBI with the saved registers, drops the frame it ends (`presentRestart`), and returns to the
presenter (`rt_vbi_nested`). The report's
`late` counts these VBIs. A VBI or a DLI that comes in one of exec's level-1 or level-2 handlers
holds none of the guest's registers. It is owed: its enable goes off with the request kept, and
on the handler's return to guest code the wrapper turns it on again (below, "Takeover"). MEASURED:
before the wrappers, a VBI in exec's level-2 handler folded the ROM's `a5` (`$FBCC30`) as a cycle count
into guest time at the 20th vertical blank.

**The DLIs** (T17, `dlieval.cpp`). A DLI whose VDSLST handler the translator lists in
`dli_eval_table` runs as its band generator, outside any interrupt: the presenter's copper list
requests no copper interrupt for it (`g_presentDliIrq`). The frame's DLIs are those of the copper
list the copper runs (`dliEvalBegin`, at the VBI); each is evaluated, in order, when the frame
needs it: before a collision access at or after its scanline (`g_collideBefore`), before main
code's NMIEN write that changes bit 7 (`antic_w_nmien`), and at the VBI for the rest. The DLIs
evaluated read memory as of their own scanline, by the keeps (below), and the mode lines
convert from their screen bytes as of their fetch, so that a line's HSCROL and its bytes come
from one instant. MEASURED before the screen keeps, on a recording of the a1200-030 setup: the
clotheslines jumped 32 pixels for one frame at an HSCROL wrap, when the cat's PM stores
(`rt_pm_store`, its scanline's DLIs evaluated) came before the pass's table write (`STA $9827,X`
at `$672D`) and its bytes' shift. A DLI runs
only if NMIEN enables DLIs when it is evaluated, with VDSLST's handler then; a VDSLST that is no
translated handler stops. `rt_dli_eval_call` runs the handler with constants: A, X and Y 0, N
set, V, D and C clear, Z set, I set, `a4` 3 bytes below main code's S as last seen
(`rt_main_a4`: at the VBI and at main code's collision and PM accesses),
`a5` 0 for its timed writes' count (T16 point 8), and `a2` the access log or the next step slot
in the frame input. Around it, the frame's
registers are taken if not yet (`rt_present_top`), the registers changed outside DLIs since the
last become the DLI's jumps (`presentDliBegin`), and the DLI's steps are closed
(`rt_present_dli`). RANDOM in a handler is on the guest clock; VCOUNT, and WSYNC other than by
its timed entry, are loud stops.

**The Copper generators** (T17 point 6). Each of the seven cacheable handlers has a second
lowering in `dli_poke_table`. On the direct display path, handlers whose proof rules out
collision-register writes use it when the frame input has room. Each timed store latches
the byte, except for WSYNC, and writes one step slot through `a2`. The first word holds its
end cycle with bit 15 set, the third byte is its value, and the fourth is its register with
bit 7 set for indexed stores. Placement expands the time between stores only when a DLI's
timing changes. The guard on a dynamic indexed read uses the same kept bytes as the access
log, so both lowerings use the same read instant. Sound and RANDOM use their runtime entries.
The collision walk can read HPOS and SIZE from either step format, including on overflow of
the notes. `runPokes` checks for register jumps at the first DLI, runs the following due DLIs
with their own keeps while NMIEN and VDSLST still select the same handler and the records fit,
and copies the jump registers from the last handler's latch. The A500 uses batched replay for
handlers that write collision registers. Machines with fast memory use replay and the ordinary
recorder.

**The keeps** (T17 point 4, `keep.cpp`). The translator's tables `keep_read_ranges` (the
DLIs' read set) and `keep_screen_ranges` (the screen) mark a bitmap, `rt_keep_map`, at
`keepInit`, which stops if the two meet. Before each main-code store that may reach them the
program calls entries.s's `rt_keep` with the byte's host address in `a1`; it keeps every
register and the CCR, and logs the store only for a byte whose bit the map has (below, "The
access log"). The log's resolution makes the keep at the store's position (`keepLogged`). There,
a screen byte that no unkept mode line shows (`presentScreenShown`, from a
list of the walk's mode lines rebuilt when the walk changes) is marked done without the guest
clock; `keepReads` tests the map and a bitmap of the read set's 256-byte pages. A store into
the read set after the frame's first DLI start, the byte's first since the latest DLI start (the
starts from the display list the copper starts at the VBI), keeps its old byte and its frame
position (`keepPos`: the scanline from the VBI's line 248, times 128, plus the cycle, never
earlier than the frame's last keep's), in a list of up to 256; a DLI reads the byte its first
later store replaced, so the other stores need none. A DLI already evaluated (an access's,
`dliEvalTo`) needs no keep: a store after only those keeps nothing, and each evaluation drops
the kept bytes whose stores came before the next DLI's start (`keepEvaluated`, called only when
`dliEvalTo` evaluated a DLI: MEASURED on the A500 setup, `tools/a500_tape.py` to the title with
no input, the title at the 554th vertical blank, against the 553rd before the drop and the 578th
with a call at every `dliEvalTo`). A full list
evaluates the DLIs before the store's position, after which it needs no keep (MEASURED on the
`a1200-030` setup: the title's fire button stores more than 256 read-set bytes after the first
DLI's start, `tools/amiga_play.sh`'s control). The position is never earlier than the frame's last
keep's (`keepStore` gives it back), so a store whose guest clock is already in the next frame
before the VBI comes evaluates every DLI of the frame (MEASURED on the `a1200-030` setup: the title
again after game over, on `tools/atari800/random_tape.py 109 3000` in FS-UAE's deterministic
mode, kept 256 bytes up to line 247 and then stored at line 61; evaluated only up to line 61, the
list stayed full and the program stopped). A screen byte keeps the bytes of each
mode line that shows it and that ANTIC has fetched (its first scanline's cycle 28 reached),
before the store (`presentScreenStore`); when no unfetched line shows it, its bit leaves the map
until the frame's end (`keepDone`). Before the DLI of scanline L runs, `keepSwapTo` puts back the
old bytes of the stores after L's start, the latest first; after the evaluation `keepSwapOut`
returns memory as main code left it, a handler's own store to such a byte becoming the byte its
first later store replaced. The loop of replays (`rt_dli_run`) runs with memory as of the next
DLI's start, up to the access or the first kept store after that start, whichever is earlier
(`keepAfter`). The VBI ends the frame's keeps (`keepFrame`), and marks the screen
bytes done in the frame again. A keep in an interrupt handler, a store while kept bytes are
back, a list still full after the DLIs before the store's position, and a frame's DLIs out of order are
loud stops (a keep in a handler from `rt_keep_store`, which the entry calls there). The keeps' data take 9.6 KB: the map (8 KB, which the A500
setup's 512 KB of slow memory left room for, where a second map and a done list did not: the
sound's chip memory then did not fit), the list and the page bitmaps. MEASURED on the A500 setup
(`tools/amiga_boot.sh` with `BOOT_QUITAFTER=900`): the boot probe's title frame at the 594th
vertical blank, against the 517th before the keeps; with every screen store's clock read and
the replay loop stopped at any later keep, the 740th. The report's `keeps` line counts the keeps
resolved, the read-set bytes kept, the bytes put back and the mode lines kept.

**The access log** (T17 point 4, `accesses.cpp`). `rt_keep`, for a byte whose bit the map has,
and `rt_pm_store`, for a byte of `$A300–$A7FF`, append the store to one log instead of calling
C. An entry takes 8 bytes: `a5`, the guest address, the byte the store replaces and the kind.
The VBI is masked around the append, as the VBI's fold resolves the log and moves `a5`. The
log holds 256 entries and is resolved at once when full (`rt_access_full`). The entry unmasks the VBI before it returns, so a
VBI can land between the append and the store. Its resolution keeps the last entry in the log,
first and with its `a5` at the new frame's start, while memory still holds that entry's byte
before (the hold): its store has not landed, and a call made now would leave the DLIs' records
and marks as of the old byte, which no later store would mark again. The byte before is
re-read after the other calls, as the store replaces what they leave; main code's next
resolution makes the held entry's call. The report counts the holds. In a handler
(`g_inVbi` or `g_inDli`, tested as one word) the entries call C, which stops. The log is
resolved before anything that reads what the stores' calls leave or that moves `a5`'s counts:

- the VBI's fold (`rt_clock_vbi`), a pacing wait and WSYNC;
- the collision reads and HITCLR;
- main code's HPOS, SIZE and colour writes;
- NMIEN (`rt_dli_nmien`) and SIOV.

The resolution undoes the log, the latest store first, and finds each entry's scanline and
cycle from its `a5` as `clockLine` does (`accessLines`). Then, in order, it makes each store's
call (`keepLogged`, or `collideStore` for a PM store) and the store again, so each call finds
memory as of its store. A PM store needs no DLI evaluated, as no handler stores into PM memory.
MEASURED (`make profile`, `alley-walk-centre`, against the parent 950fda6's figures in the
plan): a keep's call takes 240 cycles and a PM store's 332, against 1,062 and 1,094. The
resolution costs about 400 cycles a store in the calls that make it, so the walk-in's demand a
field stays the same within its variance (449,465 cycles against 452,999). The report's
`accesses` line counts the entries resolved and the resolutions.

The alley on the `a1200-030` setup (`tools/amiga_alley.sh`, in `make test-amiga`) runs in
FS-UAE's deterministic mode. After the joystick tape reaches play and cat-right and releases
the stick, `tools/a500_tape.py --present` looks for a VBI with no conversions, all 25 DLIs
evaluated in each of two consecutive VBI intervals and a read-set byte kept in the frame shown.
It dumps the guest memory, the frame on show and the keeps' work in that frame. At the next
vertical sync, a parked stop where the hardware takes COP1LC, it dumps the list on show and one
field's profile (its screenshot). `tools/amiga_alley_check.py` compares the frame with atari800's
`present-alley` (frame 1560 of the tape) over frame x 24–359, on the pixels its frames
1550–1580 agree on, less players and missiles and the byte columns whose screen bytes or glyph
rows differ in the two memories (an HSCROL line's fetched byte k at any of the columns HSCROL
can move it to: characters k − 4 to k − 1 and 6 pixels more); it requires the DLIs on atari800's lines, at least one read-set byte
kept in the frame, and the profiled field's list equal to the real video. Controls: the frame
a pixel left, each band a line late, a DLI line dropped, the sprites a pixel right. MEASURED:
58,750 pixels compared (72.9% of the window), none different. The frame kept eight read-set
bytes and put nine back for DLIs. The real video matched all 322,560 screenshot pixels.

**The cache** (T17 point 5). A cacheable handler's code logs each operand access through `a2`
(6 bytes: the host address, the byte, read or store). A store to a POKEY sound register logs
a store to its latch byte, and one of RANDOM's value its form: the kind (alone, AND, ORA,
EOR) and the operand's byte. Each DLI of the frame, by its index, keeps
its handler's last run: the log (up to 32 entries) and the steps it appended (up to 48), with
PresentInput.at after them, the registers the writes leave, the noted steps' indexes, and the
entry's replay as 68000 code (`dlicode.cpp`). The code checks the read bytes and step capacity,
then appends the timed steps, loads each final register byte once for the latch and the input's
registers, sets PresentInput.at and makes the logged stores. A RANDOM store calls
`rt_dli_random` and combines the returned byte with the operand by its logged kind. The code
also appends the collision indexes when they fit. A run leaves the code
for later (`dliCodeLater`: a jump to entries.s's `rt_dli_code`, which compares the reads from
the entry's own and, when they find their bytes, has `rt_dli_encode` write the code and runs
it), so that a DLI whose reads change at every frame pays no code. After each of the two writes,
`codeWritten` (Takeover.cpp) pushes the data cache and clears the instruction cache over the
written bytes on a 68020 or later, whose caches would otherwise run stale bytes: on a 68060, with
its copy-back data cache, the title froze at its first replays. A DLI whose handler matches
the entry's replays it (entries.s's REPLAY, in `rt_dli_replay` and
`rt_dli_run`): the code returns at the first read that does not find its byte, or steps that do
not fit, with nothing changed. If the collision indexes would overflow, REPLAY appends the
prefix that fits and sets the overflow flag so the walk can use the full steps. At a replay
miss the DLI runs and its log and steps replace the entry. A run whose steps do not fit
leaves no entry. The 32 entries occupy 69,952 bytes. The DLIs due at an access replay in one
loop in entries.s
(`rt_dli_run`, before `dliEvalTo`'s own): it checks once, at the first due DLI, what no replay
changes (the bound, the top taken, the jump registers against the input's, the label), and per
DLI its line (a byte compare with the last line due), NMIEN, VDSLST (a word compare), the room
and the entry's handler. A complete descriptor in the same input buffer can retain its
steps and collision indexes when its record identity and both starting offsets match.
The read, capacity and latch checks still govern admission, and the generated code still
applies the stores. A miss leaves the remaining work to `dliEvalTo`. The report's `replayed`
counts the replays. Built with
`make DLI_CACHE=-DDLI_CACHE_CHECK` (after removing `obj/dlieval.o`, `obj/dlicode.o`,
`obj/entries.o` and `obj/main.o`), every replay is undone and checked against the handler's run from the same state:
the steps, the noted steps, PresentInput.at, the latch, the input's registers and the stores.
The report's `checked` and `differed` count them. `-DDLI_CACHE_PLANT` makes each entry's code leave
PresentInput.at one cycle late, which must make them differ; `-DDLI_CACHE_OFF` runs every DLI,
for a matched measurement. MEASURED (the check build on the A500): the title (`$5ABA`) through
`make profile`'s window, 303 replays checked, none differed, and the plant 303 of 303. In the
rooms' fishbowl (`$8BEF`, RANDOM into AUDF2), on the a1200-030 setup with a build that forces
the room (the check build is too slow on the A500 for the title to take START), 3,642 replays
were checked, none differed, and the plant made 3,352 of 3,352 differ. The
check build on the `a1200-030` setup compared 4,228 replays between play and pause with no
differences. The timing plant differed on all 4,206 replays in its run.

MEASURED in 20 PAL A500 fields at play+60, 466 warm `$76E3` replays paired by DLI index and
step count took 725.3 and 630.5 cycles per replay, including the frame-buffer slot checks.
The DLI surface used 50,976 and 47,467 cycles per field. The parent evaluated 494 DLIs,
all cache hits. The current build evaluated 468, with two misses. [Alley profiles](design.md#retaining-dli-records)

**The tables** (T17 point 1, O14). A table handler's DLIs (`$76E3`, `$4956`, `$49F4`: `make gen`'s
`dli_table_index`) run neither the handler nor the cache. Each counter value has a record
(`rt_dli_rec`, 96 bytes): its writes as compact steps with values from guest memory as of its
DLI's start (the kept bytes), the collision indexes among them, the last write's end and its
record and timing identities. `refill` fills a record from the table and gives it new
identities only for a changed value, the timing's only for a changed write's end or register or
a changed HSCROL or DMACTL. A main-code store into the read set marks the counter values whose
writes read the byte (`dliTableStore`, from `keepStore`, by the table's reader map), in this frame
and the next (`rt_dli_dirty`, and `s_dirtyNext` until `dliEvalBegin`); SIOV, a table other than
the last one evaluated, and the start mark them all. `tableOf` stops on a row with more writes
than a record holds, a write to no latch register or NMIEN, and a counter at VDSLST, and builds
each counter value's cover (`rt_dli_cover`): the registers the rows up to it write, but WSYNC,
each at its last write's value byte in the records. The DLIs due at an access run in entries.s's
`rt_dli_table`, from `tableBatch`. It checks once what no table DLI changes: NMIEN (off: the due
DLIs are passed), VDSLST against the frame's handler, the label, the top taken and the registers
presentDliBegin compares. Its DLIs then take consecutive counter values from the counter's. For
each due DLI it appends the record's descriptor, identities, steps and collision indexes. Each
buffer keeps the range of DLIs its batches appended (PresentInput's `tabLo`, `tabHi`), the
counter value's offset from the DLI index (`tabBase`) and the values whose records changed since
(`tabStale`, set by `refill` in both buffers). A batch that starts inside the range at the same
offset, with the descriptor at the current step and index ends, keeps the range's due DLIs and
copies only the stale records' identities and steps, without room checks, as the range fits by
construction. The DLIs it appends extend the range when they follow it at the same offset, or
start a new one. `tableOf` empties both ranges; presentDliBegin and the evaluation before
`rt_dli_run` cut the range at the input's DLIs (`presentTableCut`). `refill`'s changes and
`tableOf`'s advance `g_tabSeq`; `presentSwap` seals the finished buffer (`presentTableSeal`):
`tabSeq` is `g_tabSeq` when its DLIs are all its range's, from step 0, and none stale, else 0.
`placeDlis` keeps a frame whose nonzero `tabSeq` and `tabBase` are its last call's, over the same
walk, DLI count and top DMACTL and HSCROL, without comparing its DLIs. It stops at the input's DLIs full, at steps or indexes past their room, or at a marked value or one
past the rows, which it returns for C to fill (and call it again) or stop. At its return the
latch and the input's registers get each register's last write in the batch from the last
value's cover, down to the batch's first row, and the counter its value with its dirty mark.
`tests/dli_table_run_diff.py` checks it on the host 68000 core against this contract, with every
register drawn, and the range seeded inside, across and outside the batch, and 42 plants
(`make test-present`). Built with `make
DLI_CACHE=-DDLI_TABLE_CHECK` (after removing `obj/dlieval.o`, `obj/dlicode.o`, `obj/present.o`,
`obj/entries.o` and `obj/main.o`), each batch is undone and run again by the handler, one run a DLI, from the
same state, and the batch's own result restored after the comparison, so the range's path is
the one checked: each DLI's steps as the timing model takes them and its x0, the collision indexes,
PresentInput.at, the counter, the latch and the input's registers. The report's `tables:` line
counts the DLIs, the records filled, `checked` and `differed`, and of the frames `placeDlis` kept
by their seal, `sealed`, those `sameFrame` found changed, `unsealed`, and the swaps' seals (sealed,
in the range but stale, not the range's). `-DDLI_TABLE_PLANT` makes each record's end one cycle
late and each seal 1. MEASURED on the `a1200-030` setup (`PLAY_RUN=1500 tools/amiga_play.sh`):
40,424 table DLIs checked, none differed; 737 frames sealed, 53 kept by their seal, none changed.
The plant, `PLAY_RUN=300`, made 10,424 of 10,424 differ and 184 of 184 kept frames changed. On the A500 setup, `make profile`'s 20-field alley window: the DLI
surface 33,403 cycles a field (500 DLIs, 10 records filled), against the parent's replay 41,579
(516 DLIs); `rt_dli_table` about 520 cycles a DLI, against about 916 for `rt_dli_run` with the
entries' code. With the range, on the same window: the DLI surface 30,719 cycles a field,
`rt_dli_table` 8,957 (511 DLIs) against 13,005 (500), about 350 cycles a DLI; on the walk-in
(`alley-walk-centre`) the DLIs' demand 34,728 cycles a VBI against 37,370, `rt_dli_table` 8,404
cycles a field against 12,433. With the seal: an unchanged build's `placeDlis` 860 cycles a call
(18 builds) against 9,174 (6) on the window, whose 20 fields filled no record and the parent's 13,
so its DLI surface, 18,845 cycles a field, is not matched; on the walk-in the DLIs' demand 32,480
cycles a VBI against 34,728, and an unchanged picture 46,529 cycles a call against 57,709. The records and cover take 5 KB: on the A500 setup's slow memory they fit only
with the framework's blitter queue cut to 64 words (`framework/UPSTREAM.md`).

**A DLI by copper interrupt.** A handler not in `dli_eval_table` keeps the copper interrupt:
the copper list requests one at its scanline, and `rt_level3` runs `rt_dli_service`. When NMIEN
bit 7 is set, it finds VDSLST's handler in the dispatch table. As for an evaluated DLI, the
frame's registers are taken first, then the jumps, and the steps closed after; `a5` is saved
(`rt_dli_a5`) for the handler's count, and the delivery restores the interrupted `a5`. The
handler starts as the OS's NMI dispatch leaves it (`BIT NMIST`, `$9F`, then `JMP (VDSLST)`): N
set, V clear, Z from A AND `$9F`, I set, D and C as interrupted, `a4` 3 bytes down. RANDOM in it
is at the delivery's guest time and the real time since, as in the deferred VBI.

**A stop from the VBI**, a quit or a service stop, cannot leave from inside the interrupt. The
delivery puts `stop_vbi` in the frame's PC and returns into it, in user mode with the
interrupted registers, which go into the stop record. The interrupted PC goes in as the
record's 68000 address. If the VBI interrupted a lower-level interrupt (supervisor mode), the
stop waits for the next VBI. If it preempted the presenter, `presentAbort` cancels publication
and skips the remaining conversions after the current Copper or conversion call returns.

**The OS's VBI** (`vbi.cpp`, `osVbi`) does what AltirraOS does from the NMI dispatch to `JMP
(VVBLKD)` (`$E891–$E8AB`, `$E71D–$E865`), on the guest memory and through `chipRead` and
`chipWrite`, inline (`runtime.h`'s `chipReadInline` and `chipWriteInline`, of which `chips.cpp`
defines the two; with constant addresses each access is one move of a latch or input byte),
except in `make test-os`'s host build (`OS_SHIM`), whose shim logs every access in order. The
controllers' shadows (`$0270–$0287`) are plain stores with their three granules marked once.
MEASURED by `make profile`'s title: 14,300 A500 cycles a field before (19 calls of `chipWrite`
and 18 of `chipRead` at about 180 and 110 cycles), 2,640 after:

- **The dispatch:** NMIST must say VBI, and VVBLKI must be SYSVBV. Otherwise the service stops.
- **Stage 1:** RTCLOK, ATRACT and the attract colour mask (DRKMSK, COLRSH, COLPF1), timer 1.
  When timer 1 expires, CDTMA1 must be SIO's timeout, which clears TIMFLG.
- **XITVBV** when CRITIC is set or the interrupt's frame has I set.
- **Stage 2:**
  - the display shadows into ANTIC and GTIA, the colours through the attract mask, CONSOL;
  - timer 2, whose CDTMA2 stops the service, and timers 3–5 with their flags;
  - the keyboard's repeat and KEYDEL;
  - the controllers' shadows (PADDL, PTRIG, STRIG, STICK) and the light pen.
- **The deferred VBI** starts with A = LPENV, X = 4, Y = 2, N and Z from A, V from NMIST, the
  interrupted D, I clear (stage 2's CLI) and C clear. VVBLKD at XITVBV returns instead; any
  other ROM address stops.

**The keyboard IRQ** (`osKeyboardIrq`) does what AltirraOS does from the IRQ vector to the
keyboard handler's RTI (`$E8AE–$E950`, `$FED4–$FEFD`): VIMIRQ must be the OS's; the dispatch
tests IRQST's sources in the ROM's order, and any pending source but the keyboard stops (serial
input and output, timers 1, 2 and 4, BREAK, none); it acknowledges through IRQEN and POKMSK;
VKEYBD must be the OS's; the handler sets SRTIMR, takes KBCODE, ignores a repeat of CH1 within
KEYDEL, toggles SSFLAG on CTRL-1, else stores CH and CH1 and clears ATRACT, and sets KEYDEL to 3.
The delivery runs it at the first VBI after the press (below, "Input"), as if the IRQ had come
just before the VBI, while IRQEN enables it and the interrupted I is clear. Its RAM (KEYDEL,
CH1, SSFLAG, CH, ATRACT, SRTIMR) is in T13's runtime footprint.

**SETVBV** (`osSetvbv`, `os_setvbv`) stores the vector and leaves A, X, Y, N, Z and C as the ROM
does. V, D and I pass through. The VBI is masked while it stores. AltirraOS instead writes WSYNC
and reads VCOUNT, so that it never stores in the line before the VBI. The service makes neither
access: the Amiga's mask does that job, and the beam belongs to the timing model.

**XITVBV** (`os_xitvbv`) returns to the delivery, which restores the interrupted state. Reached
any other way, with another `a7` than the deferred VBI's, it stops.

**The oracle** (`make test-os`, `tools/os_check.sh`):

1. Every tape is run to its named states.
2. `tests/os_diff.py` derives cases from each state's RAM. It builds `vbi.cpp` for the host
   with `tests/os_shim.cpp`, and runs each case twice on the same memory:
   - through the ROM on the host 6502 core, from the NMI with the 6502's frame;
   - through the service.
3. The cases vary:
   - for the keyboard IRQ: KBCODE, CH1, KEYDEL, IRQST's sources, POKMSK and the two vectors;
   - the interrupted registers, D, I and CRITIC;
   - RTCLOK at its carries, ATRACT, the five timers, SRTIMR and KEYDEL;
   - the four vectors;
   - every chip read, with NMIST now and then a DLI or RESET;
   - and, for SETVBV, the vector number, the registers and VCOUNT.
4. Compared:
   - the 64 KB, except the chip page and page one at and below the interrupted S;
   - the chip writes in order and the registers read;
   - the outcome: XITVBV, the handler, or which stop;
   - the handler's or SETVBV's A, X, Y and N, V, D, I, Z and C.
5. Every ROM instruction of the VBI and SETVBV must run, except three after SETVBV's
   always-taken BEQ at `$E889`.
   The keyboard IRQ's ROM code must run too, except the serial and BREAK paths' instructions
   after the stop (`$E921`, `$E924`, `$E925`). For a vector that is not the OS's, only the chip
   writes and reads up to the stop are compared.
6. Nine plants must fail: the handler's carry, the colour loop, the timer flags, the I check,
   SETVBV's X, and the keyboard's debounce, ATRACT reset, acknowledge and BREAK test.

MEASURED: 4,032 cases over 28 states, among them 510 deferred VBIs, 903 XITVBVs, 448 SETVBVs and
1,792 keyboard IRQs (1,053 delivered to the handler), with no difference, and each plant
failing.

## The presenter

`present.cpp` builds the Amiga frame from what the translated code wrote to ANTIC and GTIA; it
is shared with the host model. `Display.cpp` holds its chip memory and DMA, and `VbiDelivery.cpp`
(`rt_vbi_present`) runs it at every vertical blank, once `displayAlloc` has given it chip
memory; a program without a display, such as `make test-amiga`'s stop plant, builds nothing.

- **Its input** is the frame that ended, frozen at the VBI (`presentSwap`): the chip latch as the
  VBI's delivery leaves it, or as the first DLI finds it when a DLI preempts the deferred VBI
  (the top); each DLI's steps, up to 32 DLIs and 1,536 steps a frame: its jumps (the registers
  changed outside DLIs since the last), then its handler's writes and WSYNCs at their cycles
  with runs between them; main code's HPOS and SIZE writes, up to 255; main code's colour
  writes (below), up to 512; and the guest memory at
  the build, except the screen bytes of the mode lines whose DLIs were evaluated before the VBI
  (as that evaluation found them: "The DLIs", below), and PM memory when a pacing wait came since the last build: then PM memory as
  the last wait found it (`presentPmWait`, from `rt_clock_wait`, its changes marked), so that a
  frame shows a pass's redraw of the players complete, never in part. MEASURED on the title
  before it, in atari800's trace: the cat's two players are redrawn by two loops a few scanlines
  apart, and an Amiga frame that ended between them showed one player new and the other old.
  Each wait copies the marked rows and marks the changed display granules. A build with no
  wait since the last one reads live PM memory. On that switch the sprite builder compares
  the pending rows against the last selected snapshot and marks only the display granules
  whose bytes differ. The unchanged title text in player 2's PM page therefore keeps its
  converted planes across the switch.
- **The display:** three lowres bitplanes (O19). `displayAlloc` picks a path. **The direct
  path**, where there is no fast memory off the chip bus (the A500, whose slow memory at
  `$C00000` Exec lists as fast), or where the copy path's chip memory does not fit: the
  conversions write planes in chip memory, every list shows them, and a conversion changes them
  on show, as the Atari shows a stored byte at its line's next fetch, but on the frame's HSCROL
  lines: there the copper points the planes at the list's own (`kPresentOwnLines`, 64 slots,
  the HSCROL lines' slots packed in order; more is a stop). Conversions mark their own-plane
  rows stale for each list. `copyPlanes` uses the bitmap to find consecutive stale slots, or
  all owned slots after a walk that moved them, and copies those runs
  before it shows, so they are never written on show: the scrolled bytes and BPLCON1's delay
  change together, at the vertical blank. The pointers change at the WAIT of the lines where
  the HSCROL slots begin and end, before the line's other MOVEs (their high words only where
  they differ). **The copy path**, with fast memory: the conversions write fast memory, and
  each list shows only its own planes, every slot in place (`PresentTarget.ownLines` 240), which
  take the slots converted since that list last took them. On the 68030 a conversion into chip
  memory costs more than the copies: `make test-input`'s four tapes on the `a1200-030` setup
  dropped 1,944–4,522 cycles each with the planes in chip memory, and none with them in fast
  memory or with the copy path (MEASURED, 2026-12-14). One 42-byte slot per Atari scanline 8–247 at Amiga
  line top + s − 8 (the top 44 on PAL; 22 on NTSC, whose frame's last line, 262, does not show:
  every reference frame state shows nothing on scanlines 8–30, and sprite DMA has its control
  words by line 20) covering frame x 24–359 (atari800's frame holds 0 outside it, MEASURED), a
  modulo of 0, BPLCON0 `$3201`, the window from DIWSTRT `$81` to DIWSTOP `$..D1`. The colour
  indexes: 0 COLBK (the border too on the A500's OCS; ECSENA and BPLCON3's BRDRBLNK, `$0C20`,
  blank it on ECS and AGA, O15), 1–4 COLPF0–3, 5 mode 2's foreground (COLPF2's hue, COLPF1's luminance), through
  `kAtariPalette` ([donor changes](donor-changes.md)).
- **The walk** reads the display list from DLIST each frame (T9: display lists are not marked):
  modes 2, 4, 6, 7 and 8, blank lines, JMP and JVB. Each instruction's lines are converted again
  when their key changes (the mode, the lines, the first line's glyph row, the address, and per
  part of the line CHBASE, CHACTL and HSCROL as the DLIs leave them, at most one change within a
  mode line) or a granule
  they read is marked (T9): their screen bytes, or a glyph they use, as a bitmap per line
  against the character set's marked glyphs. For modes 6 and 7 the presenter prepares the 20
  fetched character codes once per mode line. Each scanline selects its character set and
  glyph row, with each row used twice in mode 7. The 68000 routine in `present_text.s` expands
  the selected glyph byte and colour through a table of three plane words. It writes bytes
  because the visible data starts one byte into each plane slot.

  MEASURED on the A500 over 80 fields from game-entry+110, spanning the first title
  conversions. The mode 6/7 inner loop averaged 392 and 183 cycles per character row
  across 3,840 and 2,240 character rows. In the 100-field title+120 windows, the old
  converter drew 339 text scanlines and the new converter drew none. The title made 99
  and 178 attract steps, presented 40 and 78 frames, and dropped 52 and 22.
- **HSCROL** on modes 2 and 4 (the rooms' handlers write it): ANTIC fetches 48 bytes a line;
  slot byte b holds screen byte b + 3 − h/4 and BPLCON1's delay is 2(h mod 4) lowres pixels,
  moved by the copper where it changes. Slot bytes 0 and 41 are masked so that the playfield
  shows only within frame x 32–351, as atari800 draws it (MEASURED).
- **VSCROL** on mode 4 (the love screen's VBI writes it, 0–7), as `antic.c` counts its rows
  (`dctr`): a VSCROL region is consecutive mode lines with IR bit 5. Its first mode line shows
  glyph rows v–7, the ones after it all 8, and the mode line that ends the region (the first
  without bit 5) rows 0–v, so the region and its end are 32 + 1 lines for any v. The walk takes
  v from the top, and a VSCROL band that differs from it stops. VSCROL is in the signature's
  structure (a frame with another VSCROL is walked).
- **Loud stops:** another mode, HSCROL or VSCROL on another mode, VSCROL past a mode line's
  rows or changing within a frame, a VSCROL region ended by a blank line or a jump, a DLI on a
  jump, a GTIA mode, CHACTL's vertical reflection, a playfield width other than normal, the
  playfield's DMA changing within a frame, more than 8 character sets in a frame.
- **Players and missiles** (`buildSprites`), single-line at PMBASE `$A0` with PRIOR `$11` or
  `$18`: player n on sprite n, missile n on sprite 4 + n, all in front of the playfield (BPLCON2
  `$0024`), lower sprites in front, as GTIA puts players over missiles. Player 0 and 2 are
  colour 1 of their pair, 1 and 3 colour 2, and so are missiles 0–3 (COLOR17/18, 21/22, 25/26,
  29/30); a missile's colour is COLPMn, or COLPF3 for the fifth player (PRIOR bit 4). A
  double-width player 2 or 3 shows its left half on its own sprite and its right half on sprite
  4 or 6 as colour 3 (COLOR27 = COLPM2, COLOR31 = COLPM3). A missile of that sprite's on the
  half's line (missile 0 or 2) goes onto a free sprite of 4–7, the furthest back first
  (`placeBesideHalves`): PRIOR `$11` and `$18` both show the fifth player, so every missile is
  COLPF3, colour 1 and 2 of sprites 4–7. Then the objects whose sprites are in front of a half
  that GTIA draws under it lose their bits under the half: player 3 under player 2's (GTIA puts
  player 2 over player 3), and the missiles on sprites 4 and 5 under player 3's (the players
  over the missiles). MEASURED on random-438 (room 0, the dining room): missile 0 beside the
  dish, player 2's double width, and missile 2 beside player 3's, with player 3 under the
  dish's right half; on random-204 (room 1, the cheese) missiles 1 and 2 on sprites 5 and 4
  over player 3's half. On 27 seeds' 18,900 lines with a missile beside a half, a sprite of
  4–7 is always free. Guest HPOS h gives Amiga HSTART 2h + 40. An object past the window's
  right edge is clipped. Each copper list has its own 8 sprite blocks, a word pair per scanline 8–247
  from Amiga line top to top + 240. A PM store's resolution marks the row in its PM page
  (`collideMark`) and carries the last page and row across a vertical blank that can preempt
  the store. The wait snapshot
  and live source selection compare the marked bytes in those pages. SIOV checks every page
  if a sector lands in PM memory. A changed byte marks that page's row in all three lists.
  Building one list consumes its marks. With normal width and consistent right-edge
  visibility on each object's occupied rows, the builder redraws only the marked rows of
  those objects and keeps placement if the HPOS segments and the occupancy they use agree.
  For a single HPOS segment, only the transition between zero and some occupied rows matters. It
  checks the selected PM group's bytes where a size or HPOS segment could make the layout
  ineligible. Each missile's two bits are tested separately. Other layouts run the span builder,
  which uses the union of the page marks when its layout and mask still hold. A changed layout or mask
  rebuilds the affected list. The span builder clears occupied sprite rows with one longword
  store per row. Control words are written only when their values change. A sprite's new HSTART
  takes effect through a Copper SPRxPOS slot on the first line it shows there. A build that
  reuses all the words and positions counts as `sprites-kept`. Loud stops include double-line
  resolution, another PMBASE, a PRIOR other than `$11` or `$18` with an object on show, a
  double-width player 0 or 1, a quad-width player, no sprite of 4–7 free for a missile beside
  a double-width player's half, more SPRxPOS moves than 128.

  A PM-only change in the simple layout compares the marked rows against the last completed
  list's data words and compares the first position and moves at occupied rows. A sprite
  that stays wholly outside the window contributes no visible change. This check runs after
  the display list, bands, plane marks, palette and DLI delivery match. When the picture
  agrees, the list stays on show and the presenter remembers the checked PM input. Sprite
  buffer marks still describe the bytes held by each buffer until a later build consumes
  them. [Walk-in measurements](design.md#reusing-the-picture-after-pm-only-changes)

  MEASURED by `make profile` over 100 A500 fields from title+120 on both builds.
  `buildSprites` averaged 97,733 and 29,893 cycles over 33 and 37 calls. `presentPmWait`
  averaged 22,114 and 3,066 cycles over 37 and 101 calls. Both figures include callees.
  The sprite build still exceeds the plan's 5,000-cycle estimate. The title made 74 and 91
  attract steps, presented 34 and 37 frames, and dropped 58 and 57. The 20-field alley
  windows at play+60 had different display activity.
  `buildSprites` took 44,278 and 50,940 cycles a call, with four dropped presentations in
  each window.
- **PRIOR `$18`** (the fishbowl): PF0 and PF1 over the players, the players over PF2, PF3 and
  the background. As atari800 draws it (`antic.c`'s `ANTIC_SetPrior` and `pm_lookup_table`,
  PL_11, the same lookup as `$11`), a pixel of PF0 or PF1 with a player on it shows the
  playfield, missiles too, and a missile alone shows COLPF3 (the fifth player) over any
  playfield. No order of the Amiga's playfield and sprite pairs gives that: the missile is over
  PF0, PF0 over the player, the player over the missile. So the sprites stay in front, and
  `buildSprites` records each object it places under `$18` (its slot, sprite and HSTART); after
  the frame's conversions `maskSprites` clears the players' bits where the planes show colour
  index 1 or 2 (PF0, PF1), and the bits of a missile where a player covers it there, with the
  line's BPLCON1 delay. Masked sprites are kept only while the planes are those they were
  masked against (`s_planeGen`, counted by each conversion) and the frame converts nothing.
  MEASURED on random-347's 3,573 fishbowl frames (2,428 to the tape's end, atari800's frames
  and players' coverage, where a pixel's colour tells PF0 or PF1 from the player): PRIOR `$18`
  on every line with an object, 4,574 pixels of a player under PF0 or PF1, players and missiles
  overlapping, and no pixel with a missile and a player under PF0 or PF1; the fishbowl's display
  list has no HSCROL line (`70x3 C4 84x23 41`). So the masking of a missile under a player and
  the delay are DERIVED (atari800's tables, the decoder's delay) and unexercised.
- **When a write takes effect**, as atari800 draws it: it draws a scanline once the CPU reaches
  its cycle 28 (`SCR_C`), after the instruction that crosses it, so a write shows from its
  scanline if the instruction starts before cycle 28, else from the next. Main code's write
  is at its guest time. A DLI's jumps take effect from the line after the DLI's. Its handler's
  steps are timed as atari800 times the CPU (`presentTimeDli`, not cycle-exact hardware, O11):
  from the NMI on the DLI's last line, each line's players' and missiles' DMA, the display
  list's fetch (LMS and JVB 2 more, JMP 2 more), the playfield's and the character set's DMA
  by mode, HSCROL and DMACTL as the steps leave them, refresh, and WSYNC holding the CPU to
  cycle 106 (on a later line once past it); a run splits across those limits, a write or a
  WSYNC does not. The handler starts at the NMI's end (its cycle and the 7 it takes); on a mode
  line's first line that line's DMA before the drawing point comes first, so an NMI that ends
  past cycle 28 less it runs the handler after the line's DMA (MEASURED on the love screen at
  VSCROL 0, whose DLI is on the first line of a mode 4 line: the NMI at cycle 13, the handler's
  first instruction at 101). On the lines of a DLI instruction that ends a VSCROL region,
  atari800 also runs the CPU to cycle 4 after the fetch and before the line's other DMA
  (`antic.c`'s `vscrol_off`): the players' or missiles' DMA and the fetch put the CPU past it
  on the love screen, and a handler before it there stops (DERIVED, unexercised). On the A500
  the handler starts at cycle 32 (`kPresentDliX0`) and counts base cycles. The writes become bands: (line, register, value), in line order, the frame's
  registers by line for the copper, the sprites, the walk and the collision model.
  `placeDlis` keeps each DLI's bands, one cache for the frame presented and one for the
  collision model's. A DLI's first cycle, the kinds, registers and cycles in its steps, and
  the DMACTL and HSCROL values match the last placement at its index over the same walk. The
  cache then reads the new values at each band's source step. It keeps the whole frame's sorted
  bands when all its DLIs match that structure. An exact repeat compares the step block as longs
  and leaves all the bands as they are. A DLI that fills other slots than its index's last drops
  the entries it overlaps. A call that stops records no frame. The report counts the DLIs
  placed and kept and the calls that left the bands (`placed`, `placed-kept`, `placed-frames`).
  `PLACE_CACHE_OFF` disables reuse. Main code's
  writes on lines 248–261 come after the VBI that starts
  the frame. They show from the display's first line while nothing shows that the display has
  begun, that is, no DLI and no main-code write on lines 0–247 since the VBI. Once something
  does, they show after the display's end. The writes apply in their order, each register's
  line kept from falling behind its last (the A500's guest clock may wrap within a frame). On
  the A500, main code's cycle is its block's end ("The chip registers", above).
- **Main code's colour writes** (COLPM0–3, COLPF0–3, COLBK: the message screen's loops, which
  write COLPF2 on every line, at `$38CB` VCOUNT plus `$99C4`, the rainbow that moves down the
  cat faces, and at `$38A4` RANDOM, the Alas! message): entries.s's COLLATCH records one that
  changes the latch, with the VBI masked from the compare to the record, at its line, as an HPOS
  write's (`rt_present_col`, `presentColWrite`); the latch compare sees the DLIs' writes too. A
  register's write on the line of its last replaces that one's value, so a frame holds at most
  one a line each; before the display has begun, a write goes to its first line, and after its
  end, none (the next VBI's shadows make the next frame's top). Once main code's guest time has
  passed the display's end, nothing more is recorded: on the A500 it may run ahead of the
  display within a frame, and its next frame's writes are that frame's. `splitBands` merges them
  into the colour bands in line order, a band before main code's writes of its line, and a frame
  whose colour writes differ from the last built's is recoloured. The interrupts' colour writes
  only latch. More than 512 a frame is a stop.
- A frame whose registers, display list, HPOS and SIZE writes, colour writes
  and marks
  (the granules `$1460–$14FF`, players' and missiles' memory `$A300–$A7FF`, included) are the same as the
  last built builds nothing; one whose colours alone, or players and missiles, differ builds the
  copper and the sprites alone. Marks on screen memory or a structural band change run the
  pixel walk over the already fetched display list. A different DLIST, a change of its bytes,
  or a change in the structural top registers walks the display list again. Known display-list
  ranges use the store marks (T9). The DLIs' bands are compared with the
  last frame built's as longs first, and only bands that differ are told apart, structure from
  colours (`bandDiff`, in one pass when both have the same lines and registers band for band);
  the bands `placeDlis` left as they were since they last matched are not
  compared. The second tier skips the bands' checks (a GTIA mode, CHACTL's reflection, DMACTL's
  playfield bits in a DLI): their registers are structural, so their bands and the top are the
  last frame built's, which passed them.
- **The Copper template:** the display's set-up, the sprites' pointers before line 25, and the top's
  16 colours; then down the display, at each line in order, BPLCON1 where the slots' delay
  changes (the walk lists those lines), the SPRxPOS moves from it, the colours the bands give
  it, and at a DLI's scanline a WAIT and the copper
  interrupt (`MOVE INTREQ,#$8010`), as ANTIC raises the NMI at the last line of the
  instruction. A template reserves the MOVEs a line's writes can affect for the playfield and
  the sprites in use. Its palette slots name byte offsets in the frame input, from the top
  registers, placed DLI writes or main code's colour writes, including both sources for mode
  2's mixed colour. Equal values still have slots, so their next change can use the same list.
  `placeDlis` can keep a replayed DLI's source slots when its timing identity matches, and
  keep the values when its record identity matches too. When each DLI's bands are adjacent
  in DLI order, a value refresh starts at the first changed record's bands and ends after
  the last changed record's bands. Interleaved bands use the merged source list in full.
  For the same source slots and main
  code write lines and registers, `splitBands` keeps the colour merge and updates the sprite
  values from their saved indexes. SPRxPOS and BPLCON1 have slots at their respective moves.
  Plane pointers are fixed for a buffer while its own-plane layout holds. `splitBands` also feeds
  HPOS and SIZE to the PM segments and DMACTL, GRACTL, PMBASE and PRIOR to the sprite builder.
  Each of the three lists receives the template on its first build with the current layout.
  A free buffer can copy the emitted instructions and DLI schedule from another buffer with
  this layout. It rebases the sprite pointers and each list-owned plane pointer group to its
  own DMA addresses. Shared planes keep the emitted pointers.
  The next build keeps the layout if its plane mapping, delays, DLI lines, sprite MOVE
  destinations and palette bindings match. The free buffer updates only changed value words.
  On a PM-only build the palette pass is skipped when the buffer already holds the current
  palette. A copy of a current list inherits its palette. Colour slots are grouped by line
  so a patch preserves the raster colour record without checking the line of each slot.
  The Copper's running list and its pending list retain their contents during a build.
  The presenter freezes the input and prepares the walk and sprites with VERTB masked.
  The Copper and conversions run with VERTB enabled. The list and its ownership are
  published together after conversion. A stop during those phases cancels publication.
  `COPPER_TEMPLATE_OFF` uses full emission with per-line suppression of equal values.
- **MEASURED for alley step 5 on the PAL A500** with `tools/a500_profile.sh title alley alley-keys`,
  on step 5 and its parent. Cycles per completed call from `a500_profile.py compare`:

  | Capture and frame class | `placeDlis`, parent / current | `buildCopper`, parent / current | Builds, parent / current |
  |---|---:|---:|---:|
  | play+60, unchanged | 14,310 / 8,559 | — | 4 / 6 |
  | play+60, recoloured | 14,296 / 8,549 | 31,475 / 80,465 | 7 / 6 |
  | keys, unchanged | 13,683 / 8,339 | — | 21 / 33 |
  | keys, recoloured | 23,551 / 8,821 | 82,437 / 49,263 | 56 / 71 |
  | keys, rebuilt | 232,250 / 241,277 | 140,287 / 140,530 | 3 / 3 |

  The short windows replayed 475 and 468 DLIs, and emitted zero and two full Copper lists
  alongside seven and four patches. The keys windows covered 250 and 237 fields, replayed
  4,467 and 4,674 DLIs, converted 272 slots each, and emitted 18 and 12 full lists alongside
  41 and 62 patches. The `buildCopper` averages include these different mixes of patch and
  emission work. The keys windows' 4,401 warm replays paired by DLI index and step count took
  644 and 693 cycles each. [Alley cadence](open-work.md)
- **MEASURED for alley step 6 on the PAL A500** with `tools/a500_profile.sh alley alley-joystick
  alley-fence alley-keys`, on step 6 and its parent. The arrow shows parent to step 6.

  | Capture | `buildSprites` cycles/call (calls) | `presentConvert` cycles/call (calls) | PM selection cycles/changed page row | Longest build to COP1LC, cycles |
  |---|---:|---:|---:|---:|
  | Rightward play+60, 20 fields | 70,214 (6) → 72,687 (7) | 10,012 (12) → 2,501 (9) | 2,615 → 1,364 | 358,952 → 346,596 |
  | Fence approach at X 48, 40 fields | 92,004 (9) → 112,223 (11) | 13,327 (18) → 2,154 (17) | 2,047 → 2,225 | 475,614 → 362,570 |
  | Keys from play+1 to pause | 66,634 (74) → 73,006 (71) | 52,361 (107) → 41,807 (101) | 3,452 → 2,446 | 3,506,264 → 1,908,642 |

  The stick-right and joystick windows at play+60 agreed. They changed 14 and 12 PM page rows.
  The fence windows changed 42 and 26, served 32 and 35 VBIs, and reached 30 passes on both
  builds. These windows copied no plane bytes. The cycles attributed to `copyPlanes` fell from
  114,294 to 13,146 at play+60 and from 171,550 to 20,624 at the fence as the copy skipped
  empty words in the stale map. The keys windows covered 237 and 230 fields, changed 121 and
  128 PM page rows, converted 272 slots each, and copied 22,176 bytes each. Attributed copy
  cycles were 1,611,518 and 349,806, or 9,156 and 1,988 per copied three-plane row including
  the work to find the runs. Sprite work and the mix of Copper emissions differ, and the
  elapsed publication measurements include preempting VBI and DLI work. [Profile method](amiga-build.md#profiles)
- **MEASURED with owned Copper templates on the PAL A500.** The parent and current builds used
  `tools/a500_profile.sh title alley alley-keys alley-fence` and `a500_profile.py compare`.

  | Capture | Fields | Passes | Full Copper emissions | Drops | Late publications |
  |---|---:|---:|---:|---:|---:|
  | Rightward play+60 | 20 → 20 | 23 → 30 | 3 → 0 | 8 → 8 | 6 → 8 |
  | Keys to pause | 240 → 221 | 176 → 223 | 11 → 6 | 122 → 106 | 77 → 69 |
  | Fence approach | 40 → 40 | 30 → 42 | 9 → 0 | 14 → 20 | 8 → 12 |

  The short window served 17 and 20 VBIs and replayed 423 and 498 DLIs. The keys windows
  each converted 272 slots. They replayed 4,929 and 4,539 DLIs and completed 78 and 71
  recoloured builds whose Copper work averaged 50,991 and 42,654 cycles. The fence windows
  served 23 and 40 VBIs and replayed 568 and 975 DLIs. The cadence and per-build averages
  include these changes in workload. [Feasibility](design.md#feasibility)
- **MEASURED with palette source tables on the PAL A500.** The template emitter selects a
  precomputed normal or fifth-player source table, then appends its slots through a local
  cursor. In the 100-field title+120 captures, `templateColours` used 833 and 579 self cycles
  per emitted data word for 150 and 30 words, six words per call on each build. In the keys
  captures it used 1,087 and 876 self cycles per word for 420 words in 206 calls and 248 in
  124 calls. The keys windows converted 272 slots each and ran 223 passes in 221 fields and
  236 in 222. Both had 69 late publications. The short play+60 windows ran 30 and 38 passes
  in 20 fields. The fence windows ran 42 and 30 passes in 40 fields, with 12 and 15 late
  publications. [Profile method](amiga-build.md#profiles) [Feasibility](design.md#feasibility)
- **MEASURED with the PM group bitmap on the PAL A500.** The general sprite builder
  skips empty groups of eight rows using the bitmaps of the enabled players and missiles.
  Source selection updates a page's bitmap from its selected bytes when a group changes.
  In the keys captures, 141 `pmScan` calls matched by start line, limit, object enables and
  returned line and took 3,572 and 1,774 inclusive cycles per call. The 72 scans that found
  data took 5,339 and 1,508 cycles per call, and the 69 empty scans took 1,728 and 2,052.
  Source selection took 2,314 and 2,095 attributed cycles per changed page row, over
  147 and 155 such rows. The keys windows converted 272 slots each, ran 236 passes in
  222 fields and 277 in 227, and had 69 late publications each. Play+60 ran 38 and 47
  passes in 20 fields. The 40-field fence windows ran 30 and 25 passes and started at
  play+360 and play+484. [Profile method](amiga-build.md#profiles) [Feasibility](design.md#feasibility)
- **MEASURED with sprite patches across empty size and HPOS segments on the PAL A500.**
  `tools/a500_profile.sh` ran the parent and this build in the same named scenes. In the
  extended walk-in, `buildSprites` averaged 106,046 and 59,577 inclusive cycles over 120
  and 145 calls. In the extended first-bin approach, it averaged 134,607 and 57,381 over
  64 and 84 calls. Every call in both current captures used `patchSpriteRows`. The parent
  used the span builder throughout both windows and expanded zero double-width rows.
  The extra eligibility checks averaged 970 cycles per call over 2,320 calls in the
  walk-in and 1,036 over 938 in the first-bin approach. The keys window's average sprite
  build cost was 70,299 and 54,792 cycles over 70 and 78 calls. Each keys run converted
  272 slots. Both long captures converted zero. The title took 17,854 and 19,859 cycles a
  sprite build over 100 and 99 calls. The title's eligibility checks never entered the
  occupancy scan. The runs differed in guest progress, sprite patches and Copper work.
  [Profile method](amiga-build.md#profiles) [Cadence](design.md#measured-alley-cadence)
- **Build, then conversions.** `presentBuild` walks, writes the copper list and clears the marks
  it read, with VERTB masked; `presentConvert` then converts the lines the walk found, with
  VERTB enabled (above, "Nesting"). A write meanwhile marks its granule again for the next
  frame, so no write is lost between the walk's read of a mark and its clearing. A stop in a VBI
  or a DLI that preempts the conversions gives up the ones left (`presentAbort`).

`make test-present` (`tools/present_check.sh`):

1. `present.cpp` built for the host with `tests/present_shim.cpp`.
2. The reference to the frame states `present-loading` and `present-title`, and to the players'
   and missiles' states on their tapes (`pm-attract`, `pm-keys`, `pm-106`, `pm-121-wide`,
   `pm-121-miss`, `pm-121-all`, `pm-275`, `pm-347`, the fishbowl's `pm-347-overlap` and
   `pm-347-weeds`, room 0's `pm-438-dish` and `pm-438-mouse`, and room 1's `pm-204-front`), and
   the love screen's (`pm-121-all` at VSCROL 5, `love-121-v0`, `love-121-v1`, `love-121-v3`
   and `love-121-v7` at VSCROL 0, 1, 3 and 7), and the message screens' (`oops-121`, the
   rainbow, and `alas-121`, RANDOM several times a line with NMIEN's DLIs off: [reference
   states](../reference/states.txt)),
   with the io, irq and dli traces (`--trace io,irq,dli`, [reference loop](reference-loop.md)).
3. `tests/dli_timing.py`, on the reference and every tape: each DLI's instructions from its NMI
   to its RTI, at atari800's cycles (`tests/dli_trace.py`), through `presentTimeDli` from the
   NMI's line and end (`irq.log`'s cycle and the NMI's 7), with the frame's display-list lines:
   every instruction's line and first cycle must be atari800's. It counts the DLIs of frames
   with a VSCROL region (the love screen's). It also runs the A500's steps
   (from cycle 32, base cycles, runs between the writes) and reports per handler the share of
   writes that show on atari800's line.
4. `tests/present_diff.py` rebuilds each frame's input from the traces: the top, each DLI's
   exact steps from its NMI's end, and main code's HPOS and SIZE writes with each one's starting cycle (the traced
   cycle less the store's), and its colour writes that change the latch (tracked through
   every write of the frame), the top's colours the latch at the frame's line 0. It presents the frame, decodes the copper list, the planes with
   BPLCON1's delay, and the sprite blocks (`tools/copper_decode.py`, which follows sprite DMA,
   the SPRxPOS moves and BPLCON2), and compares frame x 24–359 with atari800's colour bytes
   (`frame.bin`): each pixel's colour byte and its 12-bit colour, and the copper's DLI lines
   (not with NMIEN's DLIs off and no NMI in the frame: the display list's DLI bits still
   request the copper's, whose handler does nothing).
   Then the marks: a frame with none builds nothing, and a marked screen byte or glyph converts
   its slots again and equals a fresh build. Then the colours: every colour register changed
   builds the copper list alone and equals a fresh build; so do every DLI's colours changed with
   the top's as they were, and the last DLI's writes alone, which change the last bands' values
   and not their number (at least one frame a run); so do main code's colour writes alone,
   and differ from the frame before. Main code's colour writes past the display's end, and the
   next frame's after them, leave the copper list the same word for word. Then PM memory: the players' bytes
   changed and marked rebuild the sprites, which equal a fresh build and, with the players'
   DMA on and a player in the window, differ from the frame's before. Under PRIOR `$18` a pixel's objects are compared as
   none where the decoded planes show PF0 or PF1 and a player is among them. Under the fifth
   player the missiles are compared as one class (all COLPF3, one may be on another's sprite),
   and where a double-width player's half shows, player 3 under player 2's half and the missiles
   under player 3's count as on the pixel (the presenter clears them there). A frame with
   the playfield over a player changed to the background, marked alone, shows the player and
   equals a fresh build, as does the same change built into another list and the frame then
   recoloured into the first, its planes and sprites (at least one frame a run that has one).
   On the direct path the copper list shows the converted planes, and its own on the HSCROL
   lines; on the copy path (the shim's `PRESENT_COPY=1`: present-loading, present-title and
   pm-keys, whose alley has HSCROL lines) only its own. For HSCROL frames the test checks the
   first plane's exact switch lines and addresses against ANTIC's traced fetch lines.
   On a frame with an HSCROL line a screen
   byte changed and built into another list, then the frame recoloured into the first, equals
   the recoloured frame presented from scratch, and so does the frame with HSCROL set on the
   line above an HSCROL line.
   The pacing waits' PM memory: after a wait, the sprites show PM memory as the wait found it,
   the stores since left out; with no wait since the last build, guest memory; the changes
   between two waits, and the stores left out once a build reads guest memory again, rebuild
   them. The title's three lists each take a row written after its mark survived a VBI, and a
   build leaves the other buffers' sprite words intact. Returning to live PM converts no
   title text when the bytes match. With one changed screen byte it converts that mode
   line's eight rows even after the snapshot build has consumed the write's display mark.
   The kept screen bytes
   (`presentScreenStore`): a mode line's byte stored after every
   line's fetch (scanline 247), changed and marked, shows as kept, and the next build shows
   memory; the same store at the VBI's scanline 248, before any fetch, keeps nothing; the byte
   is shown by an unkept line before the store and not after the first (at least one frame a
   run). VSCROL, on a
   frame with a VSCROL region: the frame again, unmarked, with another VSCROL in the top and
   every DLI's latch, converts its lines again, equals a fresh build and differs from the frame
   before; with a DLI's write of another VSCROL it stops. Each state then again with the A500's
   steps, which must not stop; their colour bytes and objects that differ from atari800's are
   counted.
5. `tests/dli_record_diff.py`: entries.s's `dli_record` (the DLIs' timed entries, which append
   their steps) on the host 68000 core against the library's `rt_present_dli_w`, the whole
   PresentInput byte for byte, with twelve plants. `tests/dli_replay_diff.py`: `rt_dli_replay`
   on the host 68000 core, with each entry's code written by `dlicode.cpp` built for the host,
   against the cache's contract (T17 point 5): a read that differs or steps that do not fit
   change nothing, else the steps, the latch, the registers, the noted steps with their
   overflow, the cycles and the stores, and nothing past the input; half the entries with their
   code for later, written (by a stub of `rt_dli_encode` that changes the registers C may) when
   the reads find their bytes, else not; a sixth of the stores are RANDOM's, against a stub of
   `rt_dli_random`. Twenty-four plants, fifteen in `dlicode.cpp` (a read's compare, a far and a
   near miss's branch, the room, the steps' count and moves, the latch, the registers, the
   cycles, the stores, the later code's entry, a RANDOM store's kind, op, kept registers and
   address) and nine in entries.s (REPLAY's
   miss, `rt_dli_code`'s compare, its hit, the registers around `rt_dli_encode`, the noted
   steps' limit, base, part and count, d2 kept). `tests/col_entry_diff.py`: entries.s's
   colour entries (COLLATCH) on the host 68000 core against their contract: the latch, a call
   of `rt_present_col` with a5 and the index and value for a change in main code, inside the
   VBI's mask from the compare to after the call, none for the value latched or in a handler,
   the registers kept; nine plants.
   `tests/keep_diff.py`: the keeps (`keep.cpp` built for the host with `tests/keep_shim.cpp`,
   on the generated program's tables) on every run's trace: main code's stores into the read
   set, before they land, and each DLI evaluated at the VBI, or at random earlier at a tenth of
   them, with memory swapped to its line: every byte its reads find must be atari800's, and none
   outside the read set; with a handler's own store into a kept byte scripted; without the keeps
   (the control) bytes must differ where main code changes a byte after a DLI read it in its
   frame. The DLIs after one swapped to its start that start before the first kept store after
   it read unswapped, as `rt_dli_run` replays them (`keepAfter`). The list is built with 4
   entries, so it fills on every run: as `rt_keep_store` does, a full list evaluates the DLIs
   before the store's position (`keepStore`'s), `keepEvaluated` after each evaluation, and the
   store again must find room; a full list, its drop, a store kept after the next DLI's start
   through an evaluation, and a full list's store whose clock is behind the frame's last keep are
   scripted too. Thirteen plants (the list's order,
   the first store kept only, the latest put back first, a handler's store, the frame's end, the
   positions' clamp, the screen bits not set again at the frame's end, `keepAfter` past the first
   later store, the stores after only the first DLI start not yet evaluated left out, a store
   after only evaluated DLIs kept, every kept byte dropped at an evaluation, a byte's store taken
   for a repeat of one before the latest DLI start, the store's position not given back) on
   random-121's. `tests/access_entry_diff.py`: entries.s's `rt_keep` and `rt_pm_store` on the
   host 68000 core against the access log's rule, from random logs, maps, addresses and handler
   flags: the entry appended, the full log's call, the handler's call, INTENA, the registers and
   the CCR; eighteen plants. `tests/access_log_diff.py`: `accesses.cpp`'s resolution against
   each store's call made at once, over random runs of stores into a 64-byte window with calls
   that store into it themselves: the calls, the memory each finds and memory after; eight
   plants (the undo's order, no undo, no store again, the store before its call, the kind, the
   log not emptied, the last entry left out, the positions shifted). `tests/dli_gen.py`: in steps 3 and 4 the A500's steps come from the
   generated program's handlers, run on the host 68000 core from the bytes atari800's DLI read,
   and each DLI's must equal the steps from atari800's instructions.
   `tests/dli_run_diff.py`: `rt_dli_run` against `dliEvalTo`'s replay path, the state, the
   input, the latch, guest memory and the counts, with sixteen plants.
   `tests/place_cache_diff.py`: `placeDlis`' cache against `present.cpp` built with
   `PLACE_CACHE_OFF`, over 300 random walks of 13 or more frames each: a frame again, over a
   changed walk, with a DLI's first cycle, a step's cycles or the top's DMACTL or HSCROL
   changed, its DLIs' steps moved a slot later or earlier, a DLI's slots filled by the one
   before it with the same steps, the last DLI dropped; DLIs with one step repeated or random
   ones, some with a narrow playfield's stop. Its bands and stops must match, and the cache must
   keep some DLIs' bands, place others and leave some calls' bands. Fourteen plants: the walk,
   the slots' first index, the steps, the first cycle, the entry's DMACTL and HSCROL left out of
   a DLI's key, the overlapped entries kept, the exit's DMACTL and HSCROL not restored, a DLI's
   bands appended out of line order; and the walk, the DLIs' count, the entry's DMACTL and
   HSCROL, a DLI's steps' count, its first cycle and its steps left out of the last call's.
   `tests/copper_template_diff.py` decodes all three lists, on both plane paths, against full
   emission using ordinary steps. Its controls plant a wrong Copper offset, a wrong mixed
   colour, a wrong source offset, compact timing drift, stale band splits after a timing change
   and after main code stops writing colours, a stale SPRxPOS or BPLCON1 value, and a missed
   display-list mark. `make test-blocks` checks the generators' timed stores, latch, registers
   and guest stores against the original handler on the 6502 core. Its two controls shift the
   timing and bypass the indexed read guard.
   `tests/present_text_diff.py` runs the 68000 scanline writer and the portable presenter
   against a pixel oracle for every glyph byte and colour. It checks the register and stack
   contract and the bytes outside the scanline. Its controls change the glyph stride and a
   plane's output offset.
6. Sixty-eight plants, each of which must fail: the kept screen bytes not read, and not marked
   again where memory differs, a screen store's keep of lines not yet fetched, a byte's unkept
   line not found (`presentScreenShown`); a list's planes left stale by another list's
   copy, no own planes on the HSCROL lines, the pointers' change a line late, a walk that moves the own planes not counted, the copy path's
   slots not every line's, the waits' PM memory not read, its changes not marked, guest PM
   memory missed after a snapshot, a differing live PM byte's display granule left clear,
   the row mark lost across a VBI or dropped from other lists;
   mode 2's glyph, mode 2's colour, a DLI's line,
   the glyph marks, the recolour tier, the band lines' colours never compared, a band's colour
   change taken for none, a repeated colour band dropped, COLBK's change below the top never
   moved, a register's colours cut to the
   playfield's, the fifth player's colours not counted, the bands' compare skipped, the bands'
   generation not advanced, half compared, half kept, a skipped conversion; for players and
   missiles, HSTART one pixel off, the pair colours swapped, no fifth player, the missile bits'
   order, the scan past the missiles, the double width's right half, the missile beside a half
   dropped, player 3 left over player 2's half, the missiles left over player 3's, main
   code's cycle rule,
   the kept sprites' moves, the keep without the PM marks; for PRIOR `$18`, no mask (the frame
   drawn as `$11`), the mask a pixel off, masked sprites kept when the planes change, and kept
   in another list after them; for the timing model, WSYNC's cycle, the refresh,
   the players' DMA, the LMS fetch, mode 2's early DMA, HSCROL's load, WSYNC's release, the draw
   cycle; for HSCROL, the screen byte, the delay, the delay's changes not listed, the edge
   mask; for VSCROL, the region's first mode line's lines and its end's, VSCROL left out of the
   signature, a VSCROL band let through. The region's first mode line is blank on every love
   screen frame of random-121 (its 40 bytes at `$B8A0` are 0), so its rows v–7 (against 0–7 −
   v) are DERIVED (`antic.c`'s `dctr`) and unexercised. No test frame has a DLI's display-list jump, so a jump's line (from the next line) is
   unexercised, nor a band of PRIOR alone (the game's DLIs do not write it), so PRIOR's place
   among the band lines' colour registers is too, nor a band that changes DMACTL, GRACTL,
   PMBASE or PRIOR with players or missiles on show, so the sprites' following of them is too
   (a plant that ignores those bands passes).

MEASURED: the loading screen and the title, 80,640 pixels each, the title's 92 of them players
and missiles, with DLIs at scanlines 75, 91, 119 and 209 and the copper's on them: no
difference. The players' and missiles' states, every pixel of the frame: pm-attract (the
title), pm-keys and pm-121-wide (the alley, 25 DLIs), pm-106, pm-121-miss and pm-347 (rooms with
HSCROL), pm-275, pm-347-overlap and pm-347-weeds (the fishbowl, PRIOR `$18`, 24 DLIs: missiles
over players, and 10 pixels of fish under PF0's weeds), pm-438-dish, pm-438-mouse and
pm-204-front (rooms 0 and 1, missiles beside and over a double-width player's half): no
difference, with the A500's steps too; the love screen's pm-121-all, love-121-v0, love-121-v1,
love-121-v3 and love-121-v7 (VSCROL 5, 0, 1, 3 and 7, HSCROL 4, 9, 8, 6 and 0, 22 DLIs, 910 to
990 players' and missiles' pixels): no difference, with the A500's steps too, and each walked
again with VSCROL changed. The message screens: oops-121 (4 DLIs, main code's COLPF2 changes
on 128 lines) and alas-121 (no DLIs, 247 changes, from about 1,100 writes): no difference, with
the A500's steps too. The fishbowl's two frames show the playfield over a player, and
both show the player with that playfield changed. The timing model: all 9,245,574 instructions
of 369,617 DLIs on the reference and the eight tapes on atari800's line and cycle, among them
random-121's 28,556 in frames with a VSCROL region. The A500's steps put 96.4–100% of the writes on atari800's
line per tape, by handler `$5ABA` (the title's) 99.9%, `$76E3` 96.6–97.3%, `$4956` 93.7–96.4%,
`$49F4` 100%, `$8BEF` (the fishbowl's) 99.5%. Every plant fails.

On the A500 (`make test-amiga`, below), the title runs slower than on the Atari (O6), and the
presenter's conversions with it: MEASURED, the longest presenter run (the report's `max`) was
11,755 lines, about 38 frames, in the title's first conversions. Item 25 weighs
the cost.

## Collisions

`collide.cpp` models GTIA's player-player and missile-player registers, P0PL–P3PL and
M0PL–M3PL, which are the only collision registers the game reads ([external
surface](external-surface.md), "Collisions"). Neither donor models them. It is shared with the
host model.

- **As atari800 draws:** a whole scanline once the CPU reaches the line's cycle 28, after the
  instruction that crosses it. The line takes the PM bytes ANTIC fetched at its start, each
  object's HPOS and SIZE, and its colour clocks clipped to `$22–$DD`. Each of a missile's two
  GRAFM bits is 1, 2, 1 or 4 colour clocks wide by SIZEM, with the higher bit on the left. GTIA
  ORs each line's overlaps into the registers until HITCLR clears them.
- **The frame** is the one the presenter is collecting, from one VBI to the next. Its HPOS,
  SIZE, DMACTL, GRACTL and PMBASE by line come from the presenter's input: the top, the DLIs'
  steps placed by the timing model, and main code's HPOS and SIZE writes (`presentPmBegin`),
  as the sprites place them ("The presenter", above). The lines are walked in order, each once:
  - up to each read;
  - to the frame's end at the VBI (`collideFrame`, in `rt_vbi_service` before the swap).

  A read, or HITCLR, from an instruction that starts at or after cycle 28 comes after its own
  line's drawing. HITCLR clears the registers and skips the lines before it.
- **The time of an access:** main code's guest time (T16), `a5 − d6`, less the instruction's
  4 cycles, as a line and a cycle of the NTSC frame.
- **PM memory as ANTIC fetched it.** A translated store into PM memory calls `rt_pm_store`
  first (T9), which logs it ("The access log"). Its resolution, before the next read, finds
  its line (`collideStore`): if the store's row is at or before it, ANTIC has fetched that row
  in this frame, so the byte the store replaces is kept, once a frame. The walk then reads the
  kept byte instead of memory.
  - The resolution marks the page and row stored into (`collideMark`). When the presenter drains the row marks, it saves
    a copy for the collision scan. At the VBI, the pending store's page stays marked in case
    the store reaches memory after the interrupt.
  - Startup and SIOV's sector copies invalidate every page.
- **The walk's cost:**
  - The frame scan starts with the top's HPOS, SIZE and DMA registers. A generation changes
    when the frame restarts, takes its top, or a deferred VBI store changes a collision register
    there. Each subsequent scan in that generation consumes only new position writes and DLI
    notes, including DMACTL, GRACTL and PMBASE writes and jumps. The first 255 notes
    (`PresentInput.noted`) index the collision steps. On overflow, a separate cursor scans the
    unindexed tail once. The fishbowl's DLIs supply about 110 HPOS writes a frame.
  - A frame with player and missile DMA off everywhere is not walked.
  - The cached candidates depend on the objects' combined HPOS extents and widest SIZE values.
    The walk masks them with the latches when it reads them. Each player pair has one latch bit
    that both PnPL registers expose. HITCLR clears the latches and advances the draw boundary.
    It keeps the cached candidates and the PM bytes ANTIC already fetched.
  - A dirty page updates its live occupancy bitmap from the incoming and drained row marks.
    A kept byte replaces that row's live bit in the effective map. A pair keeps its shared
    rows until either map changes. The walk clips those rows to the newly drawn interval.
  - For the first pair with a shared row in that interval, the registers by line are built.
    The pair tests the current bytes on those rows and passes over runs where its objects'
    widest spans do not meet.
  - From the title's pacing wait to HITCLR, the collision bits are unobserved (T9). The
    frame still checks DMA and delivers the DLIs, and PM stores still keep bytes ANTIC fetched.
  - MEASURED on the PAL A500, the VBI walk in the keys window took 10,918 → 7,433 cycles
    per call (198 → 184 calls), and the walk inside a read took 2,031 → 1,726
    (380 → 312 calls). HITCLR took 525 → 520 self cycles (95 → 78 calls).
    [Collision profiles](design.md#reusing-collision-rows)
- **Loud stops:**
  - player or missile DMA on, in the top or after a DLI's write or jump, with double-line
    resolution or a PMBASE other than `$A0`;
  - a PM store, a collision read or HITCLR in an interrupt handler (none on the tapes);
  - a collision read after a title wait and before HITCLR;
  - more HPOS and SIZE writes in a frame than the presenter holds.

  A line with DMA off has no object of that kind. MEASURED on every tape: no line with an
  object on it has DMA off, so GTIA's held GRAF does not arise.

`make test-collide` (`tools/collide_check.sh`):

1. `collide.cpp` and `present.cpp` built for the host with `tests/present_shim.cpp` and
   `tests/collide_shim.cpp`.
2. The reference on every tape (`reference/tapes.txt`) to its last state, with the io, irq, ram
   and dli traces: every chip access, interrupt and RTI, every store into PM memory, and every
   DLI's instructions, in order ([reference loop](reference-loop.md)).
3. `tests/collide_diff.py` replays them into the model, as the A500's delivery makes the calls:
   - the frame's end at each VBI's entry;
   - the latch, the frame's top and each DLI's exact steps at its RTI (`tests/dli_trace.py`),
     from its NMI's end;
   - main code's HPOS and SIZE writes;
   - main code's PM stores before they land, at their scanline;
   - HITCLR and each read at the first cycle of its instruction.

   Each read's value must equal the one atari800 read.
4. The control: HPOSP0 one colour clock right in everything the model is given must make some
   read differ.
5. Plants in `collide.cpp` and `present.cpp` exercise the tapes and direct fixtures:
   - no byte kept;
   - the fetched rows one too many;
   - HITCLR leaving the registers;
   - the missile bits swapped;
   - a player pair's bit set on one side only;
   - the left clip at `$30`;
   - the kept rows left out of the walk;
   - the row scan testing a byte for a long;
   - no page marked by a store;
   - shared rows retained across an occupancy change;
   - the page mark lost across a VBI that preempts a PM store;
   - the collision row marks lost when the presenter drains them;
   - the frame's extents at half width, and a run's span at half width;
   - the kept choice of pairs blind to the writes' extents;
   - the scan's HPOS maximum taken only from a write 64 clocks past it;
   - a run ignoring HPOS changes;
   - main code's early HPOS writes after the display;
   - a DLI's writes a line late.
`rt_pm_store` is `make test-present`'s (`tests/access_entry_diff.py`, "The presenter").

The tapes do not exercise some boundaries, so plants of them do not fail and are not among
them:
- a store into the row of its own line;
- the lines HITCLR skips;
- a DLI that changes DMACTL, GRACTL or PMBASE;
- the draw cycle of a read's own line.

MEASURED on the seven tapes: 59,773 collision reads, 843 of them non-zero, with no difference
(random-121 42,064, random-275 11,252, random-347 3,828, random-106 1,808, keys 812, boot 9,
attract 0). Over the tapes: 15,036 HITCLRs, 1,445,735 PM stores (413,461 bytes kept as fetched)
and 364,087 HPOS and SIZE writes. With HPOSP0 one clock right, 43,184 reads differ. Every plant
fails.

On the A500 (`make test-amiga`, below), the report's `collide` line gives the reads, the
HITCLRs, the bytes kept, the lines tested, and the raster lines of the last and the longest
frame end. The title reads no collision register. 321 bytes were kept, and a frame's end
took 36 raster lines at the quit and 90 at most. The title's dump came at the 512th vertical
blank (item 25).

MEASURED by `make profile`, the two 100-field A500 title+120 windows before and after the pair
selection changes each called the walk 100 times. It averaged 13,210.5 and 9,744.9 inclusive
cycles, with 16 and 13 calls to `pairMeets`. By using the scan's combined bounds, a cache hit
saves three long compares and a byte compare.

## The sound

`sound.cpp` turns POKEY's four audio channels into Paula's four, one for one, at every VBI:
`rt_vbi_present` hands it POKEY's latch (AUDF1, AUDC1 … AUDC4, AUDCTL) as the frame's code and
its VBI left it, with the frame's guest time and main code's volume-only writes in it, and
`Audio.cpp` loads the channels whose voice changed. It is Rescue on
Fractalus's POKEY on Paula, changed to follow atari800's sound engine exactly ([donor
changes](donor-changes.md)). It is shared with the host model.

- **The canonical state.** A channel's sound is a loop of 8-bit samples played at a period,
  from the state POKEY reset, the registers written and STIMER at tick 0 leave: every poly at
  position 0, channels 1 and 2 low, 3 and 4 high. A change of a channel's divider, distortion or
  filter starts its sound over from that state (the phase across it is not kept); a volume
  change does not.
- **The rules are mzpokeysnd's** (atari800 7.2.1's default engine): its poly tables (poly4 and
  poly5 inverted, poly17 with taps 11 and 16), its event rules (poly5's gate a channel event
  late; poly4 and poly17 set the output, the gated kinds only while the gate is open), the
  high-pass latch (the clock channel's event latches the output after the channel's own on a
  common tick) and its dividers (`soundDivider`: AUDF + 4 at 1.79 MHz, (AUDF + 1) × 28 or 114,
  a pair's 16-bit dividers).
- **A sample** covers a window of W machine ticks and is the level's average over it,
  round(127 × (2 × ticks high − W) / W). W is the smallest multiple of the channel's divider
  (with a filter, the greatest common divisor of the two dividers) of 63 ticks or more; its
  Paula period is round(W × 3546895 / 1789772.5), the nearest every time (`soundPeriod`), 125
  at the fewest against Paula's 124; on an NTSC display 2 × W, exact (Paula's clock, 3,579,545
  Hz, is POKEY's twice), 126 at the fewest.
- **The shapes:**
  - a pure tone (AUDC `$A0`/`$E0`) at Paula's rate or below: two samples, its volume baked in
    at AUDxVOL 64, as the donor's (Paula's lower volumes put a PWM raster on every edge);
  - poly4 (`$C0`): 30 samples; poly5 (`$20`/`$60`): 62 from the 32nd event; poly4 gated by
    poly5 (`$40`): 930 from the 32nd event;
  - a filtered channel, or one faster than Paula: windows from tick 0 (a pure tone through the
    filter) or after one period (the others), a loop proved by the state repeating, when it
    repeats within 128 windows; past that a beat loop (O13, below);
  - noise, statistical (O12): poly17 noise (`$80`) is the 8,192-sample table of the poly17
    sequence at the channel's period, its volume × 1/√m when m events fall in a sample;
    poly5-gated noise (`$00`) is the table of its divider's stride mod 31, of 31 tables of
    2,046 samples, each the gate's pattern from the 32nd event with the next poly17 bit where
    it opens.
- **A beat loop** (O13): whole periods of the slower of the channel and its filter's clock, from
  twice the window up to 4 × 128 windows, the one whose distance to a multiple of the other (its
  slip) is least, then whose windows are narrowest; at most 128 windows of floor((i + 1) T / N)
  − floor(i T / N) ticks; from the slower's event whose phase against the other is nearest half
  its divider; played at round(T × 3546895 / 1789772.5 / N) (on NTSC round(2T / N)), the
  nearest but within 10⁻⁴ of a half, where the 16.16 ratio's truncation may give the other
  neighbour. A pure tone through the filter
  has its own path: its level is the parity of the channel's events since the clock's last.
  A filtered noise or poly distortion is at most 128 windows from the 32nd event over its poly
  round (15, 31 or 465 events) where that fits in four times their width, looped: its sequence,
  not the two trains, makes its sound.
- **Volume-only** (AUDC bit 4, O16): the level is the volume, from the write's tick on. Main
  code writes it at a sample rate: the fishbowl's eel shock (`$8CD2`, on a collision of a
  missile with a player) writes AUDC1 `$1F` or `$10` 6,144 times, 95 or 96 cycles apart, a
  pulse train of 64 samples whose width steps every 256 (DERIVED from its loop's cycles; no
  tape plays it). `soundWrite` records main code's writes into or out of it with their guest
  time (512 a frame; past them the oldest go into the state the rest start from). The update,
  right after the VBI's fold, takes the frame's end from the guest time the fold reached
  (`g_vbiFold`) and the next frame's start from guest time after it (`g_guest`, where an
  unpaced VBI set it to real time). Only a frame with `g_soundVo` set renders streams: set by
  `soundWrite`, by a handler's write into or out of volume-only, and by the update where the
  next frame starts volume-only; one byte's test, as the VBI's cycles are taken from main
  code's. MEASURED on the A500 setup (`tools/amiga_boot.sh` at `BOOT_QUITAFTER=900`, five runs
  each; the boot is not deterministic, as the unpaced rule follows real time): the title at
  600–611 vertical blanks, against 594–601 without the streams' work in the VBI. A channel
  volume-only at any time in the frame is a stream: from the frame's start, its last NTSC frame
  (29,868 ticks) at most, or past 512 writes the newest one dropped, windows of 63 ticks at
  Paula period 125, floor(span / 63) rounded down to even and two at the fewest, each sample
  round(127 × (2 × sum − 945) / 945) of the levels' sum over the window, at AUDxVOL 64; past the
  frame's end the level at its end; another mode's level 0. A stream without a write in its
  windows is a constant, which the next frames without writes at its level keep.
- **Loud stops** (none on the tapes): volume-only left in the latch by an interrupt handler,
  poly9 noise (AUDCTL bit 7), an audible low half of a 16-bit pair, a filter on or by a joined
  channel, gated noise faster than Paula's rate, a period beyond Paula's, a loop past 128
  windows without a filter.
- **Paula** (`Audio.cpp`, the donor's `audioInit`, `flush_paula` and `audioShutdown`): the
  buffers (two a channel, one played while the other is built), the noise table and the gated
  tables in one block of chip memory, 79,810 bytes, from before the takeover. The channels
  start silent with the LED filter off (POKEY has none; CIA-A PRA bit 1 saved) and are given
  back as found. A voice with a new waveform restarts behind one DMA-off window for all such
  channels, sized from the slowest long outgoing loop; one with the same waveform takes its
  period and volume live. A stream after a stream is queued live: Paula takes the new AUDxLC
  and AUDxLEN at its loop's end, so each frame's stream plays whole, at least once. A stream
  lasts one NTSC frame at most, less than the Amiga's frame (the PAL frame, and the NTSC frame,
  16.715 ms against the Atari's 16.688), so the buffer the next is built into has given way to
  its successor by then.

`make test-sound` (`tools/sound_check.sh`):

1. The oracle: atari800's `mzpokeysnd.c`, compiled in unchanged with the reference build's
   `config.h` and stepped tick by tick (`tests/pokey_oracle.c`); `sound.cpp` built for the host
   with `tests/sound_shim.cpp`.
2. `tests/sound_divider.c`: `soundDivider` against the engine's divider for every AUDCTL, AUDF
   pair and channel, 67,108,864 cases, every window's period the nearest, and on NTSC exactly
   twice the window, none past 32,767; every beat loop's period of 1–128 windows on both
   standards.
3. `tests/sound_diff.py sweep`: every AUDF of each distortion on each channel at 64 kHz, 15 kHz
   and 1.79 MHz, and the filtered channels against a set of clock dividers, 40,128 states; the
   model's stops counted.
4. The POKEY streams of every tape (refrun's `pokey` trace, [reference
   loop](reference-loop.md)), every distinct state, 11,066; a stop fails.
5. For every audible channel:
   - its window, period, shape, start and volume;
   - an exact shape's samples over three rounds against the engine's windows, and the engine's
     state the same one loop later;
   - noise: the table and the gate (the output holds where the engine's gate holds), and the
     in-band power, the five octaves below Paula's rate / 3.5, within 1.5 dB of the engine's
     level from the 32nd event;
   - a beat loop: its ticks, windows, start and period, every window against the engine's on
     the same ticks, and its in-band power within 3 dB of the engine's level on the loop's
     windows continued past it (sampled alike, so only the splice differs). The sweep counts
     the deviations past 3 dB; the streams fail on them.
6. `tests/sound_stream_diff.py`: volume-only streams on one timeline of machine ticks, the
   model's frames at guest-time offsets that jump as an unpaced VBI's do, and the engine fed
   every write at its tick: the eel shock's writes at its loop's cycles in paced and unpaced
   frames, 400 random frames (sparse and dense writes, past 512 a frame, at windows' edges,
   short frames, past an NTSC frame), and the stop. Each stream's voice and every sample
   exact against the engine's level summed over the window, a kept constant unchanged.
7. Thirty-seven plants in `sound.cpp`, each of which must fail the divider test, the
   volume-only streams, the tapes' streams or the sweep: two dividers, the period's ratio, the
   poly4 sense, the poly5 and poly17 taps, the gate an event early, the filter's latch before
   the event, the pure tone's phase, the volume table, the noise's 1/√m, the noise table, the
   gate ignored, the gated table's stride, the filtered tone's event order and its start
   parity, the beat's slip, start, period and bound; a stream's scale, a write a tick late, the
   NTSC frame's bound, the fewest windows, the start state, the dropped writes' start and the
   ring's head, the latch as the next start, the next frame's start, the kept constant, the
   flag from a write, the flag from the next start state, the interrupt handler's stop; and the
   NTSC period, its longest window, its beat rounding and the PAL beat's ratio.
8. `tests/audc_entry_diff.py`: the AUDC entries cut from `entries.s` on the host 68000 core:
   the latch, `rt_sound_audc` called in main code exactly for a write into or out of
   volume-only, with a5 and the register's index and value, the VBI masked from before the
   latch to after the call, nothing in a handler but `g_soundVo` set for a write into or out
   of volume-only, the registers and the stack kept; and nine plants.

MEASURED, the streams: every exact shape matches. Noise is within 1.03 dB of atari800's
in-band power; the beat loops (1,063 channel states, all pure tones through the filter and
filtered noise) within 2.46 dB, median 0.00, 90% within 0.17. The worst is a 64 kHz pulse train
(dividers 5,404 and 1,820) whose pulse width drifts at about 10 Hz, which 128 windows cannot
hold. The sweep: every exact shape matches, noise within 0.55 dB; of its 18,962 beat loops'
powers, the median is 0.62 dB and 3,814 are past 3 dB (counted). Among those, filtered poly
distortions with slow dividers (5,000 ticks and more) against fast clocks are silent: their
poly round does not fit, and their few events hold the gate closed. The game plays none: its one
filtered poly state is within 0.29 dB.

MEASURED on the A500 setup, outside the game (a render a state, timed by CIA-A's TOD and the
beam, the program from slow RAM under the Workbench screen): a loop takes about 1.4 raster lines
a window. A filtered pure tone's exact loop of 91 windows took 185 lines; its beat loops of
94–128 windows 307–355 lines; filtered noise's 128 windows 534. The game's filtered sweeps
change AUDF every frame (item 25). The report's `sound` line gives the renders, the samples
rendered, the DMA restarts and their raster lines, and the raster lines of the last and the
longest VBI's sound. At the title in the boot check: one render, one restart of 7 lines.

## Input

The platform keeps the input state (`runtime.h`, `rt_in_*`), which `chips.cpp`'s reads and the
keyboard IRQ use (`src/platform/amiga/Input.cpp`, from Rescue on Fractalus's
[donor changes](donor-changes.md)):

- **The joystick** in port 1 is the Atari's stick 0 and trigger. At each VBI, before the OS's
  VBI copies them to STICK0 and STRIG0, `inputPoll` decodes JOY1DAT's quadrature pairs into
  PORTA's low nibble and reads the fire button (CIA-A PRA bit 7) into TRIG0.
- **The console keys** are F1, F2 and F3 (START, SELECT, OPTION), CONSOL's bits 0–2, held while
  the key is down.
- **The keyboard** comes through CIA-A's serial port: `inputStart` takes keyboard.device's
  vector through `ciaa.resource` and `inputStop` gives it back. Each code is acknowledged by the
  handshake (SPMODE for three raster lines, at least 128 µs). A key in the map (`kAtariKeys`:
  letters, digits, RETURN, BACK S, the space bar, ESC, TAB and `- = , . / ;`) sets KBCODE with
  SHIFT's (`$40`) and CONTROL's (`$80`) bits, clears SKSTAT bit 2 while it is held, and raises
  the keyboard's IRQ request while IRQEN enables it. SHIFT clears SKSTAT bit 3. There is no
  BREAK key.
- **The keyboard IRQ** is delivered at the next VBI (above, "The VBI"). The level-2 interrupt
  is masked while the presenter converts at IPL 2, so a key can wait several fields there.
- **The left mouse button** quits (above).
- **The report's `input` line** gives the keyboard IRQs delivered and the input state at the
  stop.

`tools/a500_tape.py` drives an input script (`reference/input/`) on an FS-UAE setup through
`amiga/diag_run.sh`'s `DRIVER` mode: the states of `reference/states.txt` by breakpoint (a `pc`
state) or polled guest RAM (a `ram` state), and each event at its state plus N vertical blanks,
sent to the emulated hardware (`monitor key`, `monitor input`; `JOY1_DEVICE=keyboard` puts a
joystick in port 1). It records the states reached and the program's report, a runtime stop
(`stopped`), and a hang: no continue runs more than 256 vertical blanks, and one with no stop from
the stub within 120 s is recorded `hung` and ends the run (MEASURED: 2 of about 110 runs of 12 at
once on the `a1200-030` setup out of FS-UAE's deterministic mode lost a stop after play, and one
of them ran to its end when run again).

`make test-input` (`tools/amiga_input.sh`) runs four tapes at once, each on its own gdb port,
and then `tools/amiga_input_check.py`. The default setup is `a1200-030`. Set
`AMIGA_SETUP=a500` to run the same checks and controls on the PAL A500.

1. The keys tape (the space bar at play+200 and play+1500) reaches `play`, `pause`,
   `attract-colours` and `resume`, and the program quits with return code 0. MEASURED: at the
   123rd, 326th, 1,303rd and 1,624th vertical blanks, play+203, +1,180 and +1,501, where the
   reference has play+204, +1,177 and +1,503.
2. Its control, without the space bar: no `pause` within play+400.
3. The joystick tape reaches `play` and `cat-right` within play+300 (MEASURED: play+60; the
   reference play+58), and quits.
4. Its control, without the stick: no `cat-right` within play+300.
5. The pacing (T16 point 7): the reference's keys tape run with the budget (refrun `--budget`)
   gives the alley's passes and `$66BA` calls a frame over its alley frames, play to pause; the
   keys run's `rate` line gives the target's over the real time's NTSC frames. The alley must
   drop no cycles (the load under 100%), the passes come within 5% and the `$66BA` calls within
   15%. MEASURED over 204 frames on both: no cycle dropped, 21.61 passes a frame against
   20.84 (+3.7%), and 0.98 `$66BA` calls against 1.08 (−9.4%). The plant scales the passes by
   1.1 and fails.

The rooms' pacing is not in it: the random tapes' input is open loop, and on the target, whose
RANDOM follows its own timing, the game takes another course and reaches no room (MEASURED:
random-106, -275 and -347 miss their rooms on the `a1200-030` setup; the different course is
INFERRED). The rooms are the route's (below).

### Route

The game's route on the `a1200-030` setup (O18): the boot from the ATR, the title, play, a room,
Oops!, a life lost, game over and the title again, at real time, steered closed loop by
`tools/a500_steer.py`. No recorded tape gets there on every build: RANDOM in the VBI reads the
delivery's guest time plus the real time since ("Pacing"), and the VBI lands in main code where
the 68030's speed puts it, so a runtime change moves the windows' openings, the thrown objects
and the dog (MEASURED: the keeps' fix moved random tape 109 from game over at the 2,496th
vertical blank to a life lost at the 1,247th and game over at the 3,071st). The driver instead
reads the cat and the alley from guest memory at every VBI (gdb reads only) and sets the stick
through the emulated hardware, as `tools/a500_tape.py`'s events do:

- **Into a room** (the owner's directions, 2026-12-14): the short bin, then the tall bin, both at
  the cat's start on the left, then the fence, the only way up from the ground. On the fence it
  waits beneath the left inner column while the windows are shut. It approaches the closest
  open window in the bottom row, or in the middle row when the bottom row is shut. The pane's
  byte in the screen at `$B800` is `$40` when open. It holds up through the washing on the first
  clothesline until the cat is in. Knocked to the ground (a thrown object, another cat), it
  climbs again.
- **Oops!:** the stick centred in the room until its time runs out.
- **A life lost, game over:** the cat waits at ground level near the middle of the alley.
  When the dog's X (`$9A2B`) is on screen the cat approaches it, then stops nearby so the
  dog reaches the cat's exact X between input samples.
- **The title again:** the stick centred.

The runs are in FS-UAE's deterministic mode: out of it, when the injected input lands depends on
the host's timing, and two runs differ (MEASURED: a random tape's Oops! at the 2,222nd vertical
blank in one run and the 2,221st in the next). In it a route repeats to the vertical blank
(MEASURED: three runs, the states at the same vertical blanks; reading more of the
guest's memory between frames does not change the course).

`make test-route` (`tools/amiga_route.sh`) runs the route to the title again and the quit, and
`tools/amiga_route_check.py` (which holds the goals) judges it. The default setup is
`a1200-030`. Set `AMIGA_SETUP=a500` to run the same goals, deadline and pacing checks on the
PAL A500.

1. The states reached, then the quit with return code 0; a runtime stop or a hang is the
   program's failure, a goal missed with neither the driver's, its record saying where.
   MEASURED at the VBIs: room 1 at 535, Oops! at 1,106, a life lost at 1,507, game over
   at 2,804 and the title again at 2,932.
2. The speed per row from the `pace` line: the waits, the share that spun (guest time ahead of
   real time) and the cycles dropped, which must be none. MEASURED: ahead at 90.5% of the
   alley's waits, 94.3% of the room's and 99.3% of the title's, with zero cycles dropped.
3. The pacing (T16 point 7): the alley's, the rooms' and the fishbowl's passes an NTSC frame,
   beside the reference's. MEASURED: the alley 21.27 over 1,972 frames and room 1 17.46 over
   546. The reference's rooms give 16.0–18.28 and its alley 18.24–20.84 on its random tapes (`make
   budget`). The rooms' work differs by room and by what happens in them, so these are not a
   matched workload and carry no tolerance; the alley's matched figure is `make test-input`'s.
   The route has no fishbowl. MEASURED in two runs played by hand into it (2026-12-08, not a
   check): 20.1 and 21.0 passes a frame of guest time, against the reference's 19.7 (15–23 a
   frame); on this setup the fishbowl does not keep up: 18.3 million cycles dropped over 2,210
   frames (guest time 72% of real time), and with FS-UAE's CPU at its maximum speed 51%, so
   FS-UAE shows no faster machine there.

Two plants on the record, each of which must fail: a state the route does not reach, and a
dropped cycle in its alley.

## Takeover

Rescue on Fractalus's plumbing ([donor changes](donor-changes.md)). After the DOS work, it saves
the View, the copper's start-up list (`copinit`), DMACON and INTENA, before writing any of them.
Then it turns off copper, bitplane and sprite DMA, leaving only the border colour, black. It
masks the blitter and copper interrupts, replaces the level-3 autovector (VBR + `$6C`; the VBR
only on a 68010 or later) with `rt_level3`, and turns off multitasking with `Forbid`. Exec's
level-3 handler would not do: the delivery needs the interrupt's own frame and every register.
It also wraps the level-1 and level-2 autovectors (`rt_level1`, `rt_level2`): exec's handler
runs as from the interrupt, and returns into `rt_level12`, which on the way back to guest code
(user mode) turns on the VBI and DLI owed meanwhile. It raises the CPU's mask before it tests
what is owed, and keeps it up until the `rte`: a VBI between the test and the `rte` was owed
with nothing left to turn it on, and the VBIs stopped until the next level-1 or level-2
interrupt. `rt_level3` returns at once, writing nothing, when INTENAR's master enable is
clear: main code masks the VBI with INTENA `$4000` around its runtime calls, and a 68040 or
68060 can take an interrupt after that write, while it is still on its way to Paula (posted,
unless the custom chips are mapped serialized, as WHDLoad's MMU maps them). Taken there, the
VBI would fold C's registers for the guest's ("Pacing"). The request stays and comes at the
unmask. Either race fits a 68060 user's report on 0.2 (INFERRED, not reproduced): in the
direct start, never under WHDLoad, the game froze after a while, the picture still and the
audio looping. Neither shows in FS-UAE; `make test-pace` holds both entries on the host 68000
core.
The frame exec's `rte` pops is the CPU's: on a 68010 or later a format word (format 0, the
vector's offset) goes under the PC.

Before the takeover, on a 68010 or later, `cpuAdapt` adapts the runtime to the CPU, whose MOVE
from SR is privileged in user mode. `rt_pm_store`, which main code calls, saves the CCR with it
on a 68000; `cpuAdapt` rewrites that instruction to MOVE from CCR ($40E7 to $42E7), clears the
caches, and sets `rt_cpu_frames` for the format word. Any other first instruction refuses the
run (error 20). The image itself stays 68000 code for the link audit. MEASURED on the
`a1200-030` setup: the 3,000 vertical blanks of `QUITAFTER=3000` run and quit with rc 0, the
supervisor stack the same at each VBI. On a 68020 or later it also turns on `codeWritten`'s
flush (the DLIs' cache, "The cache"); `make test-amiga` runs the title on the `a1200-060`
setup, and a control without the flush, which freezes there.
PORTS stays on exec's chain: FS-UAE's host filesystem needs it (AmigaXDev's hardware reference).
The presenter's display starts after the takeover (`displayStart`): the copper on a blank list
(no planes, every sprite at an empty block), copper, bitplane and sprite DMA, the copper
interrupt.

`handBack` undoes this in the reverse order:

1. exec's level-1 and level-2 autovectors back, then VERTB and the copper interrupt off;
2. the display off;
3. the copper back on `copinit`, run at once, with BPLCON3 set by hand;
4. the autovector restored;
5. DMACON and INTENA as saved;
6. `Permit`, then the View.

## The boot check

`make test-amiga` runs `tools/amiga_boot.sh`:

1. The reference runs to boot-loader, game-entry, present-loading and present-title, NTSC, with
   the io and irq traces and frames 1313–1360 (`--frames`).
2. `amiga/diag_run.sh` runs `amiga/boot.gdb` with `QUITAFTER=600`. It breaks at the first
   instruction of `b_0706` and of `g_932D`; at each, it records A, X, Y, S, D and I and dumps the
   64 KB of guest memory (`a6 − $8000`). At the frame wait's return it records the vertical
   blanks and RTCLOK, and dumps the presenter's copper list on show, its planes and its sprite
   blocks: the loading screen. From the title's first console poll (`$748B`) it breaks at each
   VBI (`rt_vbi_service`, at IPL 3, before the presenter) and dumps the guest memory. The
   title's dump is at the first VBI, from the sixth on, whose presenter converted nothing and
   was not preempted, with the copper list on show requesting 4 DLIs, 4 delivered in each of the
   two frames before, and 4 latched in the input it was built from (a swap after a late VBI may
   freeze fewer): every slot on show is then converted from the memory dumped at that VBI's
   start. At the next vertical sync, the probe dumps the Copper list the hardware has
   latched and the planes and sprites for it. The one-field `monitor profile` captures
   that field's screenshot. Then the probe runs on to the stop.
3. `tools/amiga_boot_check.py` checks the recorded states. Both must be recorded, and at each:
   - the RAM must equal the reference's under the runtime image's rule: a differing byte passes
     only inside a named OS range, written there by the OS;
   - A, X, Y and S must equal the reference's, and D and I its P's.

   The other flags are not compared. The program keeps only the flags live at a leader (T6),
   and `make test-host` compares those.

   From game-entry the game waits for RTCLOK+2 to change, so the run on checks the VBI's
   delivery. The wait must return (`$7343`), and RTCLOK must have advanced there once per
   vertical blank counted, at least once. The game later writes RTCLOK itself, so the count
   ends at the wait. The run must then go on to a stop. The program's report must show RANDOM
   read on the guest clock and the unpaced rule run, and a stop that is not a clock entry. Guest
   time at its last fold may be ahead of the real time of the report (between an unpaced
   screen's VBIs, or before a wait's spin), or behind it by what the clock allows:
   with no wait in the last 4 VBIs, less than two PAL frames; on a paced screen, which the A500
   may not keep pace with (O6), one NTSC frame, the most a wait leaves, plus the real time since
   the last wait. That bound also holds within 5 PAL frames of the last wait, since the unpaced
   rule first sets guest time at the 5th VBI after it.
4. `tools/amiga_present_check.py` decodes each dump (`tools/copper_decode.py`) and compares it
   with atari800's colour bytes through `kAtariPalette`:
   - the loading screen with the reference's frame at game-entry, which must equal
     present-loading's: the screen is still;
   - the title with frames 1313–1360, on the pixels they all agree on (the title cycles colours
     and walks a cat), less what players and missiles cover at present-title and what the A500's
     sprites cover (its cat walks at its own pace). Its screen memory differs from the
     reference's, since its pace and the guest clock's RANDOM do: of each mode line's byte
     columns, only those whose screen byte and the glyph rows it shows are equal in the two
     memories are compared, and the display lists must be equal.

   Each must compare at least 90% of the frame with no difference, with its DLIs on the
   reference's DLI lines, and the title with DLIs delivered. The DLIs are the copper's requests,
   or, where it requests none because the handlers are evaluated, the presented list's DLI
   scanlines, which the probe dumps (`present-<name>-dlilines.bin`); a copper that requests any
   must request them all. The title's
   decoded frame, sprites included, must also equal the A500's real video: the profile's
   screenshot (AmigaXDev's `amigaxdev.barto`), each lowres pixel 2 × 2 at the offset that matches
   best, every pixel equal, at least 90% of the frame's, with sprite pixels among them. Sprites
   are checked in the real video because Denise, not the dumps, decides what the sprite DMA
   shows (AmigaXDev's hardware reference).
5. The controls, each of which must fail:
   - `tabmap`: a cold-start constant the game reads (lives);
   - `sector`: a moved sector shifted by a byte;
   - `coldst`: the loader's COLDST;
   - `x`: the X register;
   - `vbi`: one vertical blank without its RTCLOK tick;
   - `random`: no RANDOM read;
   - `lag`: guest time three PAL frames further behind;
   - the presenter's `shift` (the title a pixel to the left), `colour` (one colour of the loading
     screen changed), `dli` (the title's first DLI dropped) and `sprite` (each sprite
     pixel of the decoded title one to the right, against the real video).

MEASURED: both states equal the reference outside the named ranges. At boot-loader only RTCLOK+2
and page one below S differ. At game-entry RTCLOK, ATRACT, CDTMV1 and page one below S also
differ. The boot makes 255 sector reads, as on the reference. From game-entry the frame wait
returns after 1 vertical blank, RTCLOK +1. The loading screen: 92,160 pixels, no difference. The
title, at the 501st vertical blank after 100 DLIs: 85,898 pixels (93.2%), no difference, its
DLIs, evaluated, on the list's scanlines 75, 91, 119 and 209, as on the reference, with no
copper request; 4,544 pixels were
left out for the different screen memory. Its real video: 349,440 screenshot pixels at offset
(26, 36), 344 of them the cat's sprite pixels (86 in the frame), no difference. At the quit,
guest time was 45,550 cycles behind real time. VCOUNT and WSYNC are not reached, and the report does not count
SETVBV calls; `make test-os` holds the deferred VBI's path.
