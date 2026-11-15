# Design and owner decisions

Only the owner changes a row of this table. Rows marked *open* are decision points to raise with
the owner when the work reaches them; until then the stated default applies.

| # | Decision | Value | Status |
|---|---|---|---|
| O1 | Original | *Alley Cat* (Synapse Software, 1983), Atari 8-bit, US release, the k-file ATR in `manifest/originals.sha256` ([source inventory](source-inventory.md)) | decided |
| O2 | Target | Amiga 500: 68000 at 7.09 MHz, OCS, PAL | decided |
| O3 | Approach | Offline static translation of the game's 6502 code to 68000 assembly, on the method of the Secret Weapons of the Luftwaffe, X-Wing and Wing Commander 2 translators. Not a transliteration to C (the Rescue on Fractalus method) | decided |
| O4 | Atari custom chips | The models of ANTIC, GTIA, POKEY and PIA (display, colour, players/missiles, collisions, audio, input) come from Rescue on Fractalus ([donors](donors.md)) | decided |
| O5 | Memory | 512 KB Chip + 512 KB slow ("trapdoor") RAM, the common A500. The tapes execute 7,237 distinct game instructions; with the 64 KB guest image, the runtime and the chip buffers it should fit with room to spare (INFERRED; [source inventory](source-inventory.md), "CPU budget") | decided |
| O6 | Frame rate and speed | The original is NTSC (60 Hz) and is paced by main-loop passes in CPU time, not by frames (MEASURED, "CPU budget"). The port runs the passes at the original NTSC rate: the runtime paces them by the original's cycle time, waiting at the delay loops, and the game runs slower only where the 68000 cannot keep up. The VBI, and with it the sound, runs at the Amiga's 50 Hz, as on a PAL Atari | decided |
| O7 | Atari OS | The reference runs under atari800's built-in AltirraOS, and the runtime implements the OS services the game uses from its behaviour. MEASURED: the game's only revision-dependent read is VBREAK's low byte, which changes 6 cycles at two sites ([external surface](external-surface.md)) | decided |
| O8 | Release | As in the other ports: no original asset or byte-derived data ships. The executable loads the user's own ATR from disk, checks it by SHA-256 through AmigaDOS before taking over the machine (DOS error 20 otherwise), and builds the guest memory from it at run time. Only translated code ships, so the translator never copies the original's data (tables, graphics, text, sound data) into its output. WHDLoad installation copies the user's ATR | decided |
| O9 | Atari OS character set | May ship in the executable, as in Rescue on Fractalus. It is the only exception to O8's audit. Any other Atari OS ROM data the game turns out to read is a new decision | decided |
| O10 | Pacing | O6 by a guest clock (T16, option A): the translated main code counts its 6502 cycles in `a5`, and the runtime waits for real time to reach that guest time. HLE rows authorized: `pace_alley` (`$55FB–$560E`, the alley's delay loop, its `$66BA` calls kept), `pace_room` (`$1E40–$1E43`) and `pace_title` (a wait at `$5726`, by T15's hook form). When guest time falls more than one NTSC frame behind real time, the lag is dropped, not caught up | decided |
| O11 | DLI timing | A DLI's writes show on the lines atari800's line timing gives them: the translated handler counts its 6502 cycles in `a5` (T16 point 8), and the presenter computes each write's scanline from the NMI's cycle, each line's DMA and WSYNC's release (atari800's model, not cycle-exact hardware). The host check feeds atari800's traced cycles and must match it exactly; the A500 takes a nominal NMI cycle and base cycles, and `make test-present` reports the share of writes that land on atari800's line | decided |
| O12 | Noise on Paula | Statistical, not exact: poly17 noise (AUDC `$80`) is the real poly17 bit sequence in one table, played at the channel's period, or at Paula's fastest with the volume scaled to the in-band power (1/√m for m events a sample); poly5-gated noise (`$00`) is one of 31 pre-rendered gated tables, one per stride mod 31. Checked against atari800's own output: the period, the gate pattern and the in-band power within a stated tolerance ([runtime](runtime.md), "The sound") | decided |
| O13 | Long filtered loops | A filtered or faster-than-Paula channel is a loop of exact windows when it repeats within 128 windows; past that, a beat loop of at most 128 windows: whole periods of the slower of the channel and its filter's clock, ending where the other's events come back nearest (least slip), from a typical phase of the two, played at the period that makes the loop last its ticks. A filtered noise or poly distortion past 128 windows is at most 128 exact windows over its poly round where that fits in four times their width, looped. Checked against atari800 statistically, as O12: every window of the loop exact, its ticks and period, and its in-band power within a stated tolerance of atari800's level on the same windows ([runtime](runtime.md), "The sound") | decided |
| O14 | DLIs on the copper | The display list and its DLIs become the copper list. Each DLI handler is translated to a band generator: for a value of the DLI counter (`$02A8`), the chip writes its path makes, each write's value source and its cycles. The runtime evaluates the generators in DLI order, each read as of its DLI's line (T17), applying the handlers' own stores, and the copper makes the writes at the lines O11's timing model gives, from the generator's static cycles instead of a counted handler. A handler the generator cannot express keeps the copper interrupt's delivery; anything else unexpected is a loud stop. The result is checked by `make test-present` against atari800's frames | decided (owner, 2026-11-14) |
| O15 | The border on ECS and AGA | Black: every copper list sets ECSENA (BPLCON0 bit 0) and BRDRBLNK (BPLCON3 `$0C20`). The A500's OCS ignores both, and its border is COLBK, as the Atari's | decided (owner, 2026-11-15) |

## Feasibility

**The original's load** is MEASURED in the [source inventory](source-inventory.md) ("CPU
budget", `make budget`).

- **The game is paced by main-loop passes, not by frames.** Its routines count passes, and a
  delay loop of `$9800` turns ends each pass. So its speed is whatever rate the CPU runs passes
  at. A translated port runs at the speed of its translated code, unless the runtime paces the
  passes (O6).
- **Busy share** (the CPU's cycles outside idle code, over the cycles ANTIC DMA leaves): NTSC
  alley 66.7% (p95 72.8%), rooms 73.9% (p95 78.7%). The title and attract mode are 100%: a
  polling loop whose passes time the attract mode.
- **Work instructions per frame** (game, VBI, DLI and OS code, idle code excluded): alley
  3,163, rooms 3,674, title 5,492. The most in any frame is 8,853.
- **Instruction mix:** 3.60 cycles per instruction; JSR and RTS are 13.3% of the instructions
  and 22% of the cycles.

**The checkpoint** (`make feasibility`, `tools/feasibility.py`, report in
`tmp/feasibility/report.txt`).

- **Method.** The game phase of every NTSC tape. Each guest instruction's executions (MEASURED,
  `make budget`'s profile, with its branches taken) are multiplied by the static 68000 cost of
  its lowering (DERIVED, `build/gen/cycles.csv`), the guest clock's leas and the pacing rows'
  hooks included (T16).
- **Pacing.** O6 runs main code at the NTSC pass rate, so it is needed as often per second as on
  NTSC. The VBI and DLI code runs once per 50 Hz frame.
- **Left out:** idle code. O6 replaces the delay loops with the runtime's wait, and a wait loop
  spins until an interrupt either way.
- **The runtime estimate** is INFERRED unit costs (the runtime still to build is items 17–22) times MEASURED
  counts. The counts are:
  - runtime calls, at 60 cycles each;
  - interrupts delivered, at 400;
  - OS ROM instructions, at the mean cost of a translated instruction;
  - display granules stored per frame, at 4,500 per screen granule, 3,200 per character-set
    granule and 320 per PM granule;
  - a fixed 5,000 per frame for the display list and copper, and 4,000 for collisions, Paula
    and input.
- **The CPU.** The load is the 68000 cycles needed per second over the A500's 7,093,790, which
  is 141,876 per 50 Hz frame. With at most four lores bitplanes, the display DMA takes no 68000
  cycles (AmigaXDev's amiga-hardware.md, "The Chip bus").
- **Bounds.** "Bus" rounds every 68000 instruction up to the Chip bus's 4-cycle grid, an upper
  bound. The p95 assumes each frame's work instructions cost the screen's mean, which is
  INFERRED.

| Screen | Frames | 68000 cycles per guest instruction | Main cycles per pass (budget at the NTSC rate) | Translated code alone | With the runtime (bus bound) | Runtime at half, double | p95 frame | NTSC pass rate reached |
|---|---|---|---|---|---|---|---|---|
| alley | 10,718 | 26.4 | 3,455 (3,596) | 61.3% | 97.8% (99.6%) | 79.5%, 134.2% | 107.3% | 100% |
| rooms | 3,828 | 25.3 | 4,356 (4,164) | 71.1% | 102.9% (105.3%) | 87.0%, 134.8% | 115.2% | 97% |
| title, attract | 6,431 | 24.0 | 523 (326) | 104.8% | 138.5% (140.0%) | 121.6%, 172.3% | 139.3% | 72% |
| other (screen changes, bonus, love screen, Oops!) | 1,179 | 21.2 | — | 97.2% | 218.0% (222.1%) | 157.6%, 338.7% | 225.9% | 46% |
| pause | 1,523 | 18.2 | — | 1.1% | 13.2% | | | 100% |

- **The alley fits**, with about 2% to spare against the runtime estimate; **the rooms** run at
  about 97% of their pass rate. The guest clock costs 5.1% and 6.5% of the A500 there (T16).
  Their heaviest frames run over: the p95 is 107–115%. Those passes run late. O6's wait at the
  delay loop counts from the guest clock, so lighter passes make the time back, up to one NTSC
  frame of lag (O10).
- **Over budget: the title and attract mode, on every tape.** The title would run its passes at
  about 72% of the NTSC rate (78% without the guest clock's 9.9%, 80% without the pacing
  hook's 3.5% too). Its attract steps, one every 81 passes, slow down with them.
  - Translated code alone takes 104.8% of the 68000: a pass is 21.4 main-code guest
    instructions at 523 cycles (454 without the clock and the hook), 13,892 times a second.
  - Two JSR/RTS pairs cost about 116 cycles each (T10's return push, check and pop), out of
    523 per pass.
  - The console check's CONSOL write and read at `$7488` and `$748B` are 464 of the title's
    466 runtime calls a frame.
- **"Other" runs at about half speed.** These screens clear and redraw the screen and the
  character sets as fast as they can. On the Amiga each such change takes about twice as long.
  The cost is in the runtime estimate, not the translated code (97.2%): 123,000 of the
  runtime's 171,000 cycles a frame are screen and character-set granules.
- **Owner decision: translator optimisations, in item 25.** The title's and the screen
  changes' shortfall is to be met by optimising the translator, not by HLE rows. They wait
  for item 25, after the whole-program check of item 14 and a measured runtime. Two
  optimisations are named: a cheaper call and return where T10's checks can be proved away,
  and chip reads and writes inlined into the lowering. Until then O6 applies as decided: the
  game runs slower where the 68000 cannot keep up, so the title and attract mode run at about
  72% and screen changes at about half speed.

Two consequences of the 68000 shape the memory contract: a word access at an odd address
faults, so the x86 ports' byte-reversed guest RAM with native little-endian words cannot be
used unchanged for 6502 pointers at arbitrary zero-page addresses; and there is no scaled
index or 32-bit multiply, so the translator lowers through the 68000 form of every idiom.
