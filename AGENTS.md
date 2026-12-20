# Alley Cat

Amiga 500 port of *Alley Cat* (Synapse Software, 1983, Atari 8-bit). The game's 6502 code is
translated offline to 68000 assembly with a static translator built on Secret Weapons of the
Luftwaffe's (also used by X-Wing and Wing Commander 2). The Atari chips the translated code
drives come from Rescue on Fractalus's models ([donors](docs/donors.md)). The translator is the
product, and the original running under atari800 is the ground truth. Current scope: phase 7
(performance); phases 1–6, the reference loop, the static and live map, the 6502 semantics,
the 68000 backend, the first vertical slice and the whole game (on the `a1200-030` setup),
are done. Read `docs/open-work.md` first.

## Rules

- Commit directly to `main`, one verified coherent change per commit. Author and
  committer: Vesa Halttunen <vesuri@jormas.com>. Unsigned (`commit.gpgsign` and
  `tag.gpgsign` false, repository-local), `core.hooksPath=/dev/null`, no Co-Authored-By
  or other trailers. Never change global Git settings.
- Never commit original or byte-derived material: the ATR, the loaded image, generated
  code or tables, disassembly (except `disasm/symbols.csv`), captures, savestates, traces,
  screenshots, audio. They live in ignored `ref/`, `tmp/`, `build/`, `disasm/`. Check
  `git status --ignored` before adding new files. Commit names and hashes only.
- The original under atari800 is the ground truth. Preserve the original's decisions;
  implement the services it calls. Unknown opcodes, control flow, code writes, chip or OS
  accesses and interrupts are named loud stops, never guessed successes.
- No performance claims without matched-workload measurements.
- Never kill emulators or debuggers by process name (`pkill atari800`, `pkill fs-uae`,
  `pkill gdb`); other projects run them. Kill only this project's recorded PIDs. Never edit
  a running shell launcher.
- No personal paths or paths into other projects in tracked files. Name other projects by
  name. `~/.local` and `~/.local/share/amiga` are the allowed conventions.
- Pin inputs by SHA-256 or commit in `manifest/` and verify them before use. Leave the
  originals untouched.
- Before writing a chip model or a translator part, copy it from its donor at the pinned
  commit where it exists ([donors](docs/donors.md)) and record the copy and its changes.
- Shell scripts must work with macOS `/bin/bash` 3.2.
- `docs/open-work.md` is the only work queue; remove completed items in their commit.
  Docs describe the current state; history belongs in Git.
- Names live in `disasm/symbols.csv` once analysis begins. Addresses are 6502 guest
  addresses, never Amiga or emulator host addresses. Label evidence MEASURED, DERIVED or
  INFERRED.
- Owner decisions live in `docs/design.md` and change only with owner authorization.

## Translator rules

Copied from Secret Weapons of the Luftwaffe's standing rules at the commit pinned in
`manifest/donors.tsv` ([donor changes](docs/donor-changes.md)). Guardrails G1–G8 and the
numbered lessons: `docs/translation-lessons.md`.

- Guest code reaches the Amiga only as translator output. Never hand-port a guest routine to
  C or assembly, never edit generated files, never fix output by hand: fix the translator or
  `annotations/` and regenerate. Hand-written code is the runtime only (Atari chip models,
  OS services, interrupt delivery, display, audio, input), named by surface item, never by
  guest address. A native replacement of a guest routine needs an HLE table entry with a
  reason and an oracle.
- Phase gates in `docs/phases.md` are hard. A milestone counts only if its pixels come from
  generated code.
- Correctness needs tests against the original and positive completion signals: 6502
  semantics against the pinned host 6502 core, generated 68000 code on a host 68000 core,
  the whole game in lockstep with atari800. Never compare the port with itself. A timeout or
  an unreached probe is not a pass; negative observations need controls.
- Generation fails rather than emitting a plausible stub: an unknown opcode, OS entry or
  chip register, an annotation that is not an instruction start, an unresolved target.
- Settle a contract in `docs/translator-design.md` before code depends on it; a contract
  marked open is a proposal, not a decision.
- Reusable scripts live in `tools/` and are named in the doc that uses them. The method
  behind every committed number is in a committed tool or its commit message. A script
  stays in `tmp/` only if nothing committed names or relies on it.
- Reuse what the sibling ports learned: it is merged in AmigaXDev's docs; do not
  re-derive it.

## Validation scope

Copied from Secret Weapons of the Luftwaffe, as above.

- Run only the gates relevant to the changed code and its affected callers, consumers and
  shared contracts. State the selected checks and why before running them.
- Translator or shared runtime changes: the affected differential, guard and sabotage
  tests and the relevant host and replay tapes. Broaden when shared memory, flags, control
  flow, interrupts or other cross-cutting contracts change.
- Chip-model changes: that model against atari800 on the same guest state, and the
  target checks that show its output.
