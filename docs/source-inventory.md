# Source inventory

## The original (O1)

| File | Bytes | SHA-256 |
|---|---|---|
| `Alley_Cat_1983_Synapse_Software_US_k_file.atr` | 33,040 | `36d0b662bb2b068a18c26d4f903438d549a4635c3251fcbe04d3c1ae427b24a6` |

Source: the Internet Archive item `a8b_Alley_Cat_1983_Synapse_Software_US_k_file`; `make fetch`
downloads it into ignored `ref/`, and `make inspect` verifies the hash and prints the facts below.

MEASURED (`make inspect`):

- ATR, 128-byte sectors, 258 sectors (33,024 bytes) in the body. The header's size field says
  66,048 bytes, twice the body; readers must use the body length.
- Boot record: flags `$00`, 3 boot sectors loaded at `$0700`, init `$0714`, boot code run at
  `$0706`.
- Sectors 4–258 (32,640 bytes) hold an Atari DOS binary-load stream: 155 segments (31,970
  bytes) lie within the disk and end at stream byte 32,594. The 46 bytes after them parse as
  a header for `$A5D2–$DD01`, which runs past the end of the disk. There is no INITAD; RUNAD is
  `$0400`. Low-memory segments: `$02C4–$02C8` (twice), `$0230–$0231`, `$0400–$0449`,
  `$02E0–$02E1`. The rest span `$1F00–$BFFF`.

MEASURED by `make test-image` ([runtime image](runtime-image.md)):

- The three boot sectors are a k-file loader. It reads the stream from sector 4 onwards and
  ends it at a byte count stored in the boot sector, 32,594 bytes: the end of the 155
  segments. The 46 trailing bytes are never read. RUNAD is applied as DOS would.
- A loading screen comes first. COLOR0–4 are cleared, a display list at `$BE54` (blank
  lines, ANTIC mode 8 with LMS `$BECB`, then mode 2 and mode 7 lines, JVB; DERIVED from the
  bytes) is installed through SDLSTL `$0230`, and the colours are set again.
- RUNAD `$0400` copies `$1F00–$A3FF` down to `$1B00–$9FFF`. It then sets PMBASE `$A0`, GRACTL
  `$03` and SDMCTL `$3E` (players and missiles, single-line resolution) and SKCTL `$03`,
  and jumps to `$932D`.
- So the program that executes is the relocated image, not the file. Two resident images run:
  the boot loader (with the `$0400` mover) and the game after the move. The game's image is
  the RAM at `$932D`, which the reference dumps and the check reproduces from the ATR.

## Machine and services

- CPU: 6502 (6502C/SALLY), 1.79 MHz NTSC.
- Chips: ANTIC (display lists, DMA, VBI/DLI), GTIA (colour, players/missiles, collisions,
  console keys, triggers), POKEY (audio, keyboard, random, timers, serial), PIA (joystick ports).
- OS: the entry points, vectors and shadow registers the game uses are in the [external
  surface](external-surface.md).

## Reference emulator

atari800 7.2.1, built from the pinned source with the in-repo patches as `refrun` (`make
atari800`): an Atari 800 with 48 KB and AltirraOS, NTSC, the OS's own SIO. The configuration,
the named states and the measured boot timing are in [reference loop](reference-loop.md).

## CPU budget

MEASURED by `make budget` (`tools/budget.sh`): every tape of `reference/tapes.txt`, in NTSC and
in PAL, with `refrun --budget game-entry` ([reference loop](reference-loop.md)), merged by
`tools/budget.py` into `tmp/budget/report.txt`. Figures are for the game phase (after `$932D`).

**Method.**

- Each frame's machine cycles are DMA plus the CPU's cycles.
- The CPU's cycles are split by class:
  - `busy`: main code outside idle code;
  - `wait` and `delay`: the idle code of `reference/budget.tsv`;
  - `vbi`, `dli` and `irq`: game code in those interrupts;
  - `os`: OS ROM code;
  - `entry`: the 7-cycle interrupt entries;
  - `halt`: WSYNC halts.
- *Work* is every class but wait, delay and halt. The *busy share* of a frame is its work over
  its CPU cycles, which are the cycles ANTIC DMA leaves.
- Each instruction's cycles are those atari800 charged it. Two self-checks hold on every run:
  - every instruction's charge equals the NMOS 6502 timing that `tools/atari800/budget.c`
    derives from its mode, page crossing and branch outcome;
  - every frame's classes add up to the CPU's cycles.
- The game phase's profile (the instructions run and branches taken per screen, class and
  address, which `make feasibility` weighs) adds up to the frames' instructions per screen and
  class.
- Four controls each fail the check: a dropped page-crossing cycle, dropped NMI entries,
  a table that marks a storing call as idle, and the DLI class dropped from the profile.
- In the 387 frames with ANTIC DMA off, DMA is exactly 9 refresh cycles per line.
- The budget only observes: the boot dumps equal a run without it.

**Idle code.** These are DERIVED from the code; the check MEASURES that idle code stores
nothing:

