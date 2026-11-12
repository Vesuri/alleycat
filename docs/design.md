# Design and owner decisions

Only the owner changes a row of this table. Rows marked *open* are decision points to raise with
the owner when the work reaches them; until then the stated default applies.

| # | Decision | Value | Status |
|---|---|---|---|
| O1 | Original | *Alley Cat* (Synapse Software, 1983), Atari 8-bit, US release, the k-file ATR in `manifest/originals.sha256` ([source inventory](source-inventory.md)) | decided |
| O2 | Target | Amiga 500: 68000 at 7.09 MHz, OCS, PAL | decided |
| O3 | Approach | Offline static translation of the game's 6502 code to 68000 assembly, on the method of the Secret Weapons of the Luftwaffe, X-Wing and Wing Commander 2 translators. Not a transliteration to C (the Rescue on Fractalus method) | decided |
| O4 | Atari custom chips | The models of ANTIC, GTIA, POKEY and PIA (display, colour, players/missiles, collisions, audio, input) come from Rescue on Fractalus ([donors](donors.md)) | decided |
| O5 | Memory | Default: 512 KB Chip + 512 KB slow ("trapdoor") RAM, the common A500 | *open* |
| O6 | Frame rate and speed | The original is NTSC (60 Hz). Default: game speed as on a PAL Atari, measured on the reference before anything is chosen | *open* |
| O7 | Atari OS | Default: the reference runs under atari800's built-in AltirraOS; whether the game depends on Atari XL/400/800 OS ROM behaviour is measured first | *open* |
| O8 | Release | As in the other ports: no original asset or byte-derived data ships. The executable loads the user's own ATR from disk, checks it by SHA-256 through AmigaDOS before taking over the machine (DOS error 20 otherwise), and builds the guest memory from it at run time. Only translated code ships, so the translator never copies the original's data (tables, graphics, text, sound data) into its output. WHDLoad installation copies the user's ATR | decided |
| O9 | Atari OS character set | May ship in the executable, as in Rescue on Fractalus. It is the only exception to O8's audit. Any other Atari OS ROM data the game turns out to read is a new decision | decided |

## Feasibility risk to measure first (INFERRED)

A 1.79 MHz 6502 averages roughly 0.5–0.6 million instructions per second, less the cycles ANTIC
steals. If each translated 6502 instruction costs about 40 68000 cycles, a 7.09 MHz 68000 runs
about 0.18 million per second. So the port is fast enough only if the original leaves most of
its frame idle. Before the translator backend exists, measure the original's busy share per
frame under atari800 (open work).

Two consequences of the 68000 shape the memory contract: a word access at an odd address
faults, so the x86 ports' byte-reversed guest RAM with native little-endian words cannot be
used unchanged for 6502 pointers at arbitrary zero-page addresses; and there is no scaled
index or 32-bit multiply, so the translator lowers through the 68000 form of every idiom.
