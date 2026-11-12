# Translator design

The translator, runtime and test contract. The decoder, the images and the CFG are built
([static map](static-map.md)), and so are the host 6502 oracle, the IR semantics checked
against it ([6502 oracle](cpu-oracle.md)) and the host 68000 core ([host 68000
core](m68k-core.md)); the rest is not. The structure follows
Secret Weapons of the Luftwaffe's `docs/translator-design.md` at the commit pinned in
`manifest/donors.tsv`; its x86 contract does not carry over, so every contract below is
written for the 6502 and the 68000 ([donor changes](donor-changes.md)). Guardrails G1–G8
and the numbered lessons are in [translation lessons](translation-lessons.md); the running
port and the runtime surfaces in [architecture](architecture.md).

A contract is **decided** when an owner decision ([design](design.md)), the target or the
measurement its row names settles it, and **open** otherwise. Open item 11 settles every open contract before mass generation
(lesson 50), each with the measurement or proof behind it, and rewrites its section here.
Until then an open section is a proposal, and its numbers are not measured.

## Contracts

| # | Contract | Status | Settled by |
|---|---|---|---|
| T1 | Target: plain 68000 | decided (O2) | — |
| T2 | Data: no guest data in the output | decided (O8, O9) | — |
| T3 | Tooling and generated files | decided (G1, donor practice) | — |
| T4 | Registers | open | item 11: register pressure in the lowering, the cycle table |
| T5 | Memory and addressing | open | item 11: the cycle table; the addressing-mode mix is MEASURED ([source inventory](source-inventory.md)) |
| T6 | Flags | open | item 11: flag demand over the CFG ([static map](static-map.md)) |
| T7 | Decimal mode | open | item 11; the SED sites are MEASURED ([external surface](external-surface.md)) |
| T8 | Chip registers and the OS | open | item 11; the registers, OS entries and pointer accesses are MEASURED ([external surface](external-surface.md)) |
| T9 | Display stores | open | item 11; the display ranges are MEASURED ([external surface](external-surface.md)) |
| T10 | Calls and returns | open | item 11; the stack idioms and RTS targets are MEASURED ([static map](static-map.md)) |
| T11 | Indirect transfers | open | item 11; the indirect sites and targets are MEASURED ([static map](static-map.md)) |
| T12 | Self-modifying code | open | item 11; the code writes are MEASURED and classified ([static map](static-map.md)) |
| T13 | Interrupts | open | item 11: what the handlers touch; the handlers are MEASURED ([external surface](external-surface.md), [static map](static-map.md)) |
| T14 | Undocumented opcodes and BRK | decided (MEASURED: LAX against the oracle, `make test-6502`) | — |
| T15 | HLE | decided (G3) | — |

Secret Weapons of the Luftwaffe's decisions, and where each went:

| SWOTL | Alley Cat |
|---|---|
| D1 memory and calls | T5, T10 |
| D2 overlays | no overlays: two resident images, boot and game (lesson 17), both translated |
| D4 registers | T4 |
| D6 flags | T6 |
| D7 indirect transfers | T11 |
| D8 interrupts | T13 |
| D9 display | T9 and the presenter ([architecture](architecture.md)) |
| D10 sound | the POKEY runtime surface; no guest sound driver to translate separately |
| D11 strings | none: the 6502 has no string instructions |
| D15 memory | O5 |
| D16 self-modified code | T12 |

### T1 Target (decided)

Plain 68000 (O2). vasm assembles generated code with `-m68000`, so a 68020 form (`bfins`,
scaled index, `.l` branches, 32-bit multiply and divide, `extb`) fails the build. A word
or long access at an odd address faults on the A500; the host 68000 core faults on it too,
and rejects any instruction a 68000 does not run ([host 68000 core](m68k-core.md)).

### T2 Data (decided)