- Audio-only changes: the POKEY divider and distortion checks against atari800 and their
  sabotage. Build and smoke the Amiga image for platform changes. Do not rerun translator
  or whole-game suites for isolated audio synthesis.
- Docs-only changes: consistency and diff checks. Build and release changes: the affected
  builds, image audits and launch and package checks.
- Keep every selected check, oracle and tolerance. Scope by dependencies, never by
  whether a test passes. Run the full gate suite only when the impact spans its suites or
  the owner asks. Green results for unchanged inputs stand.
- Each commit runs its selected checks once, on the final tree (`docs/checks.md`: the checks
  of each file, their cost). Iterate with the narrowest command; never rerun a check whose
  inputs have not changed since it passed. Profiles only for a performance figure.
- Checks stay short: a plant stops at its first finding, independent runs go in parallel,
  and a check that grows past a few minutes is made shorter, not run less carefully.

## Docs

| Doc | Read it when |
|---|---|
| `docs/open-work.md` | always first: the work queue |
| `docs/checks.md` | before running any check: which checks a change needs, and their cost |
| `docs/design.md` | owner decisions, the target, the feasibility risk |
| `docs/architecture.md` | the target shape: runtime surfaces and their donors, validation layers |
| `docs/translator-design.md` | translator, runtime or test contract: T1–T16, all decided, and the measurements behind them |
| `docs/translation-lessons.md` | building any translator part: guardrails G1–G8 and the numbered lessons |
| `docs/donor-changes.md` | copying from a donor: what was copied and changed |
| `docs/donors.md` | copying from Rescue on Fractalus or Secret Weapons of the Luftwaffe: what each donor offers |
| `docs/phases.md` | before committing work of a new phase |
| `docs/reference-loop.md` | running the original: refrun, its states, input scripts, dumps, traces and checks |
| `docs/runtime-image.md` | the boot loader, the `$0400` mover and the proved image at the game's entry |
| `docs/external-surface.md` | what the original uses of the OS, the chips and the CPU, each item's runtime owner, and the Amiga mapping |
| `docs/source-inventory.md` | the original's files, hashes, boot record and machine |
| `docs/static-map.md` | the static and live map: the images, the descent, the annotations, indirect transfers and code writes |
| `docs/cpu-oracle.md` | the host 6502 oracle: atari800's core as a library, its cross-check, its one deviation, and the semantics differential against it |
| `docs/m68k-core.md` | the host 68000 core: Unicorn's M68000 model, the 68000 checks it lacks, and their proof |
| `docs/amiga-build.md` | the Amiga build: the framework copy, the entry, flags and link audit, the A500 setup, `run.sh`, `debug.sh`, `diag_run.sh` |
| `docs/runtime.md` | the runtime: the ATR check, the guest memory, the OS cold start, SIOV, the entries and stops, the takeover, the boot check |
| `docs/release.md` | the release: the archive, the WHDLoad slave, the installer, the Workbench start, their checks |

## Shared environment and knowledge

Shared guidance starts at `~/.local/share/amiga/docs/index.md`: read the rows that match the
task. It routes to the playbooks (this project follows `docs/playbooks/new-port-playbook.md`,
its translator rules and §7 "x86 translated or recovered", applied to the 6502), the references
and the shared tools (`docs/environment.md`, "Shared tools"). The environment comes from
AmigaXDev's `make setup` and `make brew-extras` (atari800); `amiga/env.sh` sources
`~/.local/share/amiga/env.sh`. Generic lessons go into AmigaXDev's docs (edit them there and
run `make share`); this repository keeps what is specific to Alley Cat.

## Build

