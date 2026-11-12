# Static map

The static and live map of the two resident images: what is code, how control reaches it, and
which code bytes the game rewrites. `make map` writes the generated annotations and
`make static-map-check` checks them. The checks compare a recursive descent over each image
(`translator/`) with the traces of every reference tape. Names are in `disasm/symbols.csv`.

## The method

**Images** (`translator/image.py`): the boot and game images are the reference captures
that `make test-image` proves equal to the model built from the ATR alone ([runtime
image](runtime-image.md)). A run's `disk.atr` must match the pinned SHA-256.

| Image | Capture | Holds | Survey phase |
|---|---|---|---|
| `boot` | the state `mover`, the first execution of `$0400` | the boot loader at `$0700–$087F` and the mover at `$0400–$0449`, as they run | 0 |
| `game` | the state `game-entry`, the first execution of `$932D` | the game after the move | 1 |

**Decoder** (`translator/decode.py`): it decodes the 151 documented opcodes from a table, plus
LAX abs (`$AF`) and LAX abs,Y (`$BF`), the two undocumented opcodes the game runs (T14). Any
other opcode at an instruction start is an error. The check compares the table with the
survey's opcode table, which is derived by bit rules (`tools/survey.py`).

**Descent** (`translator/cfg.py`): recursive descent, never a linear sweep (lesson 14).
- It follows fall-through, branches, JMP abs and JSR. It stops at RTS, RTI and JMP (abs).
- A JSR is assumed to return to the instruction after it.
- A JMP or JSR into the ROM must be an entry in `os.csv`.
- A jump into the other image must be a row of `handoffs.csv`.
- A `stops.csv` site is neither decoded nor followed; the translator emits a loud stop there.
- Overlapping instructions, flow out of RAM, an opcode it doesn't decode and BRK are errors.

**Traces** (`tools/map.sh`): every tape of `reference/tapes.txt`, in NTSC and in PAL, under
`refrun --survey`. Besides what [external surface](external-surface.md) lists, the survey
records, for the map:
- each instruction's bytes at its first execution;
- each code write with its old and new byte (a write to a byte that has already executed);
- every traced control-flow edge out of RAM code: a non-sequential step that is not an
  interrupt entry or an RTI.

The PAL runs replay the NTSC-timed input, so they play differently and reach code no NTSC
tape does.

**Indirect transfers**, found to a fixpoint: each traced target seeds the descent again. A
target that turns out to be the return site of a JSR the descent reached later is dropped,
and the descent from the kept rows must equal the fixpoint.

| Kind | What |
|---|---|
| `jmp-ind` | a guest JMP (abs) |
| `os-vector` | an OS ROM JMP (abs) into guest code: the boot entry, the deferred VBIs, the DLIs |
| `rts-dispatch` | an RTS to an address that is not the return site of any static JSR |

**Code writes:** every write into a static instruction is classified by the byte it writes:
`opcode` or `operand` (T12). Three kinds of evidence find them:

| Evidence | What it catches |
|---|---|
| `traced` | the code-write record, a write to an already executed byte |
| `first-run` | an instruction's bytes at its first execution differ from the image, so something patched it before it ran |
| `static` / `static-unexecuted` | a constant-address store in static code that targets static code, whether it ran or not |

**Vectors:** every static store to an interrupt vector must resolve to a constant target, and
that target must be a seed (lesson 11). A handler that no run installs is still translated
(lesson 16). The vectors are VDSLST and the other page-2 vectors (LDA #lo / STA … LDA #hi /
STA), and VVBLKI/VVBLKD through LDX #hi, LDY #lo, LDA #6 or #7 before JSR SETVBV.

## The annotations

| File | Written by | What |
|---|---|---|
| `entries.csv` | hand | the seeds: the boot entry `$0706`, the init `$0714`, RUNAD `$0400`, the game entry `$932D`, and the two handlers only the vector check finds |
| `os.csv` | hand | the OS entries: SIOV and SETVBV (calls), XITVBV (jump) |
| `handoffs.csv` | hand | the mover's `JMP $932D` from the boot image into the game |
| `stops.csv` | hand | the reachable sites that never run and are not code to translate |
| `indirect.csv` | `make map` | every traced indirect transfer into guest code, by site |
| `self-modifying.csv` | `make map` | every code write, by instruction and byte |

`make map` also gives every code entry without a name an INFERRED rough name in
`disasm/symbols.csv` (`translator/names.py`):
- **Entries:** a JSR target, a seed, an indirect target.
- **Name:** `<role>_<address>`, where the role comes from the chip registers and OS variables
  that the routine's own static body touches: `sound`, `pmg`, `collision`, `random` and so
  on, or `sub` when it touches none.
- **Rows already in the file stay as they are.**

## The check

`make static-map-check` fails unless:
- the descent has no error, and the decoder agrees with the survey's table;
- the committed generated annotations equal the rebuilt ones, and every code entry has a name;
- every executed RAM byte is a static instruction start or operand byte of its image, with
  the executed opcode, and its bytes at first execution equal the image's, except in a
  classified operand byte;
- every traced edge is static: a branch or JMP/JSR target, a return to a static JSR's return
  site, a `jmp-ind` or `rts-dispatch` target, or the handoff;
