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

**The estimate** (INFERRED from those figures). At the original's NTSC pass rate, the 68000
must run this many guest instructions a second:

| Screen | Guest instructions a second | 68000 cycles per guest instruction, if all 7.09 MHz goes to translated code |
|---|---|---|
| alley | 189,500 | 37 |
| rooms | 220,000 | 32 |
| title | 329,000 | 22 |

- **Not yet counted:** the runtime (the presenter, sprites, collisions, audio, the OS
  services) and the chip bus contention, both still unmeasured.
- **At the 40 cycles per instruction assumed earlier**, the alley would run at most 94% of
  NTSC speed, rooms 81% and the title 54%, before the runtime.
- **So the port reaches the NTSC pass rate O6 sets only if** the lowering averages well under
  30 68000 cycles per guest instruction. Otherwise heavy frames run slower.
- **Checkpoint:** item 13 replaces this estimate with the static cost of the actual lowering.

Two consequences of the 68000 shape the memory contract: a word access at an odd address
faults, so the x86 ports' byte-reversed guest RAM with native little-endian words cannot be
used unchanged for 6502 pointers at arbitrary zero-page addresses; and there is no scaled
index or 32-bit multiply, so the translator lowers through the 68000 form of every idiom.