The translator never copies the original's bytes into its output (O8): no table, graphic,
text or sound data is folded into 68000 code or data. Immediates and absolute addresses
of the guest instructions are part of the translation. Read-only guest tables are read
from guest memory at run time. The Atari OS character set may ship (O9). The release
audit rejects any 64-byte block of the ATR, forwards or reversed, in any member.

### T3 Tooling and generated files (decided)

- Translator in Python 3.11, as the donors. Offline, so its speed is irrelevant.
- Generated files: `build/gen/<image>.s`, `support.s`, `program.s` (equates, runtime
  references, the dispatch table). Header: the SHA-256 of the translator sources, the
  annotations and the input image (G1, `make gen-check`).
- One assembly unit: `vasm -Felf` for the host core, `-Fhunk` for the Amiga.
- `make gen` prints the coverage (G6), the HLE table (G3) and the audits (spills,
  full-flag materialisations, dispatcher exits, loud-stop sites) against
  `tests/audit.csv`.

### T4 Registers (open)

Proposal:

| 68000 | Guest | Rule |
|---|---|---|
| d0 | A | low byte; upper bytes undefined |
| d1, d2 | X, Y | zero-extended words, so they index as `.w` directly |
| a4 | S | `base + $0101 + S`: push is `move.b dn,-(a4)`, pull `move.b (a4)+,dn` |
| a6 | guest memory | `base + $8000`: every zero-page and absolute operand is a `d16(a6)` |
| d6, d7, a0, a1 | scratch | computed addresses, pointer assembly, flag work |
| a7 | native stack | `jsr`/`rts` only |
| d3–d5, a2, a3, a5 | free | for the flag carrier, T6, and run-local reuse |

- A stack wrap out of page 1 (a push at S = `$00`, a pull at `$FF`) leaves `a4` outside
  the page. Proposal: the lowering checks nothing inline; a host monitor and a sync-build
  check catch it as a loud stop. Open: whether the game wraps S (the map).
- TSX/TXS convert between `a4` and X with one subtraction or `lea`.

### T5 Memory and addressing (open)

- The guest memory is a byte-exact little-endian 64 KB image in Fast or Chip RAM (O5),
  built at run time from the user's ATR by the translated boot (O8). Guest RAM diffs
  directly against atari800 captures.
- The game's work instructions by addressing mode, MEASURED ([source inventory](source-inventory.md),
  "CPU budget"): absolute 34.1%, relative 19.6%, implied 17.6%, immediate 15.0%, `abs,X`
  6.1%, zero page 4.4%, `(zp),Y` 1.7%, `abs,Y` 1.2%, `(abs)` 0.4%, `zp,X` under 0.1%.
- Zero page and absolute: `d16(a6)` with displacement `address − $8000`.
- Indexed `abs,X` / `abs,Y`: the 68000 has only an 8-bit displacement with an index, so
  the address is formed. Proposal: `lea (abs−$8000,a6),a0` and `(0,a0,d1.w)` where
  `abs ≤ $FF00` (no 16-bit wrap possible); otherwise the word sum `abs − $8000 + X` in
  d7 and `(0,a6,d7.w)`, which wraps at 16 bits exactly.
- `zp,X` and `zp,Y` wrap within page zero. Proposal: an exact byte sum in d7 unless a
  value-range proof shows `zp + X ≤ $FF`.
- `(zp),Y` and `(zp,X)`: the pointer is two bytes, and zero-page pointers sit at odd
  addresses, so they are read as bytes and assembled (`move.b`, `lsl.w #8`, `move.b`),
  or as `move.w` plus `rol.w #8` where the pointer address is proved even. The pointer
  wraps within page zero at `$FF`, as on the 6502. The oracle, atari800's core, reads `$0100`
  there instead; nothing the game runs reaches that case (DERIVED, `make static-map-check`,
  [6502 oracle](cpu-oracle.md)). Open: the cheapest exact form per site, from the cycle
  table (item 12).
- `JMP ($xxFF)` reads its high byte from `$xx00`, as the NMOS 6502 does.
- No guest word is ever accessed as a native word unless its alignment is proved (lesson
  42; T1).
