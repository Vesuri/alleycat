# Donors

Alley Cat is built from two donors (owner decisions O3 and O4), pinned by commit in
`manifest/donors.tsv`. Copy from the pinned commit, record each copied file and every local
change in `docs/donor-changes.md` (created with the first copy), and check the donor's newer
commits before copying. A generic fix goes back to AmigaXDev, not into a donor repo.

## Atari chip models: Rescue on Fractalus

Rescue on Fractalus is an Atari 8-bit port too, so its models of the Atari chips on the Amiga
are the starting point for every hardware service Alley Cat's translated code calls. The chip
models are wanted; its C transliteration of the 6502 code, its scene-specific renderers and its
game-specific hooks are not.

| What | Where in Rescue on Fractalus |
|---|---|
| Hardware bus seam: reads/writes of `$D000–$D7FF`, page-2 shadow writes, VBI/DLI registration, `JMP (abs)` dispatch | `src/platform/Platform.h`, `platform_c.h`, `platform_cbridge.cpp` |
| POKEY audio on Paula: divider and period tables, AUDCTL clocks, poly4/5/9/17 distortion, noise, RANDOM, channel updates | `src/platform/amiga/PlatformAmiga.cpp` (`build_poly_tables` … `update_paula_channel`, `audioInit`), `SfxMixerAssembler.s`; test `tools/pokey_divider_test.c`; rule in `docs/sfx-events.md` (poly-distortion pitch) |
| GTIA/PIA/POKEY input: PORTA joystick, TRIG0, CONSOL keys, KBCODE keyboard, CD32 pad | `PlatformAmiga.cpp` (`hwRead`, `pollJoystick`, `keyboardHandler`, `pollCd32Pad`), `docs/controls.md` |
| Register write side and the VBI: GTIA colours, PMG, ANTIC DMACTL/DLIST/CHBASE, VBI handler | `PlatformAmiga.cpp` (`hwWrite`, `vbiHandler`) |
| GTIA modes and colours on the Amiga: mode 9 via the copper, the Atari palette | `Gtia9CopperList.cpp`, `tools/gen_gtia9_pal.py` |
| Host ANTIC/GTIA model: display-list renderer, players/missiles, audio, input | `src/platform/sdl/PlatformSDL.cpp` (`renderAtariDisplay`, `renderPMGraphicsRange`, `buildPalette`, `audioCallback`) |
| Atari hardware facts already derived | `docs/atari-hardware.md`, `docs/hw-access.md`, `docs/hw-techniques.md`, `docs/scene-composition.md` |
| Reference-loop practice with atari800 (savestates, RAM extraction, POKEY recording) | `tools/extract_a8s_ram.py`, `docs/sfx-events.md` (method lines), `.claude/skills/atari-dl-analyzer/` |

Rescue on Fractalus builds its Amiga display per scene as hand-made copper lists. Alley Cat's
display layer instead takes the ANTIC display list and GTIA state the translated code
writes and presents them; the scene copper lists are examples of the mapping, not code to copy.

## Static translator: Secret Weapons of the Luftwaffe

X-Wing and Wing Commander 2 copied this translator and adapted it to their games; check their
current state (pinned too) for what generalised before copying from Secret Weapons of the
Luftwaffe.

| What | Where |
|---|---|
| Standing rules and guardrails G1–G8 | `AGENTS.md`, `docs/architecture.md`, `docs/translation-lessons.md` |
| Phase gates | `docs/phases.md` |
| Translator design and its pipeline modules | `docs/translator-design.md`; `translator/` (`image`, `decode`, `cfg`, `ir`, `sem`, `interp`, `flags`, `lower`, `emit`, `gen`, `check`, `smc`, `irq`) |
| Annotations | `annotations/` (entries, indirect, tables, self-modifying, HLE, runtime names) |
| Method and measurement | `docs/method-lessons.md`, `docs/perf-method.md`, `docs/speed-plan.md` |
| Interrupt delivery without polling | `docs/irq-plan.md` |

What changes for the 6502 (to settle in Alley Cat's translator design before generation):

- **Decoder and semantics** are new: 151 documented 6502 opcodes (and any undocumented ones the
  game executes, found by trace), the decimal flag (SED/CLD and BCD `ADC`/`SBC`), `BRK`, and
  the page-wrap of `JMP ($xxFF)` and zero-page indexing.
- **Oracle**: Unicorn has no 6502. The instruction and block differentials need an independent
  6502 core on the host (for example atari800's CPU core built as a library); choose and pin
  it.
- **Register contract**: A, X, Y and S fit in 68000 data registers; NZ from the last result,
  C in the X flag or a register, V and D materialised only where read.
- **Memory contract**: a 64 KB guest image, with `$D000–$D7FF` and the OS ROM as runtime
  surfaces. The 68000 faults on odd-address word access, so `(zp),Y` and `JMP (abs)` read
  their little-endian pointers as two bytes unless a proof shows alignment.
- **Interrupts**: VBI and DLI are the original's asynchronous state; deliver them as the x86
  ports deliver their timer interrupt (`docs/irq-plan.md` there).
- **Backend**: 68000, not 68020: no `.l` multiply/divide, no scaled index, no bitfields,
  no 32-bit branch displacements.