`make fetch` downloads the original into `ref/`; `make inspect` verifies its hash and prints
its header, boot record and load stream. `make atari800` builds the patched reference,
`make ref-boot` runs the boot tape, `make ref-tapes` every tape, and `make test-ref` checks the
reference loop.
`make test-image` proves the runtime image against the reference, `make survey` surveys the
external surface over every tape and checks its owners, and `make budget` measures the CPU
budget per frame over every tape in NTSC and PAL. `make map` writes the static map's
generated annotations and rough names, and `make static-map-check` checks the map against
the traces of every tape. `make oracle` builds the host 6502 oracle (atari800's core), and
`make test-oracle` cross-checks it against perfect6502 and Klaus Dormann's tests.
`make test-6502` checks the IR semantics (`translator/ir.py`, `sem.py`, `interp.py`) against
the oracle, with its sabotage plants.
`make test-m68k-core` proves the host 68000 core (`tests/m68k_core.py`): odd-address faults,
68000 instructions only, exceptions. `make contracts` measures what the translator contracts
rest on (`tools/contracts.py`): stack depth, flag liveness, decimal mode, addressing and the
handlers' footprint.
`make gen` translates both images into `build/gen/` (`translator/gen.py`) and prints the
interrupt proof, the HLE table, the audit and the coverage; `make gen-check` holds G1 and G2.
`make test-m68k` checks the lowering instruction by instruction and on short blocks, and
`make test-blocks` the generated program block by block and each cacheable DLI handler whole
against its log bound (`translator/dlipath.py`), against the oracle, each with its sabotage
plants. `make test-host` runs the whole generated program on the host 68000 core
in lockstep with every tape (`tools/host.sh`, `tests/m68k_host.py`), with the OS ROM on the
host 6502 core as the runtime stub, under the interrupt footprint monitor, and its plants;
`make test-stress` runs it with each NMI moved to a drawn 68000 instruction boundary (T13).
`make feasibility` predicts the 68000
load per screen from `make budget`'s profiles and `build/gen/cycles.csv`
(`tools/feasibility.py`).
`make test-os` checks the runtime's OS VBI services (`src/runtime/vbi.cpp`) against the ROM on
the host 6502 core (`tests/os_diff.py`), with its plants. `make test-pace` checks the pacing rows
(`translator/hle.py`) on the host 68000 core against the translated loops they replace, and the
guest clock (`src/runtime/clock.cpp`) against its definitions (`tests/pace_diff.py`), with
plants. `make test-present` checks the presenter's host model (`src/runtime/present.cpp`)
against atari800's frames of the loading screen, the title, the alley, the rooms, the love
screen and the message screens' colour loops, with their DLIs, players and missiles (`tests/present_diff.py`), its DLI timing model against every
DLI instruction atari800 runs on the tapes (`tests/dli_timing.py`), the DLIs' step recorder
and cache replay and the colour entries on the host 68000 core (`tests/dli_record_diff.py`,
`tests/dli_replay_diff.py`, `tests/col_entry_diff.py`), the access log's entries `rt_keep` and
`rt_pm_store` there and its resolution (`tests/access_entry_diff.py`,
`tests/access_log_diff.py`), the table handlers' tables against their generated code
(`tests/dli_table_diff.py`), the table DLIs' batch on the host 68000 core
(`tests/dli_table_run_diff.py`), and the bands' cache against the presenter without it (`tests/place_cache_diff.py`), with plants.
`make test-collide` checks the collision model (`src/runtime/collide.cpp`) against every
collision read atari800 makes on the tapes (`tests/collide_diff.py`), with a shifted-player
control and plants.
`make test-sound` checks POKEY on Paula (`src/runtime/sound.cpp`) against atari800's own sound
engine (`tests/pokey_oracle.c`): every divider, a sweep of the distortions, clocks and filters, and
every tape's POKEY stream, exact and, for noise (O12) and beat loops (O13), statistical
(`tools/sound_check.sh`, `tests/sound_diff.py`), volume-only streams of timed writes, the eel
shock's among them, sample by sample (O16, `tests/sound_stream_diff.py`), and the AUDC entries
on the host 68000 core (`tests/audc_entry_diff.py`), with plants.
`make amiga` builds the Amiga executable (`amiga/out/AlleyCat`) from `make gen`'s program and
the runtime, with its link audit. `make test-amiga` checks the audit's and the chip tables'
plants, and on the A500 setup the launch (a disk other than the pinned ATR is refused), the
quit, and the boot: the translated boot reaches `$932D` with the reference's RAM, the VBI
then advances RTCLOK, the game reads RANDOM on the guest clock, and the loading screen and the
title, decoded from the bitplanes and sprites, match atari800's frames and the title the A500's
real video; and on the a1200-030 setup the joystick tape plays from the title's fire button into
the alley and quits, and the alley's bands, from the keeps, match atari800's frame and the
real video ([Amiga build](docs/amiga-build.md),
[runtime](docs/runtime.md)). `make test-input` runs the keys and joystick tapes on the
a1200-030 setup with their controls, and checks the alley's pacing against the reference's
(`tools/amiga_input.sh`, `tools/amiga_input_check.py`). `make test-route` runs the game's route
there, steered closed loop by `tools/a500_steer.py` into a room, Oops!, a life lost, game over and
the title again, with the speed and the pacing (`tools/amiga_route.sh`,
`tools/amiga_route_check.py`).
`make whdload` assembles the WHDLoad slaves into `build/whdload/`, after `make amiga` (their
patch list's offset comes from the executable, `tools/whdload_patches.py`), `make release` builds
`dist/AlleyCat-$(cat VERSION).lha` from a clean tree (`tools/package_release.py`) and audits it
(`make release-check`, `tools/check_release.py`), `make test-whdload` runs the game under WHDLoad
(`tools/test_whdload.py`), and `make test-release-installer` the installer under Installer 43 and
the installed icon's Workbench start, with plants (`tools/test_release_installer.py`)
([release](docs/release.md)).