- Proposal: stores to constant addresses outside the chip and display ranges need no
  check (AmigaXDev m68k optimisation §9). Indexed and indirect stores that may reach the
  chip page, ROM or display ranges are classified by T8 and T9.

### T6 Flags (open)

- N and Z: read from the CCR where the setter's 68000 instruction leaves them with 6502
  meaning and nothing between clobbers them; otherwise materialised.
- C: proposal: carried in the 68000 X bit with a polarity tracked statically along the
  CFG. `addx` and `subx` give ADC and SBC directly (SBC borrows on clear C, so X holds
  the inverted carry after it). CMP, CPX and CPY set C but not X on the 68000, so the
  tracked state also records whether the carry is in X, in C, or in a register, and with
  which polarity. Leaders and calls fix one canonical form.
- V: materialised only where read (BVC, BVS, PHP, BRK, an NMI entry).
- I: a state byte; it masks POKEY IRQs only (T13).
- D: tracked statically from SED and CLD (T7). PLP and RTI restore it dynamically; a P
  value that sets D where the static state says clear is a loud stop.
- B and bit 5: only in pushed images (PHP, BRK), as the 6502 writes them.
- Flag demand and liveness are global (donor `flags`); routine exits are all-live unless
  proved otherwise (lesson 29). PHP and PLP materialise and restore the full P.

### T7 Decimal mode (open)

The game runs SED: four blocks in main code and one in its VBI (`$5D08`), each closed by
CLD a few instructions later; seven ADC/SBC sites run decimal (MEASURED, [external
surface](external-surface.md)). Decimal ADC and SBC lower to `abcd`/`sbcd` with the NMOS
6502's carry and its documented N, V and Z behaviour where they are read (masked where
not, lesson 38). Invalid BCD digits follow the oracle exactly. Any other ADC or SBC that
meets D set is a loud stop.

The 6502 enters an interrupt with the interrupted D. On the tapes no handler ran with D set
except the VBI's own block, but a DLI can fall into a main-code SED block. Open: the
handlers' D at entry, from the footprint proof (T13): a handler with no ADC or SBC before
its own CLD is indifferent to it.

### T8 Chip registers and the OS (open)

- An absolute access to `$D000–$D7FF` lowers to a direct runtime entry for that register,
  read and write named separately (`gtia_r_m0pf`, `gtia_w_hposp0`): many registers read
  back something else than was written. The guest memory bytes of the chip page are
  never used.
- An indexed or indirect access that may reach the chip page is range-checked, with a
  loud stop on an unproved hit. The original does reach the chips this way: `($80),Y` and
  `($82),Y` stores at `$7E96`, `$7E9D` and `$8B74` (POTGO, WSYNC), a load at `$7EA5`
  (ALLPOT) and `STA $D30B,X` at `$8B76` (WSYNC) (MEASURED). Those sites dispatch a hit to
  the register's entry instead of stopping.
- WSYNC (in the DLIs, the VBI and main code) and VCOUNT (two main-code sites) are timing
  surfaces; their entries depend on T13.
- OS ROM (`$C000–$CFFF`, `$D800–$FFFF`): an executed OS address is a runtime service named
  by its entry. The survey found three: `os_siov` (the boot loader), `os_setvbv` and
  `os_xitvbv` (the game). No game code stores into ROM, so a store into ROM is a loud
  stop. Reads of ROM data are the font only (`$E000–$E3FF`, O9).
- OS RAM (page 2 shadows, RTCLOK, vectors) is plain guest memory, written by the
  runtime's OS services as the reference OS writes it.

### T9 Display stores (open)

A store that may hit display, character-set or PM memory (ranges in `annotations/` from
the survey) marks the presenter's dirty lines, at the store's width; runs mark once. The
survey's ranges ([external surface](external-surface.md)) are:

- screen memory `$B800–$BBEF`, `$A600–$A6C7`, `$5C30–$5C57` and `$7304–$732B`;
- character sets at `$5000`, `$8000` and `$B800`;
- PM memory `$A300–$A7FF`;
- the display lists, which the game rewrites (`$0642`).
Constant-address stores outside the ranges carry no mark. Without marks the presenter
must compare whole frames, which RoF measured at several frames' time (lesson 52).

### T10 Calls and returns (open)

- JSR and RTS are 13.3% of the game's work instructions and 22% of its cycles (MEASURED,
  [source inventory](source-inventory.md)), so their lowering weighs heavily on speed.
- The guest stack stays byte-exact.
- JSR pushes the guest return address − 1 (high byte first) and makes a native `jsr`.
- RTS pulls the two bytes, adds 1 and compares the address with the return site's; on a
  match it continues there with a native `rts`, otherwise it dispatches through the
  table (T11), which also serves the RTS-dispatch idiom (push an address, RTS).
- MEASURED ([static map](static-map.md)): the game has 23 `PLA PLA` pairs that drop a
  return address (9 run) and no TXS. Every traced RTS goes to a static JSR's return site,
  except two RTS-dispatch sites (T11).
- Open: how the native stack is reconciled when the guest drops a return with `PLA PLA`
  and returns to an outer caller or jumps on.
- RTI pulls P and the address and dispatches unless the site is the interrupted one
  (T13).

### T11 Indirect transfers (open)

`JMP (abs)` and RTS dispatch: a compare chain over the traced targets
(`annotations/indirect.csv`), then the dispatch table in `program.s` (guest address and
resident image → label), with a loud stop on a miss. Targets inside a self-modified region
are range-checked (lesson 57).

MEASURED ([static map](static-map.md)):
- The game has no JMP (abs). The boot loader has one, its exit through RUNAD.
- Two RTS sites dispatch: `$308C` to `$9363`, an entry of the jump table at `$932D`, and
  `$374A`, once, to `$0054`.
- The OS's JMP (VVBLKD) and JMP (VDSLST) reach the handlers of T13. In the port these are
  runtime deliveries, not guest sites.

### T12 Self-modifying code (open)

Every code write is classified by the map (lesson 21): operand, opcode, branch, call or
extent.

- Operand patch: the instruction reads its operand bytes from guest memory at run time.
  The code itself stays translated.
- A patched branch or call target: an explicit target set, checked at generation time
  (lesson 23), each patched value dispatching to its own label; another value stops.
- Opcode patch: a loud stop until it has a design (SWOTL's cell walk with exact
  invalidation is the precedent).

MEASURED and classified by the map ([static map](static-map.md),
`annotations/self-modifying.csv`): 15 bytes in 9 instructions.

- Operand patches: `$1FA1` (patched before it first runs), `$3C28`, `$6FA6`, `$6FAB`, `$8AE9`
  and `$8BA6`.
- Opcode writes:
  - `$3B72` (RTS, copied from ROWCRS) and `$4580` (BCC, or Y). On every run they rewrite the
    opcode already there.
  - `$1E31`, by a store at `$1EFE` that never runs.
- No patched branch or call target runs. The boot loader's patched JSR INITAD at `$076F`
  never runs and is a stop.

### T13 Interrupts (open)

- VBI and DLI are NMIs: SEI does not mask them. POKEY IRQs (keyboard, timers) respect I.
- MEASURED handlers:
  - four deferred VBIs through SETVBV;
  - six DLI handlers through VDSLST, up to 25 DLIs a frame;
  - one more of each that the game installs in code no run reaches (`$2E4F`, `$2F1D`;
    DERIVED by the map's vector check, [static map](static-map.md));
  - the OS keyboard IRQ handler, the only IRQ in play.

  No POKEY timer IRQ, serial IRQ or BRK runs in play ([external surface](external-surface.md)).
- Production: the translated handler runs from the Amiga interrupt (VERTB for the VBI, a
  copper interrupt for a DLI) on the guest stack below the interrupted S, as the 6502
  pushes the address and P; the interrupted 68000 registers are saved and restored.
- A generation-time proof of each handler's footprint (memory, chip registers, I and D,
  register transparency) classifies every main-code access as disjoint, masked, sync or
  monitored; a guest instruction lowered to several 68000 instructions that meets the
  footprint lowers to a single memory-touching instruction or fails generation. A host
  monitor checks every access (SWOTL `docs/irq-plan.md`).