| Kind | Range | Exit |
|---|---|---|
| wait | `$55CF–$55D2`, `$733F–$7342` | RTCLOK+2 changes (the OS VBI) |
| wait | `$72C2–$72C8` | `CH` = `$21`, the space bar (pause) |
| wait | `$7491–$7497`, with its call to `$7486` | no console key held |
| delay | `$55FE–$5604`, `$560C–$560E` | X counts down from `$9800`; at VCOUNT `$41` each turn calls `$66BA` (not idle) |
| delay | `$1E41–$1E43` | X counts down from 4 × `$9800` less a per-room bias (`$1EB7`) |

**The game is paced by main-loop passes, not by frames.**

- **Main loops:**
  - The alley's main loop at `$55E3` calls eight routines, then runs its delay loop.
  - The rooms' main loop at `$1E31` is built the same way.
  - The title's main loop at `$5726` has no delay at all.
- **Pass counters:** five of the alley loop's routines act only every so many passes. Each
  counts them with its own counter (DEC, then a branch on minus): `$9913`, `$9A2A`, `$99E2`,
  `$9A3B` and `$9A42`, which only main code writes.
- **The other three routines:**
  - the pause check `$725F` and the console check `$7499` run on every pass;
  - the collision read `$6B62` runs once per frame, gated by `$9826`, which the alley VBI
    clears (`$5CF1`).
- **Speed setting:** `$9800` is 20 in play (26 at the title); the only executed absolute store
  to it is at `$54B6`.
- So the game's speed is the number of passes per second, which the 6502's cycles set. The
  VBI paces only the sound (its POKEY writes), RTCLOK and the collision read. DERIVED from the code; the
  writers' contexts are MEASURED.

**NTSC** (59.92 Hz, 29,868 machine cycles a frame; 23,679 game frames). Figures are means per
frame, with the 95th percentile and the maximum:

| Screen | Frames | DMA | CPU | Busy share | Work instructions | Passes a frame (a second) |
|---|---|---|---|---|---|---|
| alley | 10,718 | 12,323 | 17,545 | 66.7% (p95 72.8%, max 97.1%) | 3,163 (max 4,556) | 18.7, 1–35 (1,121) |
| rooms | 3,828 | 12,339 | 17,529 | 73.9% (78.7%, 95.6%) | 3,674 (4,745) | 18.2, 2–27 (1,091) |
| title, attract | 6,431 | 9,621 | 20,247 | 100.0% | 5,492 (5,551) | 231.8 (13,892) |
| pause | 1,523 | 5,126 | 24,742 | 5.6% | 367 | — |
| other (screen changes, bonus, love screen, Oops!) | 1,179 | 11,564 | 18,304 | 99.1% | 5,719 (8,853) | — |
| all | 23,679 | 11,091 | 18,777 | 74.6% | 3,825 (8,853) | |

**Where an alley frame's 17,545 CPU cycles go:**

| Class | Cycles |
|---|---|
| busy | 8,055 |
| delay | 5,575 |
| DLI | 1,889 |
| OS NMI code (the dispatch, VBI stages 1–2, XITVBV) | 1,231 |
| game VBI | 347 |
| halt | 244 |
| entry | 182 |
| wait | 22 |

A room frame spends 10,502 cycles busy and 4,462 in delay.

- **The title's busy share is 100%.** Its loop polls the trigger, the stick and the console
  keys, and runs an attract step every 81 passes (`$9913` from `$50`). So its "work" is
  polling, but polling that sets the attract mode's speed.
- **The highest shares** are single frames of heavier work: up to 97% in the alley and 96% in
  rooms. The delay loop runs in every pass, so no alley or room frame is without it.

**PAL** (49.86 Hz, 35,568 machine cycles a frame).

- The PAL runs replay the NTSC-timed input scripts, so their play differs. `random-121`
  reaches `life-lost`, `game-over` and `title-again`. The other three random tapes reach none
  of their room states, so PAL has few room frames.
- **Alley:** 15,471 frames. CPU 22,793, busy share 64.4% (p95 71.1%), 27.2 passes a frame,
  so 1,358 a second.
- **Rooms:** 122 frames, 1,102 passes a second.
- **Title:** 297.4 passes a frame, 14,827 a second.
- A PAL Atari gives the CPU more cycles a second: 1.14 million against 1.05 million in the
  alley. At 50 Hz, the per-frame interrupt work also costs less a second. So on these tapes
  the alley's passes, and with them its game logic, run 21% faster than on NTSC, while the
  VBI-paced music runs at 50/60.

**Instruction mix** (work classes, game phase, NTSC):

- **Totals:** 90.6 million instructions, 3.60 cycles each on average.
- **By kind:** load and store 35.9%, branches 19.6%, jumps and calls 15.5%, arithmetic 9.9%,
  compares 8.2%, logic and shifts 5.5%, transfers 2.2%, stack 1.9%, flags 1.3%.
- **JSR and RTS:** 13.3% of the instructions and 22.2% of the cycles. DEC abs (the pass
  counters) is 3.5% of the instructions.
- **By addressing mode:** absolute 34.1%, relative 19.6%, implied 17.6%, immediate 15.0%,
  `abs,X` 6.1%, zero page 4.4%, `(zp),Y` 1.7%, `abs,Y` 1.2%, `(abs)` 0.4%, `zp,X` under
  0.1%.
- **Code size:** the tapes execute 7,237 distinct game instructions (16,615 bytes) in
  `$0054–$939F`. The one at `$0054` is the RTS the mover leaves in ROWCRS
  ([external surface](external-surface.md)).
