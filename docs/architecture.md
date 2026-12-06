# Architecture

The shape the port is built to. It is INFERRED except where marked, and it narrows as the
open work measures the original. The owner decisions are in [design.md](design.md).

## The running port

```text
user's ATR (DOS read, SHA-256 checked before takeover, O8)
  -> runtime OS cold start: the OS RAM state the boot code finds on the reference
  -> translated boot loader (sector 1-3, run at $0706): SIO sector reads served from the ATR
  -> translated RUNAD $0400: the relocation copy
  -> translated game at $932D, its VBI, DLI and IRQ handlers
runtime (hand-written, named by surface item):
  Atari OS services the game calls · ANTIC/GTIA presenter · PMG on sprites · collisions
  POKEY on Paula · PIA/GTIA/POKEY input · interrupt delivery
```

The guest memory is a byte-exact little-endian 64 KB image built at run time from the user's
ATR, by the original's own boot. The executable holds translated code, the runtime and the
Atari character set (O9), never the original's data (O8).

## Machine geometry (DERIVED from the clock rates)

| | PAL Atari | PAL Amiga |
|---|---|---|
| CPU clock | 6502 1.773447 MHz | 68000 7.093790 MHz, 4 cycles per 6502 cycle |
| Lines per frame | 312 | 312 or 313 |
| Pixel | colour clock 3.5469 MHz | lowres pixel 7.0938 MHz, 2 per colour clock |
| Frame | 35,568 CPU cycles, less ANTIC DMA | 141,876 CPU cycles, less runtime and DMA |

A PAL Atari's display maps onto an Amiga PAL lowres display line for line, with two lowres
pixels per colour clock:

- A 160-pixel map-mode byte (four 2-bit pixels) becomes exactly one byte in each of two
  bitplanes, through a 256-entry word table.
- A normal-width player (8 colour clocks) becomes exactly one 16-pixel Amiga sprite.

The original is NTSC. It is paced by main-loop passes in CPU time, and only its sound, RTCLOK
and one collision read follow the VBI ([source inventory](source-inventory.md), "CPU budget").
O6: the runtime paces the passes by a guest cycle clock, an NTSC frame's passes each displayed
frame, waiting at the delay loops, and the VBI-paced part follows the display: 50 Hz on PAL, as
on a PAL Atari, and 60 Hz on NTSC, the original's speed. On NTSC the display starts at line 22
and Paula's clock is POKEY's twice.

## Runtime surfaces

What the original uses is MEASURED by the survey ([external surface](external-surface.md));
`reference/surface.tsv` gives every surface item one of these owners, and `make survey` checks
it. The Amiga mechanisms are the plan (INFERRED); [external surface](external-surface.md)
gives the reasoning per item and what Rescue on Fractalus did.