- Sync points exist only in the test harness: host and replay runs take the reference's
  NMIs at its recorded points.
- Open: the recorded point. atari800 delivers an NMI between two instructions; the
  harness needs the PC and its visit count, not a per-instruction hook (lesson 56).

### T14 Undocumented opcodes and BRK (decided)

The decoder covers the 151 documented opcodes, plus the two undocumented ones the survey
found in executed code: LAX abs (`$AF`, 26 sites) and LAX abs,Y (`$BF`, 7 sites). LAX loads
the operand into A and X and sets N and Z from it, like LDA and LDX at once; MEASURED equal to
the oracle over every case of `make test-6502` ([6502 oracle](cpu-oracle.md)). Any other
undocumented opcode in executed code fails generation. BRK pushes the address + 2 and P with B
set, sets I and goes through the IRQ vector; the IR and the interpreter model it, and the
differential checks it. No BRK runs, so the lowering makes BRK a loud stop.

### T15 HLE (decided)

`annotations/hle.csv` (G3): guest range, service, reason, oracle. Empty by default; each
row authorized by the owner. At the range's first instruction `jsr rt_hle_<service>`;
callers stay generated. The first rows O6 calls for are the pass pacing at the delay loops
(open work, item 16); each still needs its own authorization.

## IR and semantics

`translator/sem.py` lifts each decoded instruction to a list of IR ops (`translator/ir.py`),
the donor's IR shape with 6502 contents:
- temporaries of 1, 8 or 16 bits; the guest registers A, X, Y and S; the flags N, V, D, I, Z
  and C (B and bit 5 exist only in a pushed P);
- value ops (`load`, the arithmetic, `zext`/`trunc`, compares, `select`) and the NMOS decimal
  results `dadd` and `dsub`;
- effects (`put`, `setflag`, `store`) and `flags kind`: the flags each kind writes are a
  table (`FLAG_KINDS`), for the flag demand of the lowering (T6);
- local control (`label`, `goto`, `br`) and the exits `jump`, `call`, `ret`, `rti` and `brk`;
  the stack traffic of calls, returns and BRK is explicit ops.

ADC and SBC branch on D at run time; the lowering fixes D statically (T6, T7). The NMOS 6502
defines every flag it writes, decimal mode included, so no flag is undefined and none is
masked (lesson 38). `translator/interp.py` runs the IR on a flat 64 KB and records every
access. `make test-6502` checks it against the host 6502 core ([6502
oracle](cpu-oracle.md)).

## Components

Built: `image`, `decode`, `cfg`, the map (`map`, `names`), the host 6502 oracle, `ir`, `sem`,
`interp` and the host 68000 core. The rest is to be built in phase 4 ([open work](open-work.md)
items 11–14). Copied where
[donors](donors.md) says the donor module is neutral; the rest is new.