- every code write is classified and its writer is a static store, and no stop site runs;
- every OS ROM transfer into guest code is an RTS to a return site, an RTI to an executed
  instruction, or an `os-vector`;
- every vector install resolves to a seed, or into the ROM (the mover's VBREAK high byte,
  `$E0`);
- nothing reaches the oracle's one deviation ([6502 oracle](cpu-oracle.md)): no `(zp,X)`, no
  `(zp),Y` with its pointer at `$00FF`, no code write into a `(zp),Y` operand, and no traced
  opcode write that makes an indirect instruction.

Each control must fail the check on its own problem:

| Sabotage | What it breaks | The check fails on |
|---|---|---|
| `no-dli` | the traced DLI targets but one are dropped | 179 executed starts unclassified |
| `first-run` | classified operand bytes are not exempt | the six patched-before-run bytes |
| `decoder` | LAX abs decodes as two bytes | the table cross-check |
| `no-stops` | `stops.csv` is ignored | the descent reaching bytes that are not code |
| `no-vector-seeds` | the two vector-check seeds are dropped | their installs |
| `zp-wrap` | every `(zp),Y` counts as a pointer at `$00FF` | all 101 of them |

## The map

MEASURED over the 14 runs (`make static-map-check`, 115.8 million traced edges, 2,086
distinct):

| Image | Static instructions | Executed | Never executed |
|---|---|---|---|
| `boot` | 187 (430 bytes) | 175 (405 bytes) | 12: the INITAD path (`$0769–$076C`), the failure hang (`$070D–$0712`), the byte reader's error and high-count branches |
| `game` | 9,577 (21,932 bytes) | 7,797 (17,882 bytes) | 1,780 |

The NTSC tapes alone execute 7,237 game instructions, as the CPU budget counts
([source inventory](source-inventory.md)). The PAL runs add 560: they play the fishbowl (room
5, `$867F–$8EED`) longer than any NTSC tape and reach a few other branches. The 1,780 static
instructions that never run are unproven, not dead (lesson 16). The translator translates
them all.

**Indirect transfers:**

| Image | Site | Kind | Targets |
|---|---|---|---|
| `boot` | `$F2E2` JMP (`$0004`) | `os-vector` | `$0706` |
| `boot` | `$07AB` JMP (RUNAD) | `jmp-ind` | `$0400` |
| `game` | `$E829` JMP (VVBLKD) | `os-vector` | `$407B`, `$5859`, `$5CEC`, `$9360` |
| `game` | `$E896` JMP (VDSLST) | `os-vector` | `$4956`, `$49A3`, `$49F4`, `$5ABA`, `$76E3`, `$8BEF` |
| `game` | `$308C` RTS | `rts-dispatch` | `$9363`, an entry of the jump table of JMPs at `$932D` |
| `game` | `$374A` RTS | `rts-dispatch` | `$0054`, the RTS in ROWCRS (once) |

- **No JMP (abs) in the game.** The only one in guest code is the boot loader's exit.
- **Vectors:** VVBLKI, VIMIRQ, VKEYBD and the other POKEY vectors never reach guest code; the
  keyboard IRQ is the OS's.
- **Handlers no run installs:** the game installs seven DLI handlers and five deferred VBIs
  statically. One of each is in code no map run reaches: the deferred VBI `$2E4F` (SETVBV at
  `$2B5C`) and the DLI `$2F1D` (VDSLST at `$2C76–$2C7D`). They are seeded through
  `entries.csv`. INFERRED: that code, entered by `PLA PLA; JMP $2B40` at `$3453`, is a screen
  of its own with its own VBI and DLI, which no tape reaches.

**Code writes** (`annotations/self-modifying.csv`): 15 bytes in 9 instructions.

| Instruction | Class | Writers | Evidence |
|---|---|---|---|
| `$1E31` LDA abs | opcode | `$1EFE` (from `$49F3`) | static-unexecuted: the store never runs |
| `$1FA1` LDA abs,X | operand (2 bytes) | `$1F96`, `$1F9C` (from `$938E–$938F`) | first-run: patched before it first runs, so no code-write record sees it |
| `$3B72` RTS | opcode | `$3AB6` (from ROWCRS); `$48B0` (from `$1F51`, never runs) | traced, static |
| `$3C28` LDA abs,X | operand (2 bytes) | `$3B41`, `$3B4A`, `$3B4F` | traced |
| `$4580` BCC | opcode | `$454F` | traced: always the BCC already there |
| `$6FA6`, `$6FAB` STA abs,X | operand (2 bytes each) | `$6F91`, `$6F99`, `$6F94`, `$6F9E` | traced |
| `$8AE9`, `$8BA6` STA abs,Y | operand (2 bytes each) | `$8ACA`, `$8AD0`, `$8B8A`, `$8B92` | first-run and traced, PAL random-106 only |

**Stack idioms** (T10): the game has 23 `PLA PLA` pairs that drop a return address, and 9 of
them run (`$1F2F` among them, before a `JMP $1B1E`). It has no TXS. The boot loader has
neither. Every traced RTS goes to a static JSR's return site except the two `rts-dispatch`
sites above.

**Stops** (`annotations/stops.csv`):
- `boot` `$076F`, the JSR to INITAD, whose operand the loader patches and which never runs.
- `game` `$6381`, `JMP $542E` into bytes that are not code, which never runs.
