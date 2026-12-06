# External surface

What the original uses outside its own code and RAM: the OS, the chips, the display, the
interrupts, the CPU features and the ROM data. Each item has a runtime owner in
[architecture](architecture.md) (`reference/surface.tsv`), and the last section maps each
Atari mechanism onto the Amiga, with what Rescue on Fractalus did. Everything is MEASURED
on the tapes unless marked. A negative ("never") holds on the tapes only.

## Method

`make survey` (`tools/survey.sh`) runs every tape of `reference/tapes.txt` in NTSC and the
boot tape in PAL with `refrun --survey game-entry` ([reference loop](reference-loop.md)), and
merges the runs with `tools/survey.py` into `tmp/survey/report.txt`. Phase *boot* is
everything before the first execution of `$932D`, phase *game* the rest. The tapes give
23,679 NTSC frames of game, with the title, the attract mode, the alley, rooms 0, 1, 3, 4, 5
and 6, the bonus and love screens, a pause, the Oops! message and a game over.

- **Operands.** The survey decodes every instruction's memory operand from the registers
  before it runs.
  - Every chip access the patched atari800 reports must be the decoded one.
  - Every decoded RAM store must appear in the RAM writer array.
  - A mismatch is a self-check record.
- **Interrupt context.** An NMI is a VBI or a DLI by NMIST at its entry, and an IRQ is
  classified by IRQST. The context ends at the RTI whose S equals S at the handler's first
  instruction; any other RTI is a self-check record.
- **Display lists.** A hook in ANTIC reports every display-list instruction it fetches, so
  the lists below are what was displayed, per frame.
- **Checks.** `make survey` passes five checks:
  - the self-checks are clean on every run;
  - a control with the decoder sabotaged (`abs,X` without X) fails them with 104 records;
  - every surface item seen has a row in `reference/surface.tsv` with an owner, and every
    row is seen;
  - a control without the `CH` row fails;
  - the boot tape's 25 dump files with the survey on equal a run without it.
- **Not covered.** The survey shows only what the tapes exercise:
  - keys other than the space bar, BREAK and RESET;
  - room numbers 7 and up, which the tape search never reached;
  - joystick ports 1–3 and paddles.

## The OS

The game uses very little of the OS, all of it while the game runs:

