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
- OS: which ROM entry points, vectors and shadow registers the game uses is part of the
  external-surface map (`docs/external-surface.md`, to be written).

## Reference emulator

atari800 7.2.1, built from the pinned source with the in-repo patches as `refrun` (`make
atari800`): an Atari 800 with 48 KB and AltirraOS, NTSC, the OS's own SIO. The configuration,
the named states and the measured boot timing are in [reference loop](reference-loop.md).
