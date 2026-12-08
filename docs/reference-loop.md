# Reference loop

The original under atari800 is the ground truth (AGENTS.md). `refrun` runs it headless and
deterministically: it boots the user's ATR, applies a scripted input per frame, stops at named
states and dumps them, and traces what the translator and the runtime need.

## Build

`make atari800` runs `tools/atari800/build.sh`:

- It verifies the atari800 7.2.1 source tarball against `manifest/tools.tsv` (the same SHA-256
  as Homebrew's formula) and extracts it into `build/atari800/`.
- It applies the patches in `tools/atari800/patches/ORDER`, configures the `libatari800` target
  with `--enable-newcycleexact` (the standard emulator's default; the library's is off), and
  builds `libatari800.a` with `-DALLEYCAT_HOOKS`.
- The configure script appends `-Werror`, which newer clang trips over (a `ULONG` macro
  redefinition in `libatari800.h`), so `CFLAGS` is passed without it.
- It links `tools/atari800/refrun.c` into `build/atari800/refrun` and writes
  `build/atari800/refrun.cfg`.

The patch, `0001-alleycat-reference-hooks.patch`, adds (all under `ALLEYCAT_HOOKS`):

| Hook | Where | Fires |
|---|---|---|
| instruction | `CPU_GO`, before each opcode fetch, registers flushed as the monitor's break does | every instruction |
| interrupt | `CPU_NMI`, `CPUCHECKIRQ`, BRK | NMI, IRQ and BRK entry, before the push; at an IRQ the registers are flushed first (`ALLEYCAT_IRQ_REGS`), so A, X, Y and S are current |
| chip read and write | `MEMORY_HwGetByte` (reads with side effects only), `MEMORY_HwPutByte` | every CPU access to the hardware pages |
| code write | `MEMORY_dPutByte`, `MEMORY_PutByte` (as inline functions) | a RAM store to a byte marked as executed |
| RAM writer | the same inline function; `CPU_NMI` and `CPUCHECKIRQ` | every RAM store records the storing instruction's PC, or a marker for an interrupt entry push |
| RAM store | the same inline function | `ALLEYCAT_ram_write_hook`, when set, with every RAM store's address and value |
| display list | `ANTIC_Frame`, after each display-list fetch | every instruction ANTIC fetches: its address, the instruction and its operand |
| RANDOM seed | `POKEY_Initialise` | replaces the host-time seed |
| cycles | `CPU_GO`, after each instruction | the cycles `CPU_GO` charged the instruction (`ANTIC_xpos` after minus before) |
| CPU cycle counters | `CPU_GO` entry and return | `ALLEYCAT_go_cycles` sums every call's `ANTIC_xpos` advance, and `ALLEYCAT_wsync_cycles` the part that resumes a WSYNC halt |
| scanline | `antic.c`, after each scanline is drawn, on both draw paths | `ALLEYCAT_line_hook` with the scanline drawn: GTIA's registers and its player and missile coverage for that line |

atari800's library build is not cycle-exact: configure's `libatari800` branch sets
`WANT_NEW_CYCLE_EXACT` but never defines `NEW_CYCLE_EXACT` (`config.h`: `#undef`). ANTIC draws a
whole scanline at once, when the CPU reaches the line's cycle 28 (`SCR_C`), after the instruction
that crosses it, so a register written later on the line shows from the next one. The machine
cycle the traces give for an access is its instruction's end, since `CPU_GO` adds an
instruction's cycles as it dispatches it.

Rescue on Fractalus drove atari800 through its FIFO monitor and captured states by hand
([donors](donors.md)); refrun links the emulator as a library instead, so every stop is a
predicate on the running machine.

## Machine

- Atari 800 with 48 KB (`-atari`), built-in AltirraOS (`-800-rev altirra`, O7), no cartridge.
- NTSC by default, the original's (O6); `REF_VIDEO=pal` selects PAL.
- `-nopatch`: the OS's own SIO code loads the disk at real serial timing, so the traces show
  the OS SIO path the game's loader uses.
- `-nortime`: no R-Time 8 cartridge, which would expose the host clock.
- `refrun.cfg` holds only `SCREEN_SHOW_IO_ACTIVITY=0`, so no disk LED is drawn into the frame.
  refrun refuses to start without a config file, because atari800 would then read the user's
  `~/.atari800.cfg`.
- The ATR is checked against `manifest/originals.sha256` and copied into the run's output
  directory, which is recreated for every run; the emulator mounts the copy.

Determinism: POKEY's RANDOM position is the only host-dependent state found in the source
(`time(NULL)` in `POKEY_Initialise`). The seed is `--seed` (default 0). The ATX weak-sector
`rand()` in `sio.c` does not apply to an ATR, and the sound dither in `mzpokeysnd.c` never
reaches guest state. `make test-ref` checks the result.

## refrun

```text
refrun --atr FILE --out DIR --states FILE --stop NAME[,NAME...] --config FILE
       [--input SCRIPT] [--video ntsc|pal] [--seed N] [--max-frames N]
       [--trace pc,irq,io,code,host,pm,ram,dli,pokey,readtime]
       [--survey SPLIT] [--budget SPLIT --budget-table FILE [--budget-display FILE]]
       [--frames FIRST:LAST]
```

`tools/atari800/ref_run.sh OUTDIR STOPS INPUT [refrun options]` adds the ATR check, the fresh
copy, the states file and the config (`-` for no input).

`--frames FIRST:LAST` writes every frame of the range as `OUTDIR/frames/NNNNN.bin`, GTIA's
colour bytes, one a pixel, 384 × 240, with its `NNNNN.pm` (below, `pm.bin`), and runs on to LAST
even when the stops are reached first. `make test-amiga` compares the title on the A500 with frames 1313–1360 ([runtime](runtime.md),
"The presenter").

`--survey SPLIT` (`tools/atari800/survey.c`) writes `OUTDIR/survey.txt`, the external-surface
survey of the whole run. Records before the state SPLIT is reached are phase 0, the rest
phase 1. [External surface](external-surface.md) describes it, and `tools/survey.py` reads it.
For the [static map](static-map.md) it also records each instruction's bytes at its first
execution, each code write's old and new byte, and every traced control-flow edge out of RAM
code (`edge`: a taken branch, jump, call or return; not an interrupt entry or an RTI).
`translator/map.py` reads those records.

`--budget SPLIT --budget-table FILE` (`tools/atari800/budget.c`) writes `OUTDIR/budget.txt`, the
CPU budget of every frame. FILE gives the idle code and the main-loop heads
(`reference/budget.tsv`); phases are as for `--survey`. The [source
inventory](source-inventory.md) ("CPU budget") describes it, and `tools/budget.py` reads it.
It also writes the game phase's profile: per screen, class and address of game code, the
instructions run and the branches taken. `--budget-display FILE` (`annotations/display.csv`)
adds each frame's count of the 8-byte granules the CPU stored into, per kind of display range.
`make budget` (`tools/budget.sh`) runs every tape with both in NTSC and PAL, with its
self-checks and controls; `make feasibility` weighs the profiles ([design](design.md),
"Feasibility").

### States (`reference/states.txt`)

One state per line: `name kind args [after=NAME]`; `#` starts a comment.

| Kind | Arguments | Reached |
|---|---|---|
| `pc` | `ADDR [N]` | before the Nth execution of ADDR (default 1), counted from the prerequisite |
| `frame` | `N` | at the start of frame N |
| `ram` | `ADDR OP VALUE`, OP `=`, `!=` or `&` | before the first instruction at which the byte satisfies it |
| `write` | `ADDR = VALUE` | before the instruction after the CPU writes VALUE to that chip address |

`after=NAME` arms a state only once NAME is reached; a `pc` count starts there. Every state
in the file is tracked, so prerequisites and input can refer to it; only the `--stop` states
are dumped. The run ends when every requested state is reached.

### Input scripts (`reference/input/`)

One event per line: `WHEN CONTROL VALUE`, applied at the start of a frame. A control keeps
its value until changed. WHEN is a frame number or `STATE+N` (N frames after the frame in
which STATE was reached); events apply in file order.

| Control | Values |
|---|---|
| `joy0` | `centre`, `up`, `down`, `left`, `right`, `upleft`, `upright`, `downleft`, `downright` |
| `trig0`, `start`, `select`, `option`, `shift`, `control` | `down`, `up` |
| `key` | `none`, or an atari800 key code (`$xx`, `akey.h`), held while set |

### Exit codes

| Code | Reason |
|---|---|
| 0 | every requested state reached |
| 2 | the frame limit came first (`--max-frames`, default 6000); the unreached states are listed |
| 3 | bad arguments, an unknown state name, a bad states file, no config file |
| 4 | the emulator failed to start, or stopped on a CPU crash or BRK |
| 5 | bad input script |
| 6 | the output cannot be written |

Each reached state prints `refrun: stop NAME reason=KIND frame= line= cycle= instructions= pc=`.

### Output

Per requested state, in `OUTDIR/NAME/`:

| File | Content |
|---|---|
| `ram.bin` | the 64 KB the CPU addresses, as `MEMORY_mem` holds it. `$D000–$D7FF` there are not the chip registers, and `$C000–$CFFF` is unmapped on the 800 |
| `writer.bin` | the last writer of each of the 65,536 bytes, u32 little-endian: the storing instruction's PC, `$1FFFA` (the NMI entry push), `$1FFFE` (the IRQ entry push), `$20000` (the emulator) or `$FFFFFFFF` (never written) |
| `cpu.txt` | PC, A, X, Y, S, P at the stop, before the instruction at PC |
| `chips.txt` | the last value the CPU wrote to each GTIA, POKEY, PIA and ANTIC register, over all its mirrors; then the emulator's live state (the display-list counter, NMIST, collisions, IRQST, AUDF/AUDC, PIA ports) |
| `info.txt` | the state, the reason, frame, line, machine cycle and retired instruction count |
| `frame.ppm` | the first frame drawn wholly after the state (a `frame` state: that frame), 384 × 240 |
| `frame.bin` | the same frame as GTIA's colour bytes, one a pixel: what the presenter's checks compare against |
| `pm.bin` | the same frame's players and missiles, a record per scanline 8–247 from the line hook: 32 bytes of registers as GTIA drew the line (GRAFP0–3, GRAFM, HPOSP0–3, HPOSM0–3, SIZEP0–3, SIZEM, COLPM0–3, COLPF3, PRIOR, ANTIC's DMACTL, GRACTL, VDELAY, the CPU's writes on the line before it was drawn as bits, COLPF0–2, COLBK; the layout is in `refrun.c`), then GTIA's coverage, a byte a colour clock from colour clock 32, bits 0–3 players 0–3 and 4–7 missiles 0–3 |
| `coverage.bin` | (`--trace host`) the execution count of every address so far, as the run's `coverage.bin`; a state reached at an instruction is before it, so that instruction's own execution is not counted |

Per run, in `OUTDIR/`: `run.txt` (the configuration), `coverage.bin` (the execution count of
every address, 65,536 little-endian u32), and the traces `--trace` selects:

| Trace | File | Record |
|---|---|---|
| `pc` | `trace-pc.bin` | 12 bytes per instruction: frame u32, line u16, machine cycle u16, PC u16, opcode u8, 0 u8 (little-endian; about 146 MB to the play state) |
| `irq` | `irq.log` | `nmi`/`irq`/`brk` with the retired instruction count, frame, line, cycle, the interrupted PC, the vector, NMIST and IRQST; `rti` with the count, frame, line, cycle and PC of each RTI |
| `io` | `io.log` | `r`/`w` with the instruction count, frame, line, cycle, PC, chip address and value |
| `pm` | `pm.trace` | each scanline with a player or missile on it: frame u32, line u8, and `pm.bin`'s 32 register bytes |
| `ram` | `ram.trace` | PM memory (`$A000–$A7FF`, PMBASE `$A0`) at the start, 2,048 bytes; then every CPU store into it, 16 bytes each: the instruction count u32 (as `io.log`'s), frame u32, line u16, machine cycle u8, value u8, address u16, the storing instruction's PC u16 (little-endian; `make test-collide`) |
| `dli` | `trace-dli.bin` | 12-byte records (little-endian): a frame's start (type u8 2, 0 u8, 0 u16, frame u32, 0 u32); each display-list instruction ANTIC fetches (type 1, IR u8, its address u16, line u16, machine cycle u16, operand u16, 0 u16); and every instruction from a DLI's NMI to its RTI (type 0, opcode u8, PC u16, line u16, the machine cycle it starts at u16, X u8, Y u8, 0 u16); the memory reads of the DLI instruction before (type 3, the byte u8, address u16); each store into a byte some DLI has read so far, before it lands (type 4, 1 u8 in an interrupt else 0, address u16, line u16, machine cycle u16, the byte before u8, the byte stored u8); and the VBI's NMI (type 5, 0 u8, 0 u16, line u16, machine cycle u16). Not with `ram` (`make test-present`, `make test-collide`, `tests/dli_trace.py`, `tests/keep_diff.py`) |
| `readtime` | `dli-reads.txt`, `dli-reads.log` | every memory read a DLI makes (chip registers and the stack aside, a pointer's bytes included) against the memory at the RTI of the VBI before it, with the DLIs' own stores since applied: per instruction its reads and the differing ones, and the DLIs in all; each differing read with its frame, line, PC, address, the instant's byte, the byte read and the byte's last writer (up to 200,000; `tools/dli_readtime.sh`, T17) |
| `pokey` | `pokeyrec.dat` | atari800's own POKEY recorder (`-pokeyrec`): 9 bytes a frame, AUDF1, AUDC1 … AUDF4, AUDC4, AUDCTL, sampled every 262 scanlines (312 in PAL) (`make test-sound`) |
| `code` | `codewrite.log` | a RAM store to an already executed byte: count, frame, line, cycle, PC, address, old and new value |
| `host` | `host-sync.txt` | the host run's sync log (`make test-host`): one line per NMI, IRQ, BRK and requested state, in order, with the guest PC, `visit` (the ordinal of that PC's execution since the previous line), A, X, Y, S, P, the instructions retired before it, the frame, and the CRC-32 of each 4 KB block of `$0000–$BFFF` with page one zeroed. An interrupt is before the instruction at PC, and so is a state reached at an instruction, which starts the next line's count with that PC at 1 |
| `host` | `host-io.bin` | every CPU chip access in order, 10 bytes each: instruction count u32 (retired before it), PC u16, address u16, read 0 or write 1 u8, value u8 (little-endian) |
| (`--budget`) | `budget.txt` | per frame: machine cycles, the CPU's cycles, the carry past the frame's end, NMIs, IRQs, DMACTL seen, cycles and instructions per class, main-loop passes; then the instruction mix per phase and class, and any self-check record |
| (`--survey`) | `survey.txt` | one record per line: executed PCs per interrupt context with their first bytes, memory operands in OS RAM and ROM, chip accesses with their values and scanlines, OS transfers, decimal mode, code writes with their values, the traced control-flow edges, the RAM read before it is written, and each distinct display list ANTIC fetched in a frame |

The line is ANTIC's scanline; the machine cycle is the colour-clock cycle within it
(`ANTIC_XPOS`, 0–113), so cycles stolen by DMA are counted.

## The boot tape

`make ref-boot` runs `reference/input/boot.txt` (START 90 frames into the title) to the four
boot states, with dumps in `tmp/ref/boot/`. MEASURED:

| State | Definition | NTSC frame | PAL frame |
|---|---|---|---|
| `loading-screen` | the OS VBI writes DLISTH `$BE` (the loading display list at `$BE54`) after SDLSTL and COLOR0 are set | 60 | 51 |
| `game-entry` | the first execution of `$932D` | 1302 | 1092 |
| `title` | the first execution of `$748B`, the title's CONSOL poll loop, after `game-entry` | 1312 | 1101 |
| `play` | the first execution of `$6B73`, the alley's per-frame P0PL read, after `title` | 1412 | 1200 |

Also MEASURED on this tape (NTSC, to `play`):

- The VBI writes the loading display list to ANTIC at frame 60, four frames after the loader
  sets SDLSTL. The OS skips its shadow copies while SIO is critical.
- 1,394 VBIs, 430 DLIs and 35,100 IRQs (the serial transfer); no BRK.
- Six writes to executed bytes, all by game code once play starts: `$3C29–$3C2A` (from
  `$3B4A`, `$3B4F`) and `$6FA7`, `$6FA8`, `$6FAC`, `$6FAD` (from `$6F91`–`$6F9E`).
- The title loop runs at least 12,000 frames without input and never reaches `$6B73`.

`reference/states.txt` also names `boot-loader` (`$0706`) and `mover` (`$0400`), which
`make test-image` uses ([runtime image](runtime-image.md)), and the frame states
`present-loading` (frame 120, the loading screen 60 frames up) and `present-title` (frame 1320,
the title 8 frames in), which `make test-present` and `make test-amiga` use ([runtime](runtime.md),
"The presenter"), and `present-alley` (frame 1560 of the joystick tape, the alley after the
stick), which `make test-amiga`'s alley check uses ([runtime](runtime.md), "The keeps"), and the `pm-` frame states on the tapes, where players and missiles are on
show, which `make test-present` reaches with each tape's input.

`reference/input/joystick.txt` starts the game with the trigger (title + 90 frames) and holds
the stick right from play + 20 to play + 120. MEASURED: play at frame 1409, and `cat-right`
(`$9987`, HPOSP0's source, past `$7F`) at play + 58. Without the stick the cat walks in to `$78`
by itself and passes `$7F` only at play + 1140, so `cat-right` within 300 frames of play needs
the stick. `tools/a500_tape.py` runs the same scripts on the A500 setup ([runtime](runtime.md),
"Input").

## The tapes

`reference/tapes.txt` lists every tape: its input script, the states it must reach and its
frame limit, all NTSC. `make ref-tapes` (`tools/atari800/ref_tapes.sh OUTDIR [NAME...]`) runs
them, with dumps in `tmp/ref/tapes/<tape>/<state>/`. `REFRUN_OPTS` adds refrun options to
every run, and `REF_VIDEO` selects PAL.

| Tape | Input | States |
|---|---|---|
| `boot` | START 90 frames into the title | `loading-screen`, `game-entry`, `title`, `play` |
| `attract` | none | `attract-early` (frame 2400), `attract-late` (frame 7200) |
| `random-106` | seed 106, 530 frames of play | `room-0` (frame 1928) |
| `random-347` | seed 347, 1,030 frames | `room-4` (2266), `room-5` (2428), `fishbowl-idle` (4400: the fishbowl's own loop, the cat idle since the tape's end) |
| `random-275` | seed 275, 3,930 frames | `room-3` (3248), `room-6` (4466) |
| `random-121` | seed 121, 10,900 frames | `life-lost` (1904), `room-1` (2284), `room-won` (4436), `love-screen` (4840), `oops` (6420), `game-over` (12297), `title-again` (12434) |
| `keys` | the space bar at play+200 and play+1500 | `pause` (1613), `attract-colours` (2586), `resume` (2912) |

The `random-*` scripts are the output of `tools/atari800/random_tape.py SEED UNTIL` (its
header line names both). The policy is open loop: after START it holds a random joystick
direction, with the trigger pressed one time in three, for 5–60 frames at a time, from play+4
to play+UNTIL, then releases both. So a seed alone fixes a tape.
`tools/atari800/tape_search.sh OUTDIR FIRST LAST FRAMES` runs a range of seeds through refrun
and prints the frame at which each reaches each room, message and life state. Over seeds
1–400 of 30,000 frames it found rooms 0, 1, 3, 4, 5 and 6 (17, 70, 12, 56, 27 and 28 seeds),
the bonus screen (4), the love screen (2) and the message (145). No seed reached a room number
of 7 or more (the `room-7` and `room-8-up` states). The random-106, -121, -275 and -347 seeds
together reach every screen. `reference/input/random-438.txt` (seed 438, 8,000 frames: play at
1412, room 0 at 8525) and `random-204.txt` (seed 204, 4,300 frames) are the presenter's own and
not in `reference/tapes.txt`, so the every-tape suites do not run them. They put a missile on a
double-width player's lines: in room 0 missile 0 beside the dish (player 2) and missile 2
beside player 3 (`pm-438-dish`, `pm-438-mouse`), in room 1 missiles over player 3's right half
(`pm-204-front`; `make test-present`, [runtime](runtime.md), "The presenter").

MEASURED on these tapes (states, dumps and frames; the screen contents described from the
frames are INFERRED):

- **Attract mode:** the title is the attract mode. Left alone it animates (a cat walks the
  fence, the credits and colours cycle) and never starts play: no demo runs, and `$6B73` is not
  reached in 12,000 frames, with the boot tape as the control.
- **The rooms:** the cat reaches a room through an open window. `$02A7` holds the room number
  and the set-up code at `$1C2A` dispatches on it, with `$9A52` selecting the love screen
  first. Each room state's dump holds its `$02A7` value, and the love screen's `$9A52` is 2. Room 4 holds a fishbowl, and jumping into it gives room 5; the other rooms are entered
  from the alley.

  | State | `$02A7` | First PC | Screen |
  |---|---|---|---|
  | `room-0` | 0 | `$1D33` | a dining room: table, chairs, lamp, picture |
  | `room-1` | 1 | `$1DE9` | the cheese and the mice |
  | `room-3` | 3 | `$1D7B` | sleeping dogs and their bowls |
  | `room-4` | 4 | `$1DBC` | the birdcage, and a fishbowl on the table |
  | `room-5` | 5 | `$85B9` | inside the fishbowl, from room 4 |
  | `room-6` | 6 | `$1E7E` | the bookshelf |
  | `love-screen` | 2 | `$1C55` | hearts, with Felicia at the top; the window after a won room |
  | `room-won` | | `$36DF` | the bonus screen after a room is won (after room 1 on this tape) |
  | `oops` | | `$389C` | the Oops!/Ouch! message when the cat fails (on this tape, on the love screen) |
  | `rainbow` | | `$38C6` | the message screen's colour loop set up: COLPF2 at VCOUNT plus `$99C4` on every line, the cat faces' moving rainbow (on this tape, frames 4510–4604) |

- **Lives:** `$02A5` (3 at play). On `random-121` the first life is lost in the alley, before any
  room. After the last, the alley shows "0 CAT" and the title returns 137 frames later with the
  new high score.
  `$748B`, the title's CONSOL loop, also runs in that pause, so `title-again` is the first
  execution of `$5777`, which runs on the title and not in play.
- The game uses two undocumented opcodes: LAX abs (`$AF`) and LAX abs,Y (`$BF`), the room
  set-up's at `$1C2F` and `$1D1B` among 33 sites ([external surface](external-surface.md)).
- **The pause:** the space bar pauses play. The OS keyboard IRQ puts `$21` in CH, and `$725F`
  reads it. The pause sets ATRACT to `$7C`, so the OS attract colours start 973 frames later
  and change the picture. A second press resumes play.

## Checks

`make test-ref` (`tools/atari800/test_refrun.sh`):

1. Two boot runs: the six dump files of each of the four states, and `coverage.bin`, are
   byte-identical (25 files).
2. Control: START 60 frames later changes the `play` dump, but not the `loading-screen` dump.
3. Control: without input, `play` is not reached in 3,000 frames (exit 2).
4. An unknown state name fails (exit 3).
5. PAL reaches the four boot states.
6. Control for 1: seed 1 changes the `play` dump, so the fixed seed is what makes the runs
   repeat.
7. Every other tape of `reference/tapes.txt` reaches its states twice, with byte-identical
   dumps (six files per state) and `coverage.bin`.
