# Alley Cat

Amiga 500 port of *Alley Cat* (Synapse Software, 1983, Atari 8-bit). The game's 6502 code is
translated offline to 68000 assembly with a static translator built on Secret Weapons of the
Luftwaffe's (also used by X-Wing and Wing Commander 2). The Atari chips the translated code
drives come from Rescue on Fractalus's models ([donors](docs/donors.md)). The translator is the
product, and the original running under atari800 is the ground truth. Current scope: setup
only (the original pinned and inspected, plan written). Read `docs/open-work.md` first.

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

## Docs

| Doc | Read it when |
|---|---|
| `docs/open-work.md` | always first: the work queue |
| `docs/design.md` | owner decisions, the target, the feasibility risk |
| `docs/architecture.md` | the target shape: runtime surfaces and their donors, contract proposals, validation layers |
| `docs/donors.md` | copying from Rescue on Fractalus or Secret Weapons of the Luftwaffe; the 6502-specific contract questions |
| `docs/phases.md` | before committing work of a new phase |
| `docs/source-inventory.md` | the original's files, hashes, boot record and machine |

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
its header and boot record.