| Surface | Amiga mechanism | Source | Oracle |
|---|---|---|---|
| Takeover and quitting | replace the vectors, save and restore View, DMACON and INTENA | Rescue on Fractalus `run()` (plumbing only) | runs and quits cleanly on the A500 |
| Interrupt delivery | the VBI (line 248) from a copper interrupt at the end of the display, or VERTB; DLIs (six handlers, up to 25 per frame) as band generators outside any interrupt when the frame needs their steps, each replayed from a per-DLI cache while the bytes they read are unchanged (T17); a handler the translator cannot evaluate keeps a copper interrupt at its line; their register writes timed by atari800's line timing and folded into the next frame's copper list; the keyboard IRQ from the CIA-A serial-port interrupt. No POKEY timer or serial IRQ in play | new; Rescue on Fractalus's VERTB vector takeover, and its CIA-A `keyboardHandler`. It never ran DLIs | NMI and IRQ points and register writes per line against the reference |
| ATR load and SIO | AmigaDOS read before takeover; SIOV serves 128-byte sectors from it, without serial IRQs | new | reference RAM at the boot entry and at `$932D` |
| OS services | the NMI dispatch, VBI stages 1 and 2 (RTCLOK, ATRACT and the attract colours, the shadow copies, STICK0/STRIG0), SETVBV, XITVBV, the keyboard handler to `CH`, and the cold-start RAM the game reads (BOOTAD, VBREAK, POKMSK, the character set at `$E000`) | new | the reference OS behaviour, on the same tapes |
| ANTIC playfield | a copper list rebuilt from the display list: a bitplane pointer per mode line, HSCROL to BPLCON1 and VSCROL to the pointer per band, CHBASE per DLI band. Character modes 2, 4, 6 and 7 convert to planar through lookup tables, marked by translated stores into display ranges | new; the host model starts from Rescue on Fractalus's `renderAtariDisplay` with its known bugs fixed ([donors](donors.md)) | atari800 frame crops |
| Colours | Atari colour bytes through `kAtariPalette` to 12-bit copper moves per band; main-code writes during the display (the Oops! VCOUNT loop) as moves at their lines | Rescue on Fractalus `atari_pal.h` | atari800 palette, same frames |
| Players and missiles | player n on sprite n, missile n on sprite 4 + n: a pair's colours 1 and 2 serve two players or two missiles, each its own colour, which a player and its missile on one pair cannot (a pair has one colour 1); the fifth player (PRIOR bit 4) as the missiles' colours; a double-width player 2 or 3's right half on sprite 4 or 6 as colour 3, that sprite's missile on its line moved to a free sprite of 4–7, and the objects in front of a half that GTIA draws under it cleared under it. Single-line resolution; bit doubling by table; HPOS to HSTART; repositioning down the frame by SPRxPOS moves; every sprite in front (BPLCON2 `$0024`) for PRIOR `$11`; for `$18` the players' pixels, and a missile's under a player, cleared where the planes show PF0 or PF1 | new, with Rescue on Fractalus's sprite rules (pair colours, two channels per double width) | atari800 frames (`make test-present`), the A500's real video (`make test-amiga`) |
| Collisions | built: a software model of the player-player and missile-player registers between HITCLR and the read, by scanline, from the presenter's input and PM memory as ANTIC fetched it (`src/runtime/collide.cpp`; translated stores into PM memory call `rt_pm_store` first, T9) | new; neither donor models them | atari800's collision values on the tapes (`make test-collide`) |
| POKEY audio | built: one Paula channel per POKEY channel, set at each VBI from the latch (`src/runtime/sound.cpp`, `src/platform/amiga/Audio.cpp`): loops of windows from mzpokeysnd's rules, the 1.79 MHz clocks and the high-pass filters exact up to 128 windows and beat loops past them (O13), noise statistical (O12), volume-only a stream of main code's timed writes (O16) | Rescue on Fractalus `pokey_divider`, its per-distortion loops, the baked pure-tone volume, `audioInit`, `flush_paula`, `audioShutdown`, its divider test; the high-pass filters and volume-only are new | atari800's `-pokeyrec` streams of every tape, a sweep and volume-only streams against mzpokeysnd itself, the dividers exhaustively (`make test-sound`) |
| Input | JOY1DAT to PORTA, fire to TRIG0, F1–F3 to CONSOL, CIA-A keyboard to KBCODE (the space bar pauses) | Rescue on Fractalus `pollJoystick`, `keyboardHandler`, `kAtariKeys` | scripted input on both sides |
| Timing and RANDOM | built: pass pacing by the guest clock in `a5` (T16, O10: HLE rows at the delay loops, waits against the Amiga's real time); VCOUNT as the guest time's line, WSYNC to the next guest line, RANDOM as the 17-bit polynomial at the guest time (`src/runtime/clock.cpp`) | none: Rescue on Fractalus's `rof_beam_line` and `rof_pokey_random` follow the beam and step per read (T16); the polynomial follows atari800's | `make test-pace`; the reference's VCOUNT and RANDOM values, replayed by `make test-host` |

Calls from translated code into the runtime go to direct entry points per register or
service, not through a generic bus or virtual dispatch. Rescue on Fractalus measured that
path as too slow.

## Translator contracts

The register, memory, flag, call, indirect-transfer, self-modifying-code and interrupt
contracts are T1–T15 in [translator design](translator-design.md), all decided.
The guardrails are G1–G8 in [translation lessons](translation-lessons.md).

## Validation layers

Each layer compares with the original, never the port with itself (AmigaXDev's
`docs/reference/validation-harness.md`):

1. **Semantics:** the IR interpreter and the lowered 68000 code against the pinned host 6502
   core, instruction by instruction, on short blocks and as the generated program block by
   block (`make test-6502`, `make test-m68k`, `make test-blocks`), on the host 68000 core
   (Unicorn M68000 with odd-address, 68000-instruction and exception checks, [host 68000
   core](m68k-core.md)).
2. **Whole program on the host:** the generated program on the host 68000 core (`make
   test-host`), with the OS ROM on the host 6502 core as the runtime stub.
   - The reference's chip accesses are replayed in order, and its NMIs and IRQs are taken at
     its points (the guest PC and that PC's visit since the previous event).
   - Registers and RAM are compared with the reference's at every interrupt and named state.
   - A monitor checks every access against the interrupt footprint and the dead stack, and a
     stress run (`make test-stress`) moves each NMI to a drawn 68000 instruction boundary
     ([translator design](translator-design.md) T13).
   - This checks the translation separately from the chip models.
3. **Chip models:** the host ANTIC/GTIA, collision and POKEY models against atari800 on the
   same guest state.
4. **On the target:** the FS-UAE `a1200-030` setup for phase 6, the A500 model for phase 7
   ([design](design.md), O2).
   - Live runs: the input tapes reach the reference's milestones, and the user's route
     boots from the ATR and plays through the rooms to game over.
   - Decoded bitplanes and sprites are compared with atari800's frames.
   - The pacing and the speed come from the program's report.

On the target, interrupts arrive at Amiga time and POKEY RANDOM follows the Amiga's own
timing. So live runs are compared on milestones, stable state and frames, and exact equality
is the host lockstep's (layer 2; O18).