| Item | Use |
|---|---|
| **Entries called** | the boot loader calls SIOV (`$E459`). The game calls SETVBV (`$E45C`, four sites) and ends every deferred VBI with `JMP XITVBV` (`$E462`, eight sites). Nothing else in the OS ROM is entered from game code |
| **OS code that runs** | the NMI dispatch (`$E891–$E8AB`); VBI stages 1 and 2 (`$E71D–$E859`); SETVBV and XITVBV; and, on the keys tape, the IRQ dispatch and the keyboard handler (`$E8AE–$E950`, `$FED4–$FEFD`). The addresses are AltirraOS's |
| **Vectors** | VVBLKD, through SETVBV, takes four handlers: the title `$5859`, the alley `$5CEC`, the love screen `$407B` and `$9360`. VVBLKI stays the OS's. VDSLST is written directly, at six sites, for six DLI handlers. The game installs one more deferred VBI and one more DLI in code no tape reaches (`$2E4F`, `$2F1D`; [static map](static-map.md)). The OS runs the deferred VBI on every frame of every tape (1 per VBI): CRITIC and the interrupted I flag never skip it |
| **Shadows written** | SDMCTL, SDLSTL/H, GPRIOR, CHBAS, PCOLR0–3, COLOR0–4 (also from the game's VBI), POKMSK, SRTIMR, ATRACT, RTCLOK and CH |
| **Shadows read** | STICK0 and STRIG0 (never the chips' PORTA or TRIG0); CH; RTCLOK, also in the game's VBI |
| **ATRACT** | the game clears ATRACT to keep the OS's attract colours off. The pause sets it to `$7C`, so 973 frames later the OS VBI starts the attract colour cycling, and the picture changes (keys tape, state `attract-colours`) |
| **Plain RAM in OS space** | the game keeps variables in the screen editor's TABMAP (`$02A3–$02A8`: lives `$02A5`, room `$02A7`). `$0300–$037F` hold the mover's `$80` fill and `$0400–$0449` the mover itself. ROWCRS (`$54`) keeps the mover's `$60`. The game copies it into its code at `$3B72` as an RTS opcode, and runs it in place: `JMP $0054` at `$6B5F` returns through it (the only game code outside its image) |

**OS RAM the game reads before writing.** These come from the OS cold start, so the runtime
has to provide them. They are listed by who last wrote them before `$932D`:

- POKMSK, RTCLOK, STICK0, STRIG0 and TABMAP: the OS's normal state.
- BOOTAD (`$0242–$0243` = `$0700`), read at `$452E`/`$4536`.
- `$98/$99` = 0, a game pointer the game never sets. Its store through it at `$7EAE`/`$910C`
  lands on `$00FF`.
- PM memory `$A000` and `$A080`, cleared by the OS.
- VBREAK's low byte (`$0206` = `$65` on AltirraOS), compared with `$18` and `$28` at `$3A82`
  and `$6A28`.
  - DERIVED from the code: both outcomes reach the same next instruction, and they differ by
    three NOPs. So the OS revision (O7) changes 6 cycles there and nothing else.

No byte the game reads before writing is power-on RAM that nothing wrote.

## Interrupts

| Source | Where | Per frame | Handlers |
|---|---|---|---|
| VBI (NMI, NMIST `$5F`) | line 248, every frame | 1 | the OS's stage 1 and 2, then the game's deferred VBI |
| DLI (NMI, NMIST `$9F`) | lines 23–224, at the last line of a mode line with bit 7 | up to 25 | `$76E3` the alley, `$5ABA` the title, `$49A3` the love screen, `$4956`, `$49F4` and `$8BEF` rooms |
| keyboard IRQ (IRQST bit 6) | at the key press | 1 per key press | the OS keyboard handler, to `CH` |
| serial IRQs (IRQST bits 3, 4, 5) | boot only | up to 33 | the OS SIO |

- The game sets NMIEN `$40` (VBI only) or `$C0` (VBI and DLI) per screen, and IRQEN `$C0`
  through POKMSK (keyboard and BREAK).
- POKEY timer IRQs are never enabled, STIMER is never written by the game, and no BRK runs.
- The DLI handlers end with their own RTI. The game's VBI ends in XITVBV.
- The game runs one SEI (`$1CFF`), around its POKMSK and IRQEN update; the CLI at `$4DB3`
  follows (DERIVED from the code).
- The VBI can run into the next frame: its chip accesses reach line 17.

## Display

**Modes.** In play, ANTIC runs character modes 2, 4, 6 and 7 only, and no map mode and no
GTIA mode (PRIOR's bits 6–7 are never set). The boot's loading screen adds mode 8. Mode 4
(four-colour characters, 40 bytes a line) carries every game screen.

| Screen | Display list (fetched instructions; `x` repeats, `:` LMS) | DLIs | Scroll | CHBASE |
|---|---|---|---|---|
| title, attract | `70x2 30 46 06x4 86 70 86 06x3 B0 70 44 04x9 90 02 30 42 41` | 4 | — | `$B8`; the DLI at `$5ABA` switches it between `$E0` (the ROM font) and `$50` on lines 75, 119 and 209 |
| alley | `70x2 F0 C4 94x2 84x2 94x2 84x2 94x2 84x13 41` at `$0642` | 25 | HSCROL per band, written by the DLI at `$772E` (0–15, and `$10`) | `$50` |
| rooms, bonus | `70x2 F0 C4 04x20 84 04 84 [04] 41` at `$0642`; `70x3 44 04x15 84 04x6 84 [04] 41`; `70x3 C4 84x23 41` (the fishbowl, PRIOR `$18`) | 2–24 | — | `$80` |
| love screen | `70 F0 70 64 74 34x2 C4 C4 84x19 41` at `$41E7` | 22 | the top band, HSCROL 0–15 and VSCROL 0–7 | `$80` |
| pause | `70x10 47 70 07 41` at `$72F2` | — | — | `$E0` (the ROM font) |

- The LMS addresses never change within a display list: the game never scrolls coarsely.
- The game rewrites the display list at `$0642` when it changes screen (`$1B8D`, `$1D09`,
  `$1D1E`, `$74DB`): its DLI bits and its length.
- For 87 game frames there is no display-list DMA (SDMCTL 0, between screens).
- **Display memory:**
  - screen memory `$B800–$BBEF`, `$A600–$A6C7`, `$5C30–$5C57` and `$7304–$732B`;
  - character sets at `$5000`, `$8000`, `$B800` and `$E000` (1 KB each);
  - PM memory `$A300–$A7FF`;
  - the display lists at `$0642`, `$41E7`, `$5B09`, `$72F2` and `$8C45`.

## Colours

- COLPF0–3, COLBK and COLPM0–3 change per band in the DLIs, up to 24 times a frame.
- The OS VBI copies the shadows at the top of each frame.
- **The Oops! sequence's raster effects:** two main-code loops write COLPF2 as fast as they
  run, with no WSYNC, so the colour changes within lines.
  - `$38CB–$38D7` writes VCOUNT plus an offset: the rainbow.
  - `$38A4–$38AD` writes RANDOM, when the cat fails on the love screen.
  - Between them, COLPF2 takes up to 1,110 writes in a frame, on every line.
  - Apart from those loops, main code writes colours to the chips only once at a time
    (`$3650`, `$1B7E`, `$3648`, `$36A5`, `$3831`).

## Players and missiles

- **Configuration:** DMACTL `$3E`, with single-line resolution and players and missiles by
  DMA. GRACTL is `$03` and PMBASE `$A0`, both from the mover.
  - The CPU never writes GRAFP or GRAFM, and never VDELAY.
- **PRIOR:** through GPRIOR, `$11` (players over the playfield, the fifth player on) or `$18`.
- **Widths:** SIZEP0, SIZEP1 and SIZEM are always 0. SIZEP2 and SIZEP3 change between 0
  (normal) and 1 (double) in the DLIs.
- **Players 2 and 3 and the missiles are reused down the frame.** The DLIs rewrite their
  HPOS, SIZE and COLPM up to 24 times a frame.
- **Players 0 and 1 move in main code:** HPOSP0/1 are written on any line, 0–248, up to five
  times a frame. So a move can take effect in the middle of the player.

## Collisions

- **Registers read:** P0PL and P1PL at eight sites, and M0PL–M3PL at two. All are read in
  main code, mostly on lines 0–29.
- **Never read:** the playfield registers (M0PF–P3PF).
- **Clearing:** HITCLR is written in main code at eleven sites, on any line, up to 23 times a
  frame (its value is irrelevant).
- So a collision value depends on which scanlines ANTIC and GTIA drew between the HITCLR and
  the read.

## POKEY

**Audio.** The game's VBI writes AUDF1–4, AUDC1–4 and AUDCTL, at most four times per
register per frame; one site in main code writes AUDC1 (`$5759`).

- **AUDCTL values:** `$00 $01 $04 $05 $20 $40 $64 $65 $66`, so these bits are used:
  - the 15 kHz base clock;
  - channel 1 and channel 3 at 1.79 MHz;
  - the high-pass filters, channel 1 by 3 and channel 2 by 4.
- **AUDCTL bits never set:** no channel is joined to 16 bits, and poly9 is never selected.
- **Distortions per channel:**

| Channel | AUDC distortions | Volumes |
|---|---|---|
| 1, 2 | `$00` (poly5+poly17), `$20` (poly5), `$40` (poly5+poly4), `$80` (poly17), `$A0` (pure), `$C0` (poly4) | 0–15 |
| 3 | `$80`, `$A0` | 0–12 |
| 4 | `$A0`, `$C0` | 0–8 |

- **Volume-only** (AUDC bit 4): on no tape. The fishbowl's eel shock (`$8CD2`) writes AUDC1
  `$1F` and `$10` from main code, 95 or 96 cycles apart (DERIVED from its loop's cycles; O16,
  [runtime](runtime.md), "The sound").
- **Never used:** STIMER and timer IRQs.

**The rest of POKEY:**

- **RANDOM:** read at 91 sites, in main code and in the VBI, on every line.
- **Keyboard:** the OS keyboard handler reads KBCODE. The game reads only CH, waiting for the
  space bar (`$21`), which pauses it at `$725F` and resumes it in the loop at `$72C2`.
- **Serial:** SKCTL, SERIN, SEROUT and SKREST are used by the boot's SIO only. The mover
  writes SKCTL `$03`.
- **Paddles:** POT0–7 are read by the OS VBI only.

**Chips reached through pointers.** Most chip accesses use constant or chip-indexed
addresses. A drawing routine stores through zero-page pointers that point into the chips:

- `$7E96` and `$8B74` (`STA ($80),Y`) write POTGO;
- `$7E9D` (`STA ($82),Y`) writes WSYNC;
- `$7EA5` (`LDA ($80),Y`) reads ALLPOT;
- `$8B76` (`STA $D30B,X`) writes WSYNC.

They run a few times per run.

## Timing

- **WSYNC:**
  - in the DLIs before their register writes, up to 23 a frame;
  - in the VBI;
  - in main code on lines 0–3, 149 and 257–265;
  - by SETVBV (a read).
- **VCOUNT:** read by main code at `$55FE` (the alley's delay loop, which acts at VCOUNT
  `$41`) and `$38CB` (the Oops! colours), with values `$00–$9B` (lines 0–311 over NTSC and
  PAL).
- **The PAL register** (`$D014`) is never read by the game or the OS, so the game cannot tell
  PAL from NTSC. The same chip-read hook sees TRIG0–3, CONSOL and the collision registers.
- **Pacing:** the game is paced by main-loop passes in CPU time, with a delay loop of `$9800`
  turns. Only the sound, RTCLOK and the collision read follow the VBI. So on a PAL Atari its
  logic runs at the rate of the CPU's free cycles, faster than on NTSC on the tapes, and its
  sound at 50 Hz ([source inventory](source-inventory.md), "CPU budget").

## Access volume

Over the 23,789 game frames of all runs, there are 11.3 million chip accesses, 475 a frame on
average. The polling and delay loops dominate them:

| Register | Accesses | Per frame | Most in a frame | Where |
|---|---|---|---|---|
| VCOUNT read | 4,266,459 | 179 | — | the alley's delay loop at `$55FE`, and the Oops! colour loop |
| CONSOL write and read | 1,830,403 and 1,806,614 | 77 and 76 | 819 (writes) | the title's START poll at `$7488–$748B` |
| COLPF2 write | 511,244 | 22 | 1,110 | the Oops! loops; the DLIs |
| NMIST read | 387,696 | 16 | — | the OS NMI dispatch |
| COLPM2, WSYNC, COLPF3, HPOSP2 write | 178,000–202,000 each | 8 | 23–24 | the DLIs |
| RANDOM read | 136,577 | 6 | — | 91 sites |

Every other register takes fewer than 7 accesses a frame on average. The VCOUNT reads are the
alley's delay loop; the CONSOL accesses are the title's polling loop ([source
inventory](source-inventory.md), "CPU budget").

## CPU

- **Opcodes:**
  - The boot loader uses 34 opcodes.
  - The game uses 100: 98 documented, plus LAX abs (`$AF`, 26 sites) and LAX abs,Y (`$BF`,
    7 sites; the room set-up at `$1C2F` and `$1D1B` among them).
  - No other undocumented opcode and no BRK runs. The opcode at every executed address is
    the same on every execution (T12).
- **Decimal mode:**
  - SED runs at `$36F1`, `$378D`, `$740A` and `$7412` in main code, and at `$5D08` in the
    game's VBI.
  - Decimal ADC and SBC run at `$36F2`, `$3791`, `$379D`, `$740B` and `$7414`, and at `$5D0C`
    and `$5D14` in the VBI.
  - Every SED is followed by its CLD within a few instructions. On the tapes no interrupt
    ran with D set except the VBI's own block. The DLI at `$8BEF` runs a CLD (`$8BFD`).
- **Writes to code:**

| Writer | Byte | Count | Class |
|---|---|---|---|
| `$6F91`, `$6F99` | `$6FA7–$6FA8` | 32,846 each | the operand of the STA at `$6FA6` |
| `$6F94`, `$6F9E` | `$6FAC–$6FAD` | 32,846 each | the operand of the STA at `$6FAB` |
| `$3B41`, `$3B4A`, `$3B4F` | `$3C29–$3C2A` | 36 | the operand of the LDA at `$3C28` |
| `$3AB6` | `$3B72` | 6 | an opcode: RTS (`$60`, from ROWCRS) written over itself |
| `$454F` | `$4580` | 18 | an opcode: BCC (`$90`) or Y; on the tapes always `$90` over itself |

This table is what the survey's runs record: a store to a byte that has already executed.
The [static map](static-map.md) (`annotations/self-modifying.csv`) has the complete set,
over NTSC and PAL runs of every tape, with two more kinds of evidence:
- patches made before an instruction first runs: `$1FA1`, and in the PAL runs `$8AE9` and
  `$8BA6`;
- constant stores into code that never run: `$1EFE` over the opcode at `$1E31`, and `$48B0`
  over `$3B72`.

## ROM data

- **The font:** the game's code reads the OS character set at `$39EB` and `$494A`, eight runs of
  bytes in `$E008–$E39F`.
- **CHBASE `$E0`:** ANTIC displays the ROM font on title bands and in the pause.
- **Nothing else:** no other ROM byte is read as data by game code. So O9 (the character set
  may ship) covers all the ROM data the game uses.

## Amiga mappings

The natural Amiga counterpart of each Atari mechanism the game uses, and what Rescue on
Fractalus did (its pinned commit, read 2026-11-12). The plan is INFERRED, and the
architecture's runtime surfaces follow it. Lines are Atari scanlines.

| Atari, as the game uses it | Amiga counterpart | Rescue on Fractalus |
|---|---|---|
| VBI: an NMI at line 248, after the display; OS stages 1–2, then the game's deferred VBI | VERTB (level 3) comes at the top of the frame, about 44 PAL lines before the display. A copper interrupt (COPER) on the line after the display matches the Atari's phase, which the game's VCOUNT waits and HITCLR timing see | VERTB with the exec vector replaced (+9.4% over the server chain), a fixed per-frame order, and RTCLOK advanced by the main loop |
| DLIs: up to 25 a frame. They write colours, HPOS, SIZE, CHBASE and HSCROL, after a WSYNC | The translated handler counts its cycles; its writes become presenter inputs at the lines atari800's line timing gives them, and copper MOVEs in the next frame (O11). A handler the translator can evaluate runs outside any interrupt when the frame needs its steps, or replays its last run's steps while the bytes it read are unchanged (O14, T17). The room's `$8BEF` replays as well: RANDOM, which it stores into AUDF2, is read again at each replay. A handler that reads a chip register other than RANDOM would keep a copper interrupt at its line ([runtime](runtime.md), "The DLIs") | did not run DLIs. Each DLI became fixed copper WAITs and MOVEs, with colours read from the cells the DLI used |
| Keyboard IRQ: the OS handler puts the key in CH, and the game reads the space bar | the CIA-A serial-port interrupt (level 2) through `ciaa.resource`, with the handshake. Rawkey to KBCODE and POKEY's keyboard IRQ, which the next VBI delivers through the OS's dispatch and handler (`osKeyboardIrq`: CH, debounce, ATRACT reset; [runtime](runtime.md), "Input") | `keyboardHandler` on `ciaa.resource` (its 2 ms handshake starved the main loop; 270 µs works), `kAtariKeys`. CH never filled |
| POKEY timer IRQs | CIA timers would be the natural counterpart; the game never enables them | not used either |
| Display list: modes 2, 4, 6 and 7, LMS per screen, a few display lists | the copper list rebuilt from the display list at each change: bitplane pointers per band, two bitplanes for mode 4. A character line converts to bitplanes through the font and lookup tables, marked dirty by display stores (T9) | hand-built copper lists per scene, cells decoded from the glyphs with dirty flags (1,662 to 65 raster lines). No display-list interpreter |
| HSCROL per band (alley), HSCROL and VSCROL (love screen) | BPLCON1 per band for horizontal fine scroll (one colour clock is two lowres pixels, so 0–15 colour clocks are 0–30 pixels, beyond BPLCON1's 15: the coarse part moves the bitplane pointer). VSCROL as the glyph rows the conversions take: from v at the VSCROL region's first mode line, to v at the line that ends it | the game never wrote HSCROL or VSCROL. Its scroll moved BPLxPT from the VBI only |
| CHBASE per DLI band | a presenter input per band: the conversion uses the band's character set | the glyph decoding read the sets directly |
| Colours: shadows per frame, DLI bands, and the Oops! VCOUNT loop | copper MOVEs to COLORxx per band through `kAtariPalette`. The VCOUNT loop as MOVEs per line, from the values and lines it wrote | `atariToOCS` on the shadow cells, with fixed copper bands |
| Players and missiles: single-line DMA, double width, reuse down the frame by DLIs, PRIOR `$11`/`$18` | player n on sprite n and missile n on sprite 4 + n, players 0 and 2 and missiles 0 and 2 in colour 1 of their pair, the others in colour 2: COLPMn each, the missiles COLPF3 in fifth-player mode. A player and its missile on one pair would share a colour 1 (MEASURED: players and missiles of different colours share lines on the tapes). A double-width player 2 or 3's right half on sprite 4 or 6 as colour 3; that sprite's missile on its line on a free sprite of 4–7 (all COLPF3 under the fifth player), player 3 and the missiles in front of a half cleared under it. Bit doubling by table; one block per sprite and copper list, a word pair per scanline; HPOS by SPRxPOS moves down the frame. PRIOR `$11` as BPLCON2 `$0024`; `$18` the same, with the players' pixels (and a missile's under a player) cleared where the playfield shows PF0 or PF1; any other PRIOR with an object on show stops | one block per sprite for the whole display (no re-arming); double width as two channels; a fixed BPLCON2 per list |
| Collisions: P0PL, P1PL and M0–M3PL between HITCLR and the read, any line | built in software (`src/runtime/collide.cpp`), from PM memory as ANTIC fetched it and the positions per line ([runtime](runtime.md), "Collisions"). CLXDAT groups a sprite pair into one object, so it cannot tell M0 from P0 | not modelled: the game read none |
| POKEY audio: four channels, 1.79 MHz, the high-pass filters, poly4/5/17 | one Paula channel per POKEY channel, set from the latch at each VBI (the game writes from its VBI): loops of windows of the channel's level, the filtered ones exact or beat loops (O13), noise from tables (O12), volume-only a stream of main code's timed writes (O16) ([runtime](runtime.md), "The sound") | `update_paula_channel` with poly tables, volume baked into the samples at volume 64, per-VBI batching. No high-pass, no volume-only |
| RANDOM, read anywhere | the 17-bit polynomial stepped by elapsed time. The host lockstep replays the reference values | `rof_pokey_random`, a 17-bit LFSR |
| WSYNC and VCOUNT | WSYNC: a wait for the next line (VHPOSR), or nothing where the write after it becomes a copper MOVE. VCOUNT: VPOSR mapped to the Atari line, halved | WSYNC dropped; VCOUNT = beam line / 2 |
| Joystick, trigger, CONSOL through the OS VBI | PORTA and TRIG0 from JOY1DAT and CIA-A PRA, polled at each VBI before the OS VBI service fills STICK0 and STRIG0; F1–F3 give CONSOL ([runtime](runtime.md), "Input") | `pollJoystick`, CONSOL on F1–F3; the shadows never filled |
| Pacing by main-loop passes in CPU time (a delay loop per pass), the sound by the VBI; the PAL register unread | O6: the runtime paces the passes by a guest cycle clock, an NTSC frame's passes each 50 Hz frame, waiting at the delay loops; the VBI at 50 Hz paces the sound as on a PAL Atari | PAL only |
