# Donors

Alley Cat is built from two donors (owner decisions O3 and O4), and its release (O17) from the
sibling ports' releases, pinned by commit in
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

What the pinned commit offers, by surface (read 2026-11-12):

| Surface | Reusable | Not reusable |
|---|---|---|
| POKEY on Paula | `build_poly_tables` … `update_paula_channel`, `audioInit`, `rof_pokey_write`, `pokey_random_step` (~950 lines of `PlatformAmiga.cpp`). One Paula channel per POKEY channel, wavetables per distortion, writes applied per VBI. Tests: `tools/pokey_divider_test.c` (against atari800's mzpokeysnd), `tools/poly_dist_test.c`, `tools/paula_model.py` | `SfxMixerAssembler.s` is RoF's own SFX priority logic, not a mixer. Volume-only mode and the AUDCTL high-pass bits are not modelled |
| Input | `pollJoystick`, `keyboardHandler`, `kAtariKeys`, CONSOL on F1–F3, `docs/controls.md` | the OS shadows `CH`, STICK and STRIG are never filled; the flight-only key stand-ins |
| Takeover and VBI | `run()` (View, copinit, DMACON, INTENA) and the VERTB replacement (+9.4% over exec's server chain) | the scene updates inside `vbiHandler`; RTCLOK ownership keyed on RoF vectors |
| Colours | `amiga/assets/atari_pal.h` `kAtariPalette[256]`, the formula in `tools/gen_gtia9_pal.py` | — |
| Amiga display | the sprite rules: colours shared per pair, VSTOP re-arm, quad width on 2–4 sprites (`docs/sprite-multiplex-plan.md`) | everything else: per-scene copper lists and decoders with hard-coded addresses. There is no display-list interpreter, DLIs never run on the Amiga, and modes 2, 3, 5, 8–C and scrolling are absent |
| Host ANTIC/GTIA | `renderAtariDisplay` and `renderPMGraphicsRange` (~550 lines) as a skeleton | as a reference: modes 2 and F use the wrong colour registers, modes 8–C draw blank, the PMG order and PRIOR are approximate, collisions read 0, VCOUNT is fake and WSYNC is ignored. RoF's own rule is to validate against atari800, not this model |
| Hardware seam | the idea of direct entry points (`rof_pokey_write`, `rof_pokey_random`), C ABI callable from asm | the generic `bus_read` → C bridge → virtual `hwRead` path, measured too slow on the A500 |
| Reference practice | the FIFO monitor (`atari800 … < fifo`, `kill -INT`, DLIST/GTIA/WRITE/SAVESTATE), `tools/extract_a8s_ram.py` (state parsing; its RAM anchors are RoF code bytes), `.claude/skills/atari-dl-analyzer/` | the states were captured by hand. There is no deterministic run-to-state on the atari800 side |

Alley Cat's display layer takes the ANTIC display list and GTIA state the translated code
writes and presents them. So the presenter is new runtime code built on the colours and
sprite rules above. RoF's scene copper lists are examples of the mapping, not code to copy.
Neither donor models GTIA collisions.

RoF's measured lessons for a generic model on the A500:

- Converting a full screen per frame takes several frames. Marks from the writers cut the
  cockpit from 1,662 to 65 raster lines.
- A `volatile` memory array costs 34 instead of 12 cycles per access.
- Audio volume below 64 produces artefacts.
- `__chip` initialisers are silently dropped.

## The release: Secret Weapons of the Luftwaffe, Rescue on Fractalus and Revs

The release ([release](release.md)) follows the sibling ports' releases at the pinned commits:

| What | Where |
|---|---|
| The Kickstart 3.1 kickemu slave and its makefile | Secret Weapons of the Luftwaffe: `whdload/SwotlSlave.s`, `whdload/Makefile` |
| The Installer script, the packager, the audit, the installer and WHDLoad tests | Secret Weapons of the Luftwaffe: `release/Install`, `tools/package_release.py`, `tools/check_release.py`, `tools/test_release_installer.py`, `tools/test_whdload.py` |
| The Workbench start protocol and the install icons | Rescue on Fractalus: `src/main.cpp`; `whdload/RoF Install.info`, `whdload/RoF Install/` |
| The retained version string, the refusal requester, the WHDLoad test's cache contract | Revs: `src/platform/amiga/version.s`, `PlatformAmiga.cpp` (`reportStartupFailure`), `tools/test_whdload.py` (`cache_policy`) |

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

What the pinned commits show (read 2026-11-12):

- **Source of the copies:** X-Wing and Wing Commander 2 both copied Secret Weapons of the
  Luftwaffe at `658fc60`.
  - `ir`, `interp`, `region`, `reuse`, `compact` and `compute` came through unchanged;
    `flags` and `support` within a few lines.
  - `cfg` (overlay managers), `emit`, `lower` and `irq` were adapted per game.
  - There is no shared translator library yet.
- **Backend:** it is 68020. The memory contract relies on word access at odd addresses, and
  the output uses `bfins`, scaled indexes and `.l` branches. Alley Cat's 68000 backend is
  new work on the same pipeline.
- **Carry-over:** the neutral parts carry over: `gen`, `check`, `compact`, `compute`, the
  frameworks of `cfg`, `flags` and `emit`, the annotation handling and the test harness's
  structure. `decode`, `sem`, `interp`, `lower`, `support` and the analysis in `irq` are x86.
- **Host 68000 core:** Unicorn (`$AMIGA_UNICORN`) through ctypes, set to M68020. Its M68000
  model exists too, but it neither faults on odd-address access nor rejects 68020
  instructions; Alley Cat adds both checks ([host 68000 core](m68k-core.md)).
- **Test and run shape:**
  - The test targets are `make test-x86`, `test-m68k`, `test-blocks`, `test-sabotage`,
    `test-host` and `test-amiga`.
  - The whole-game host run replays the reference's interrupts at sync points.
- **Pace:** the copies reached first pixels from generated code about 2 (Wing Commander 2)
  and 5 (X-Wing) working days after copying.
- **Lessons for a new translator:** X-Wing's `docs/port-plan.md` ("What SWOTL's history says
  to do differently") lists them:
  - Settle the memory contract before mass generation.
  - Make interrupts asynchronous from the start.
  - Build the cost meter before any speed step.
  - Find self-modifying regions in the map.
  - Do the display once.

Revs, another AmigaXDev port, carries perfect6502 and the 6502 test suites in its b2 clone
(`tools/b2/`, git-ignored there): perfect6502 under `submodules/`, b2's builds of Klaus
Dormann's tests under `etc/6502_65C02_functional_tests/`. The oracle cross-check takes them
from their upstreams at the commits that clone holds, and pins each file by URL, commit and
SHA-256 in `manifest/oracle.tsv` ([6502 oracle](cpu-oracle.md)).

What changes for the 6502 and the 68000 is in [translator design](translator-design.md)
(T1–T16, with SWOTL's decisions mapped onto them) and [donor changes](donor-changes.md).
