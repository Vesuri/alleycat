# Architecture

The shape the port is built to. It is INFERRED except where marked, and it narrows as the
open work measures the original. The translator's contracts are settled in
`docs/translator-design.md`; the proposals below are its starting point. The owner decisions
are in [design.md](design.md).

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

The original is NTSC (O6): at 50 Hz a VBI-paced game runs as on a PAL Atari.

## Runtime surfaces

| Surface | Amiga mechanism | Source | Oracle |
|---|---|---|---|
| Takeover, VERTB, quitting | replace the vectors, save and restore View, DMACON and INTENA | Rescue on Fractalus `run()` and `vbiHandler` (plumbing only) | runs and quits cleanly on the A500 |
| ATR load and SIO | AmigaDOS read before takeover; SIO and DSKINV serve 128-byte sectors from it | new | reference RAM at the boot entry and at `$932D` |
| OS services | only those the survey finds: VBI stages 1 and 2 (shadow copies, RTCLOK, timers), SETVBV, keyboard to `CH`, STICK/STRIG shadows | new | the reference OS behaviour, on the same tapes |
| ANTIC playfield | a copper list rebuilt from the display list: a bitplane pointer per mode line, colours per DLI band. Planar buffers convert dirty lines through lookup tables, marked by translated stores into display ranges | new; the host model starts from Rescue on Fractalus's `renderAtariDisplay` with its known bugs fixed ([donors](donors.md)) | atari800 frame crops |
| Colours | Atari colour bytes through `kAtariPalette` to 12-bit copper moves | Rescue on Fractalus `atari_pal.h` | atari800 palette, same frames |
| Players and missiles | player n on sprite 2n, missile n on sprite 2n+1. Each pair shares its colours, as each missile shares its player's colour. Bit doubling by table; HPOS maps linearly to HSTART; PRIOR to BPLCON2 | new, with Rescue on Fractalus's sprite rules (pair colours, VSTOP re-arm) | atari800 frames |
| Collisions | a software model of the GTIA collision registers over the frame, as far as the game reads them | new; neither donor models them | atari800's collision values on the same state |
| DLIs | a copper interrupt at the DLI line runs the translated handler, if the game uses DLIs | new; Rescue on Fractalus never runs DLIs on the Amiga | frames and register writes per line |
| POKEY audio | one Paula channel per POKEY channel, wavetables per distortion, writes applied per VBI | Rescue on Fractalus `build_poly_tables` … `update_paula_channel`, `audioInit`, with its divider tests | atari800 `-pokeyrec` streams; divider tests against mzpokeysnd |
| Input | JOY1DAT to PORTA/STICK0, fire to TRIG0, F1–F3 to CONSOL, CIA-A keyboard to KBCODE | Rescue on Fractalus `pollJoystick`, `keyboardHandler`, `kAtariKeys` | scripted input on both sides |

Calls from translated code into the runtime go to direct entry points per register or
service, not through a generic bus or virtual dispatch. Rescue on Fractalus measured that
path as too slow.

## Translator contract proposals

To be settled in `docs/translator-design.md` before mass generation. SWOTL's late change of
its memory contract re-plumbed its whole harness.

- **Registers:**
  - A in a data register.
  - X and Y as zero-extended words, so they index directly.
  - S as an address register pointing into page 1 (guest base + `$0101` + S), so a push is
    `move.b dn,-(an)`. A stack wrap out of page 1 is a monitored loud stop.
- **Memory:**
  - One base register biased by `$8000`, so every absolute and zero-page operand is a 16-bit
    displacement. A second, unbiased register serves indexed and indirect forms.
  - 16-bit guest pointers are read as two bytes: zero-page pointers sit at odd addresses.
  - The page wraps of `(zp),Y`, `(zp,X)`, `zp,X` and `JMP ($xxFF)` are exact.
- **Flags:**
  - N and Z come from the last result in the CCR where they can.
  - C lives in the 68000 X bit with a statically tracked polarity, because a 6502 carry after
    SBC or CMP is the inverse of a 68000 borrow. CMP sets C but not X, so the tracked state
    also says where the carry is.
  - V and D are materialised only where read.
  - D is tracked statically (SED/CLD). Decimal ADC/SBC lowers to `abcd`/`sbcd` plus the NMOS
    flag rules if the game uses them, and is a loud stop otherwise.
- **Hardware page:**
  - Absolute accesses to `$D000–$D7FF` lower to the runtime entry for that register.
  - An indirect access that may reach the hardware page is range-checked, with a loud stop on
    an unproved hit.
  - Reads of the OS ROM area are surface items.
- **Display stores:** a store that may hit display, character-set or PM memory (ranges from
  the survey, in `annotations/`) marks the presenter's dirty lines. Without it, the presenter
  must compare whole frames, which Rescue on Fractalus measured at several frames' time.
- **Calls:**
  - JSR pushes the guest return bytes and makes a native `jsr`.
  - RTS pops and checks them against the expected return, and dispatches otherwise (the
    RTS-dispatch idiom).
  - `JMP (abs)` is a compare chain over the traced targets, then a dispatch table with a
    loud stop on a miss.
- **Self-modifying code:** an operand patch lowers to a run-time read of the operand bytes
  from guest memory. An opcode patch is a loud stop until it has a design.
- **Interrupts:**
  - VBI and DLI are NMIs, which SEI does not mask; POKEY IRQs respect I.
  - They are delivered asynchronously from Amiga interrupts, below the guest S, with a
    generation-time proof of each handler's footprint and a host monitor (SWOTL
    `docs/irq-plan.md`).
- **Data (O8):** read-only guest tables are never folded into 68000 code or data. The release
  audit rejects any 64-byte block of the ATR, forwards or reversed, in any member.
- **Target:** plain 68000. vasm assembles generated code with `-m68000`, so a 68020 form fails
  the build.

## Validation layers

Each layer compares with the original, never the port with itself (AmigaXDev's
`docs/reference/validation-harness.md`):

1. **Semantics:** the IR interpreter and the lowered 68000 code against the pinned host 6502
   core, instruction by instruction and on short blocks, on the host 68000 core (Unicorn
   M68000 with an odd-address access check).
2. **Whole program on the host:** the generated program on the host 68000 core.
   - The reference's I/O read values and NMI points (by retired guest instruction count) are
     replayed.
   - Registers and RAM are compared with the reference's at every NMI and named state.
   - This checks the translation separately from the chip models.
3. **Chip models:** the host ANTIC/GTIA, collision and POKEY models against atari800 on the
   same guest state.
4. **On the target:** the FS-UAE A500 model.
   - Replay builds reach the reference's named states with equal RAM.
   - Decoded bitplanes and sprites are compared with atari800 crops.
   - The user's route boots from the ATR and plays with the joystick.

In production, interrupts arrive at Amiga time and POKEY RANDOM follows the Amiga's own
timing. So live runs are compared on stable state and crops, and exact equality is a
property of the replay builds.