| Module | Role | Source |
|---|---|---|
| `translator/image.py` | built: the proved boot and game images ([runtime image](runtime-image.md)) and the annotation reader | new, on the donor's structure |
| `translator/decode.py` | built: the table-driven 6502 decoder | new |
| `tools/oracle/` | built: the host 6502 oracle, atari800's `cpu.c` as `liba8cpu` ([6502 oracle](cpu-oracle.md)) | atari800; the perfect6502 driver from perfect6502 |
| `translator/cfg.py` | built: recursive descent from `annotations/` seeds, per resident image | donor framework, new 6502 edges |
| `translator/map.py`, `names.py` | built: `make map` and `make static-map-check` ([static map](static-map.md)), rough names | the donor's `tools/sweep.py` and `tools/code_writes.py` roles, new code |
| `translator/ir.py`, `sem.py` | built: IR ops; lifting of every decoded instruction | `ir` from the donor, 6502 contents; `sem` new on the donor's builder |
| `translator/interp.py` | built: host IR interpreter (the semantics under test) | donor structure, new 6502 state |
| `tests/m68k_core.py`, `uc.py` | built: the host 68000 core, Unicorn's M68000 model with the odd-address, instruction and exception checks, and `assemble` (vasm `-m68000`) ([host 68000 core](m68k-core.md)) | `uc.py` copied from the donor; the core new on its `M68k` class |
| `translator/flags.py` | flag demand and CCR reuse, carry polarity (T6) | donor framework |
| `translator/lower.py` | one instruction → 68000 text under T4–T9 | new |
| `translator/emit.py` | program mode: leaders, labels, transfers, calls (T10), dispatch (T11), `program.s` | donor framework |
| `translator/smc.py` | T12 forms | new |
| `translator/irq.py` | the T13 footprint proof | donor structure, new analysis |
| `translator/gen.py`, `check.py` | `make gen`, coverage, G1 header and regeneration check, G2 lint | donor |
| `translator/compute.py` | `kind=compute` HLE rows, if any are authorized | donor |
| `src/runtime/` | OS services, SIO from the ATR, chip models, interrupt delivery | RoF for the chip models ([donors](donors.md)); the rest new |
| `tests/` | the oracles below | donor harness structure |

## Annotations (`annotations/`, CSV)

In use ([static map](static-map.md)):
- by hand: `entries.csv` (seeds: the boot and game entries, and the handlers the vector
  check finds), `os.csv` (the OS entries guest code calls or jumps to), `handoffs.csv` (the
  jump from the boot image into the game) and `stops.csv` (reachable sites that never run
  and are not code to translate);
- written by `make map`: `indirect.csv` (site → traced targets) and `self-modifying.csv`
  (T12 sites, bytes and classes).

To come: `tables.csv` (jump and RTS-dispatch tables sized by evidence), `display.csv` (T9
ranges) and `hle.csv` (T15). The interrupt proof adds its bounds and sync files when T13 is
settled.

## Tests

| Target | What | Oracle |
|---|---|---|
| `make test-oracle` | the host 6502 core against perfect6502 over the decoder's opcodes, and Klaus Dormann's functional and decimal tests on it, with controls ([6502 oracle](cpu-oracle.md)) | perfect6502, Klaus Dormann's tests |
| `make test-6502` | the IR interpreter, instruction by instruction (random, boundary and every decimal ADC/SBC immediate) and on the images' short blocks, with access probes and its sabotage plants ([6502 oracle](cpu-oracle.md)) | the host 6502 core (`make oracle`) |
| `make test-m68k-core` | the host 68000 core: bare-model controls, 68000 controls and plants for odd addresses, 68020 forms, CPU directives and exceptions ([host 68000 core](m68k-core.md)) | the 68000's address-error and instruction rules |
| `make test-m68k` | each lowered instruction and short block in test mode (every exit through a stub, all flags live) | the host 6502 core, against the host 68000 core (`make test-m68k-core`) |
| `make test-blocks` | the generated program as emitted, from executed leaders to the first transfer, random states; the call and return protocol | the same |
| `make test-sabotage` | plants in every oracle above, each must fail (lesson 41) | — |
| `make test-guards` | G1 and G2 plants | — |
| `make test-host` | the whole program and a runtime stub on the host 68000 core, with the reference's I/O reads and NMIs replayed; registers and RAM at every NMI and named state | atari800 tapes (`reference/tapes.txt`) |
| `make test-amiga` | replay builds on the FS-UAE A500 model: RAM at the named states, decoded bitplanes and sprites | atari800 tapes and crops |

Every comparison counts its cases; zero cases fails (lesson 36).
