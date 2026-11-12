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
- Sector 4 begins with `$FF $FF` followed by segment headers (`$02C4–$02C8`, `$BE54–$BF18`, …):
  an Atari DOS binary-load stream.

DERIVED, to be proved by the reference (open work): the three boot sectors are a k-file loader
that reads that binary-load stream from sector 4 onwards, applying INITAD/RUNAD as DOS would.
The program that executes is the loaded image, not the file: disassemble the RAM captured at
the game's entry, not a parse of the stream alone.

## Machine and services

- CPU: 6502 (6502C/SALLY), 1.79 MHz NTSC.
- Chips: ANTIC (display lists, DMA, VBI/DLI), GTIA (colour, players/missiles, collisions,
  console keys, triggers), POKEY (audio, keyboard, random, timers, serial), PIA (joystick ports).
- OS: which ROM entry points, vectors and shadow registers the game uses is part of the
  external-surface map (`docs/external-surface.md`, to be written).

## Reference emulator

atari800 7.2.1 (installed by AmigaXDev's `make brew-extras`; `atari800 -v`). The configuration
used for captures is recorded in the reference-loop doc when it exists.
