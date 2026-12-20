# Translator design

The translator, runtime and test contract. The decoder, the images and the CFG are built
([static map](static-map.md)), and so are the host 6502 oracle, the IR semantics checked
against it ([6502 oracle](cpu-oracle.md)), the host 68000 core ([host 68000
core](m68k-core.md)) and the 68000 backend (`make gen`); the runtime is in part ([runtime](runtime.md)). The structure follows
Secret Weapons of the Luftwaffe's `docs/translator-design.md` at the commit pinned in
`manifest/donors.tsv`; its x86 contract does not carry over, so every contract below is
written for the 6502 and the 68000 ([donor changes](donor-changes.md)). Guardrails G1–G8
and the numbered lessons are in [translation lessons](translation-lessons.md); the running
port and the runtime surfaces in [architecture](architecture.md).

A contract is **decided** when an owner decision ([design](design.md)), the target or the
measurement its row names settles it, and **open** otherwise. Every contract is decided
before mass generation (lesson 50), each with the measurement or proof behind it. The
measurements are `make contracts` (`tools/contracts.py`) and the targets each row names.
Changing a decided contract needs a new measurement or proof, recorded here.

## Contracts

| # | Contract | Status | Settled by |
|---|---|---|---|
| T1 | Target: plain 68000 | decided (O2) | — |
| T2 | Data: no guest data in the output | decided (O8, O9) | — |
| T3 | Tooling and generated files | decided (G1, donor practice) | — |
| T4 | Registers | decided (MEASURED: S range, temporaries, `make contracts`) | — |
| T5 | Memory and addressing | decided (MEASURED: indexed bases, pointer parity, `make contracts`) | — |
| T6 | Flags | decided (MEASURED: flag liveness and carry pairs, `make contracts`) | — |
| T7 | Decimal mode | decided (MEASURED: static D per site, handlers' D, `make contracts`) | — |
| T8 | Chip registers and the OS | decided (MEASURED: chip sites, `make survey`, `make contracts`) | — |
| T9 | Display stores | decided (MEASURED: store classes, `make contracts`) | — |
| T10 | Calls and returns | decided (MEASURED: stack depth, `make contracts`) | — |
| T11 | Indirect transfers | decided (MEASURED: `make static-map-check`, `make contracts`) | — |
| T12 | Self-modifying code | decided (MEASURED: `make static-map-check`) | — |
| T13 | Interrupts | decided (MEASURED: the handlers' footprint, `make contracts`) | `make test-host`, `make test-stress` |
| T14 | Undocumented opcodes and BRK | decided (MEASURED: LAX against the oracle, `make test-6502`) | — |
| T15 | HLE | decided (G3) | — |
| T16 | Pacing and the timing surfaces | decided (O10: option A, its three HLE rows, the lag dropped) | — |
| T17 | DLIs on the copper | decided (O14; MEASURED: the read instant, `tools/dli_readtime.sh`; the repeats, `tools/dli_repeat.py`) | `make test-present`, `make test-blocks` |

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
- One assembly unit, `program.s`, assembled by `make gen` with vasm `-m68000 -Felf` into
  `program.o`. The Amiga build links that object with the runtime, and its sections are `.text`,
  `.data` and `.bss`, so they merge into the three a debugger relocates ([Amiga
  build](amiga-build.md)). The host core assembles the images' text with stub entries
  (`tests/m68k_blocks.py`).
- Branches are `.w`. Cold paths (return mismatches, code-write stops, flag trampolines, the
  checked paths' hits) follow the next point the text does not fall into, so they stay in a
  `.w` branch's range. A branch vasm still finds out of range is widened and the program
  generated again until it assembles: a `bra` becomes a `jmp`, and a conditional branch goes to
  a `jmp` in the cold lines, so its not-taken path is unchanged. MEASURED: 21 in the game.
- `build/gen/cycles.csv` holds the static 68000 cycles of each emitted guest instruction's
  main path, not taken and taken, with its fall-through lines and the guest clock's lea (its
  `clock` column, T16) (`translator/cycles.py`, from
  Motorola's timing tables). It also holds both with every 68000 instruction rounded up to a
  multiple of 4 cycles, an upper bound for the A500's Chip bus, where the 68000's accesses take
  alternate slots. The support helpers count by their straight path; the runtime entries are
  not counted, but their calls are, with the entries each row calls on its main path (its
  `entries` column). `make feasibility` weighs it ([design](design.md), "Feasibility").
- `make gen` prints the coverage (G6), the HLE table (G3) and the audits against
  `tests/audit.csv`, where a count above its expected value fails. They are full-flag
  materialisations, dispatcher exits, stop sites, code-write checks, decimal helpers, run-time D
  tests, masked shifts and flag saves. The register contract has no spill path.

### T4 Registers (decided)

| 68000 | Guest | Rule |
|---|---|---|
| d0 | A | low byte; bits 8–31 undefined |
| d1, d2 | X, Y | zero-extended words: bits 8–15 are always 0, so they index as `.w` directly |
| a4 | S | `base + $0100 + S + 1`: push is `move.b dn,-(a4)`, pull `move.b (a4)+,dn` |
| a6 | guest memory | `base + $8000`: every zero-page and absolute operand is a `d16(a6)` |
| d6, d7, a0, a1 | scratch | computed addresses, pointer assembly, flag work |
| d3, d4, d5, a2, a3 | carriers | the flag carriers of T6 and run-local reuse |
| a5 | the guest clock | the 6502 cycles main code has run (T16) |
| a7 | native stack | `jsr`/`rts` and interrupt delivery only |

- X and Y are written only by byte operations (`move.b`, `addq.b`, `subq.b`), so bits 8–15
  stay 0. This is a lowering rule: the G2 lint (`make gen-check`) rejects any other write to d1
  or d2.
- S never wraps out of page one, so `a4` needs no inline check. MEASURED: over every
  state dump of the 14 map runs, no page-one byte below `$01E7` was written after the OS's RAM
  clear, so S never went below `$E6`. It starts at `$FB` at the game's entry. The game has no
  TXS and no TSX, so nothing else sets S (`make contracts`). The host monitor stops loudly if
  `a4` leaves page one.
- Register pressure: no instruction's IR holds more than 5 temporaries at once, and only 122
  instructions reach 5 (MEASURED, `make contracts`). Some of these are the guest registers
  themselves (d0–d2), so the 4 scratch registers and 6 carriers leave room. The audits of T3
  count spills, and the target is 0.
- Why these forms (DERIVED from Motorola's M68000 timing tables, and AmigaXDev's m68k
  optimisation guide):
  - `move.b d16(a6),d0` takes 12 cycles, against 16 for `abs.l`.
  - A push or pull through `a4` takes 8 cycles. With S in a data register, the index form
    would take 14 cycles plus the S update.

### T5 Memory and addressing (decided)

- **The image:** the guest memory is a byte-exact little-endian 64 KB image in Fast or Chip
  RAM (O5), built at run time from the user's ATR by the translated boot (O8). Guest RAM diffs
  directly against atari800 captures.
- **The addressing-mode mix** of the game's work instructions, MEASURED ([source
  inventory](source-inventory.md), "CPU budget"):

  | Mode | Share |
  |---|---|
  | absolute | 34.1% |
  | relative | 19.6% |
  | implied | 17.6% |
  | immediate | 15.0% |
  | `abs,X` | 6.1% |
  | zero page | 4.4% |
  | `(zp),Y` | 1.7% |
  | `abs,Y` | 1.2% |
  | `(abs)` | 0.4% |
  | `zp,X` | under 0.1% |

- **Zero page and absolute:** `d16(a6)`, with displacement `address − $8000`.
- **`abs,X` and `abs,Y`:** `lea (abs−$8000,a6),a0`, then `(0,a0,d1.w)` or `(0,a0,d2.w)`.
  - MEASURED: no base of the 914 static sites (912 game, 2 boot) is above `$FF00`, so none can
    wrap at 16 bits.
  - A base above `$FF00` fails generation.
- **`zp,X` and `zp,Y`:** an exact byte sum in d7, then `(0,a6,d7.w)` after `eori.w #$8000`, so
  the address wraps within page zero as on the 6502.
  - MEASURED: the only sites are `$7273` and `$72E0`, run 3 turns each, so the cost is
    immaterial.
- **`(zp),Y` and `(zp,X)` pointers:**
  - Read as a word, `move.w zp−$8000(a6),d7`, then `ror.w #8,d7`. A word read at an odd
    address would fault (T1), so an odd pointer is read as two bytes instead.
  - MEASURED: the pointers of all 101 static `(zp),Y` sites (97 game, 4 boot) sit at even
    addresses, none at `$FF`, and there is no `(zp,X)`. So the cost is 12 + 22 cycles, against
    46 for assembling two bytes (DERIVED).
  - The 16-bit sum with Y wraps as on the 6502 (`add.w d2,d7`).
  - The oracle's zero-page-pointer-wrap deviation is not reached ([6502 oracle](cpu-oracle.md)).
- **`JMP ($xxFF)`** reads its high byte from `$xx00`. The only JMP (abs) is the boot loader's
  `JMP ($02E0)`.
- **Alignment:** no guest word is accessed as a native word unless its alignment is proved
  (lesson 42; T1).
- **Stores** to constant addresses outside the chip page, ROM and the display ranges need no
  check (AmigaXDev m68k optimisation §9). The others are classified by T8 and T9.

### T6 Flags (decided)

MEASURED by `make contracts`: flag liveness over the CFG, with each JSR taking its callee's
summary (the flags it reads first, and those it writes on every path).

| Game | N | V | Z | C |
|---|---|---|---|---|
| readers | 257 | 3 (all PHP) | 759 | 761 |
| setters whose flag is live after them | 237 of 4,979 | 4 of 378 | 745 of 4,979 | 708 of 1,359 |
| live at a leader (of 1,733) | 29 | 7 | 22 | 138 |

- **N and Z** are read from the CCR when the setter's 68000 instruction leaves them with 6502
  meaning and nothing between clobbers them. Otherwise the setter's result byte is kept in a
  carrier, and the reader tests it (`tst.b`).
  - A leader with N or Z live (29 and 22 of 1,733) takes the carrier form.
- **C:**
  - The carry is tracked statically along the CFG by where it is and with which polarity:
    the X bit in 6502 polarity, the X bit inverted, the C bit inverted, or a carrier register.
  - ADC and SBC use `addx` and `subx`, so they need the carry in X.
  - CMP, CPX and CPY set C but not X, and with inverted polarity, since the 68000 borrows
    where the 6502 carries. A CMP-family carry read by an ADC or SBC is moved into X (109
    pairs). The 339 read by a branch stay in the C bit, inverted.
  - MEASURED carry pairs (setter → reader, 850 in all, 209 across a leader or a call):
    CMP/CPX/CPY → branch 339, CLC → ADC 163, CMP/CPX/CPY → ADC 71, ADC → ADC 58, SEC → SBC 45,
    CMP/CPX/CPY → SBC 38, SBC → branch 27, ASL → ADC 17, LSR → ADC 11, a handler entry → ADC
    10 (T8: C = 0 there), the rest under 10 each.
  - At leaders, calls and returns the canonical form is the X bit in 6502 polarity. MEASURED:
    C is live at 138 leaders, at 13 callee entries and at 17 return sites.
- **V** is computed only where it is live: 4 ADC setters (`$6F81`, `$79A3`, `$7A41`,
  `$7CB4`), each read by a PHP. There is no BVC or BVS in the game.
- **I** is a state byte. It masks the keyboard IRQ only (T13). The game has one SEI
  (`$1CFF`) and one CLI (`$4DB3`).
- **D:** T7.
- **B and bit 5** exist only in pushed images.
- **PHP** pushes the exact P: N, V, D, I, Z and C, with B and bit 5 set. **PLP** restores
  every flag. MEASURED: the game has three PHP/PLP pairs (`$700D`, `$79B7`, `$7A49`), each a
  few instructions apart.
- **Liveness** is global, with routine summaries: a callee's first reads, and the flags it
  writes on every path. An RTS reached after a dropped frame has every flag live (lesson 29;
  MEASURED: none in the game). Routine exits are all-live unless proved otherwise.

### T7 Decimal mode (decided)

- **D is tracked statically** from the game's entry, where P = `$B1`, so D is clear (MEASURED,
  the `game-entry` capture). SED and CLD set it; a call passes it into its callee, and the
  return site takes it from the callee's RTS sites. PLP takes the D of its PHP.
- **Main code:** MEASURED (`make contracts`), every ADC and SBC has one static D:
  - 309 run binary;
  - 11 run decimal: the 7 measured sites (`$36F2`, `$3791`, `$379D`, `$740B`, `$7414`, and the
    VBI's `$5D0C`, `$5D14`) and 4 in code no run reaches (`$2D31`–`$2D6D`, after its own SED).
- **Lowering:** a decimal ADC or SBC calls a support helper, `rt_adc_d` or `rt_sbc_d`
  (`translator/support.py`). It has the NMOS 6502's exact semantics: carry, N, V and Z as the
  oracle computes them, and invalid BCD digits included. `abcd` and `sbcd` were not used. DERIVED from
  the M68000 manual: their N and V are undefined and their Z is sticky, while the NMOS 6502
  derives N, V and Z from its intermediate sums, and their results for invalid digits differ
  from the 6502's. The sites are few: MEASURED by `make gen`, 11 helper
  sites and 48 run-time tests. `make test-m68k`'s bcd corpus runs every A, operand and carry,
  with D static and tested at run time.
- **Handlers** run with the interrupted D. Neither the 6502 nor the OS clears it on the way
  in: DERIVED from the ROM in the reference image, since the NMI entry (`$E891`) and VBI
  stage 1 (`$E71D` to `JMP (VVBLKD)` at `$E829`) run no CLD.
  - MEASURED: six handlers read D before they write it (`$2E4F`, `$407B`, `$49A3`, `$5859`,
    `$5CEC`, `$9360`; `$49A3` is a DLI), at 47 ADC and SBC sites.
  - So the 47 handler sites, and the one that no static path reaches (`$2E3F`), lower with a
    run-time test of a D state byte, with both forms.
  - Main code keeps the state byte: every SED and CLD also sets or clears it.
  - Any other ADC or SBC whose static D is not known fails generation.
- **Why this matters:** on the tapes no handler ran with D set except the VBI's own block. But
  a VBI or DLI that interrupts one of main code's SED blocks computes in decimal on the
  original, and the port does the same.

### T8 Chip registers and the OS (decided)

- **Absolute accesses** to `$D000–$D7FF` lower to a direct runtime entry for that register,
  with read and write named separately (`gtia_r_m0pf`, `gtia_w_hposp0`), because many
  registers read back something else than was written.
  - The guest memory bytes of the chip page are never used.
  - MEASURED: 297 constant-address stores in the game, and 3 in the boot.
- **Inline registers** (`chips.INLINE`): a register whose entry only moves one byte is accessed
  by that move when the access is by constant address at the register's own address and outside
  DLI code: a CONSOL write is `move.b src,rt_latch_consol`, CONSOL's latch byte, and a CONSOL read
  uses `rt_in_consol`, the input's byte, as its operand. The flag model takes the move's own
  effects; an entry's call keeps none.
  - Why: the title's console poll (the write at `$7488`, the read at `$748B`) made 464 of its 466
    runtime calls a frame, each a `jsr` and an `rts`, 36 cycles over the move.
  - DLI code keeps the entries: the DLIs' recorder and replay see chip accesses there (T17).
  - `tools/runtime_entries_check.py` holds each symbol to its entry's byte. The host harnesses
    put the symbol at the register's guest address: the differential and the block runs' plain
    RAM, as their stubs model the entries; the host run replays the access from its memory hook
    against the reference's, as an entry's.
- **Indexed accesses with a constant base in the chip page** lower to the chip's indexed entry
  with the computed address. The runtime decodes the register, and stops loudly outside the
  chip page.
  - MEASURED: 16 sites, all stores in `$D000–$D3FF`: `$2A2D`, `$2E91`, `$2E97`, `$3FD1`,
    `$598C`, `$5997`, `$5ADB`, `$5AFC`, `$5DAD`, `$5DB3`, `$5E27`, `$5E2E`, `$72BC`, `$73A0`,
    `$73B7` and `$8B76`.
  - No other `abs,X` or `abs,Y` base range reaches the chips. One reaches ROM: the font read
    `LDA $E080,X` at `$494A`.
- **Indirect accesses:** every `(zp),Y` access checks its effective address for `$C000` and
  above, the chip page and the ROM, with one compare and an out-of-line hit path.
  - A chip address there goes to the register's entry. This is MEASURED at `$7E96`, `$7E9D`
    and `$8B74` (POTGO, WSYNC), and at the load at `$7EA5` (ALLPOT).
  - A ROM address is read from ROM data, which is the font only (O9). A store into ROM is a
    loud stop.
  - The pointers are not bounded statically (97 game sites over 10 pointers), so all of them
    keep the check.
- **Timing surfaces:** WSYNC and VCOUNT are entries of the runtime's timing model (T13).
- **OS ROM:** an executed OS address is a runtime service named by its entry. The survey
  found three: `os_siov` (the boot loader), `os_setvbv` and `os_xitvbv` (the game).
  `annotations/os.csv` lists them, and any other one fails the descent.
- **OS RAM** (the page-two shadows, RTCLOK, the vectors) is plain guest memory. The runtime's
  OS services write it as the reference OS writes it.
- **The VBI service** reproduces what ROM stage 1 leaves for the deferred handlers. That
  includes C = 0 at `JMP (VVBLKD)`, which three VBIs read in their sound code (`$5EED`,
  `$5EF7`, `$5FAE`, `$60A8`; `$5859` at `$588C`) (MEASURED: C live at their entries).
  - DERIVED from the ROM: stage 1 clears `$027C–$0283` every frame (the loop at `$E7EB`), so
    the last carry before the jump comes from `ROL $027F,X` (X = 4) of a zero byte.
  - The host run's lockstep checks it through the AUDF values.

### T9 Display stores (decided)

A store that may hit display, character-set or PM memory marks the presenter's dirty lines:
after the store, `rt_dirty` gets a non-zero byte for its 8-byte granule (one byte per 8 guest
bytes, 8 KB). Every such store marks; runs are not merged. DERIVED: a static mark is one
`st abs.l` (20 cycles), and merging a run would need a liveness pass over the stores for at most
25 static sites. The ranges ([external surface](external-surface.md)) are in
`annotations/display.csv`:
- screen memory `$B800–$BBEF`, `$A600–$A6C7`, `$5C30–$5C57` and `$7304–$732B`;
- the character sets at `$5000`, `$8000` and `$B800`;
- PM memory `$A300–$A7FF`.

How each store is classified (MEASURED counts in the game, `make contracts`):

| Store | Count | Mark |
|---|---|---|
| constant address outside the ranges | 1,575 | none |
| constant address in a range | 8 screen, 17 PM | a static mark |
| indexed, with a base range that meets a range | 48 screen, 52 PM, 6 character set | a computed mark |
| indexed, with a base range that meets no range | 298 | none |
| indirect | 75 | a computed mark on the effective address, always: `rt_dirty` covers all 64 KB, and the presenter reads only the display granules |

- MEASURED by `make gen`: 25 static and 186 computed marks, the boot's included. `make
  test-m68k` and `make test-blocks` check that every display byte the 68000 side writes has its
  mark.
- **PM stores and the collision model.** A store that may hit PM memory calls `rt_pm_store`
  first, with the address in `d6.w`, so the collision model keeps a byte that ANTIC has fetched
  already this frame ([runtime](runtime.md), "Collisions"). The call keeps every register and
  the CCR, so no flag is saved for it. It logs the store (T17 point 4, the access log), whose
  resolution marks the PM scanline in its page's row map and sets that page's bit, 3 through 7,
  for the presenter. The last such mark, indexed from `$A300`,
  carries across a vertical blank because
  that blank can come after the entry unmasks it and before the translated store lands.
  A pacing wait can retire the carried mark once it has collected it. The presenter keeps
  separate marks by page for the live bytes, the wait snapshot and each Copper buffer. A
  simple sprite patch takes the marks of its own player's page or the shared missile page.
  A size or position change on an empty range leaves the sprite words independent of
  other objects. The simple patch is eligible when every occupied row of each active
  player has normal width, and all occupied rows of each object agree on whether it
  starts inside the display's right edge. A missile's occupied rows use its own two
  bits in the shared byte. The test uses the same selected PM bytes as the row builder.
  A PM-only change may keep the last complete picture when the display list, bands,
  plane marks, palette and DLI delivery still agree. For independent sprites, compare
  the affected data words and the positions at occupied rows against that list. An
  object wholly outside the window in both pictures contributes no pixels. The reuse
  check leaves each sprite buffer's own marks intact until that buffer is rebuilt.
  The general sprite builder uses the union because objects can cover each other on a row.
  When selected live or snapshot PM changes, the presenter updates each page's bitmap
  of nonempty groups of eight rows. The sprite scan skips empty groups of the enabled
  objects and reads the selected bytes within each group up to the next register band.
  A buffer's marks are cleared after it builds its sprite rows. A change to how those rows are placed
  or masked can require redrawing them even when their PM bytes match. When a build returns
  from the snapshot to live PM, it marks the display granule of each live byte that differs
  from the last selected snapshot. Existing display marks also remain eligible for conversion.
  The title wait at `$5726` starts a period in which GTIA's collision results are dead.
  DERIVED from the title path and its handlers at `$5859` and `$5ABA`, the title has no
  collision read and leaving for play passes the HITCLR at `$55B4` before the alley's
  first read at `$6B73`. The runtime may omit the frame-end collision walk until HITCLR.
  It still checks the frame's DMA and keeps PM bytes that ANTIC already fetched, including a
  byte fetched before HITCLR on a line drawn after it. A collision read during this period
  stops.
  The collision scan keeps a generation for the collecting frame's top. Restarting or taking
  the top advances it, as does a deferred VBI write that changes a collision register there.
  Within a generation, the scan advances through the appended HPOS and SIZE writes and the
  indexed DLI notes. If the notes overflow, it scans the unindexed tail from the last note or
  its previous step cursor, whichever is later. A new generation starts from the new top.
  Candidate pairs depend only on the resulting extents. The latches filter those candidates
  at each walk, and HITCLR clears the latches while keeping the scan and fetched PM bytes.
  Cache each candidate's common occupied rows by the two effective occupancy maps. The maps
  combine live PM and the bytes ANTIC already fetched. Recompute the common rows when either
  map changes. The walk clips those rows to its current interval and uses the current timed
  DMA and position registers and fetched byte values for the overlap test. A presenter drain
  carries its PM row marks to the collision model, which also reads incoming marks and refreshes
  those rows of a dirty page. Startup and SIOV invalidate entire pages. A pending store's page
  remains marked after the VBI, since that VBI can fall before the store itself.
  - A constant or indexed store in PM memory always calls.
  - A pointer store's test on the way to RAM compares with `$A300`, PM memory's start, not
    `$C000`. Below it the store goes on as it did. At or above it, a cold path sends `$C000` on
    to the chips' pointer path, `$A300–$A7FF` to `rt_pm_store` and then the store, and
    `$A800–$BFFF` to the store. Generation fails unless there is one PM range, below `$C000`.
  - MEASURED by `make gen`: 163 PM store checks, 107 of them pointer stores. On the A500 the
    boot reached the loading screen at the 358th vertical blank on two runs. A build with no
    check emitted reached it at the 353rd, as before the model. With the PM test as two compares
    after the `$C000` one, the boot reached it at the 370th.
  - The oracle: `make test-m68k` and `make test-blocks`, whose states point a block's pointer
    stores into PM memory in a third of the cases, with the plants `pm-store-dropped` (no call),
    `pm-store-late` (the call after the store), `pm-store-range` (the PM test a page short) and
    `pm-store-start` (the test on the way to RAM a page late).
- **Display lists.** The known display-list ranges in `annotations/display.csv` use the same
  store marks. A Copper structure can retain its fetched bytes while their granules are clear.
  It compares the bytes of a marked run, or of any run outside those ranges. The presenter
  consumes display-list marks after the screen and character-set checks for the build.
- **Own bitplanes (O19).** The walk records the scanlines backed by each list's own planes.
  Each conversion marks only those rows as stale in all lists. A free list copies consecutive
  marked rows within one span of own planes. A new slot layout copies all its own rows before
  publication, which pairs the scrolled pixels with their Copper delays.
- Without marks, the presenter would have to compare whole frames, which Rescue on Fractalus
  measured at several frames' time (lesson 52).

### T10 Calls and returns (decided)

- **Why it matters:** JSR and RTS are 13.3% of the game's work instructions and 22% of its
  cycles (MEASURED, [source inventory](source-inventory.md)).
- **The two stacks:** the guest stack stays byte-exact. Each pending guest return address has
  a native frame: JSR pushes the guest return address − 1 (high byte first), then makes a
  native `jsr`.
- **The stack analysis:** `make contracts` computes the guest stack depth above the innermost
  pending return address, at every instruction. MEASURED:
  - the game's 218 RTS sites run at depth 0;
  - 2 dispatch at depth 2 (`$374A`, and `$308C` on its path from `$2E18`);
  - 20 PLA PLA sites pull a return address at depth 0;
  - there is no TSX or TXS, no RTS after a dropped frame and no unbalanced path.
- **The accepted exceptions:**
  - The depth conflicts are the pause's push and pull loops at `$7273`/`$72DF`, which
    balance: 3 turns each (DERIVED from their bounds).
  - `$308C` is the shared RTS (below).
  - One static call cycle (`$3A6D`) runs through an always-taken branch's fall-through.
  - The check fails on any other conflict.
- **RTS at depth 0** drops the two bytes (`lea 2(a4),a4`, which keeps the CCR) and makes a
  native `rts`; the return site does not compare them. The stack analysis rules out every path
  that pulls or pushes other bytes in between, so the pending return addresses can change only
  by a store into page one, and the stores are guarded instead:
  - generation fails on a constant or indexed store, or read-modify-write, whose range meets
    `$0100–$01FF` (MEASURED: none of the 2,439 store sites of the two images; zero-page
    indexed stores wrap within page zero);
  - a store through a run-time address (T8's checked path) tests for page one, and a hit is a
    loud stop (`rt_stop_stack`, the store's guest address in `d7`); one into page zero is made;
  - the runtime's own writes into guest memory stay out of page one: SIOV stops on a buffer
    that meets it, and the VBI service writes fixed OS addresses.
  - The interrupt delivery pushes below S, so it never reaches a pending address.
  - MEASURED on the budget tapes: the game runs 25 JSRs per store through a pointer in the
    alley and 100 on the title, so the test costs far less than the compare.
- **RTS at depth 2** dispatches through the table (T11) and leaves the native stack alone. The
  pushed address it pulls is not a native frame.
- **An RTS reached at both depths** is emitted once per depth. The predecessors at depth 2
  branch to the dispatching copy: `$2E18 JMP $308C` is the only one.
- **PLA PLA at depth 0** pulls the bytes into A as the guest does, and drops the native frame
  (`addq.l #4,a7`).
  - The analysis proves that this frame belongs to the pulled return address.
  - Three places drop two frames in a row (`$762F–$7632`, `$9053–$9056`, `$90B2–$90B5`).
  - The code after a drop runs in the outer frame. So a later RTS returns natively to the
    outer caller, and a JMP into a loop leaves no stale frame behind.
- **RTI** pulls P and the address. It ends a handler, returning natively to the interrupt
  delivery (T13). No game RTI runs outside a handler.
- **The boot-to-game handoff** (`JMP $932D`) resets the native stack.

### T11 Indirect transfers (decided)

`JMP (abs)` and the RTS dispatches go through a compare chain over the traced targets
(`annotations/indirect.csv`), then through the dispatch table in `program.s` (guest address
and resident image → label). A miss is a loud stop. Targets inside a self-modified region
are range-checked (lesson 57).

MEASURED ([static map](static-map.md), `make contracts`):
- The game has no JMP (abs). The boot loader has one, `JMP ($02E0)`, its exit through RUNAD.
- Two RTS sites dispatch at depth 2. `$308C` goes to `$9363`, an entry of the jump table at
  `$932D`. `$374A` goes, once, to `$0054`: the RTS in ROWCRS, which returns at depth 0 to the
  dispatching routine's caller.
- The OS's JMP (VVBLKD) and JMP (VDSLST) reach the handlers of T13. In the port these are
  runtime deliveries, not guest sites.

### T12 Self-modifying code (decided)

Every code write is classified by the map (lesson 21), and the lowering follows the class. The
writes are MEASURED and classified ([static map](static-map.md),
`annotations/self-modifying.csv`): 15 bytes in 9 instructions.

- **Operand patches:** `$1FA1`, `$3C28`, `$6FA6`, `$6FAB`, `$8AE9` and `$8BA6`.
  - The patched instruction reads its operand bytes from guest memory at run time, as a
    little-endian pair assembled in d7. Aligned pairs use one word read and a byte swap.
    The code itself stays translated.
  - A patched store whose decoded base lies in a whole PM page outside the keep set can
    lower a guarded path for the contiguous PM pages outside that set. The test uses the
    effective address after indexing and wrapping. A match calls `rt_pm_store` before the
    store and sets the ordinary dirty mark after it. Other addresses take the checked store
    with all its stack, chip, ROM, collision and keep checks.
  - The writers are plain stores.
  - `$1FA1` is patched before it first runs. `$8AE9` and `$8BA6` are patched only in the PAL
    runs.
- **Opcode writes:** `$3B72` (RTS, from ROWCRS) and `$4580` (BCC, or Y). On every run they
  write the opcode already there.
  - Each writer's store is followed by a compare with the translated opcode. An equal value
    continues; any other value is a loud code-write stop.
  - `$1EFE`, over `$1E31`, never runs, and it gets the same check.
  - SWOTL's cell walk would be the precedent for an opcode patch that changes the code. No
    run needs one.
- **Patched branch or call targets:** none runs. The boot loader's patched JSR INITAD at
  `$076F` never runs, and it is a stop (`annotations/stops.csv`).

### T13 Interrupts (decided)

**Sources, MEASURED** ([external surface](external-surface.md), [static map](static-map.md)):
- VBI and DLI are NMIs, so SEI does not mask them. The keyboard IRQ respects I.
- The handlers:
  - four deferred VBIs through SETVBV;
  - six DLI handlers through VDSLST, up to 25 DLIs a frame;
  - one more of each, installed in code no run reaches (`$2E4F`, `$2F1D`);
  - the OS keyboard IRQ handler, which is a runtime service.
- No POKEY timer IRQ, serial IRQ or BRK runs in play.

**The footprint, MEASURED by `make contracts`:**
- The 12 handlers reach 1,335 instructions, none of them also reachable from main code.
- They write 103 constant non-chip addresses. Main code touches those with 106 stores, 57 reads
  and 11 INC/DEC, and with no shift read-modify-write.
- Each of these lowers to a single memory-touching 68000 instruction (a store, a read, or
  `addq.b`/`subq.b` to memory), so each is atomic against an interrupt, as on the 6502.
- The handlers make 33 indexed stores. They include the chip sites of T8; the proof (`make gen`)
  classifies the rest.
- Every handler ends at depth 0, with an RTI or XITVBV (T10).

**Production delivery:**
- The translated handler runs from the Amiga interrupt: VERTB for the VBI, a copper interrupt
  for a DLI.
- The delivery saves the 68000 registers and the CCR, including X, so the interrupted carry and
  flags survive. It moves `a4` down 3 bytes for the frame, and runs the handler with the
  interrupted D state byte.
  - A DLI starts with I set, as the 6502's NMI leaves it.
  - The deferred VBI starts as the ROM leaves it at `JMP (VVBLKD)`. `a4` is 3 bytes lower
    again, for the dispatch's A, X and Y. I is clear, from stage 2's CLI. MEASURED against the
    ROM by `make test-os` ([runtime](runtime.md), "The VBI").
- RTI and XITVBV return to the delivery, which restores what it saved. A DLI's handler counts
  its cycles in `a5` from the interrupted value, for the presenter (T16 point 8).
- **Nesting, as the Atari's NMIs nest.** On the Atari a DLI's NMI preempts the deferred VBI,
  and the next VBI comes whatever the last one still does. On the Amiga, VERTB and the copper
  interrupt are both level 3, so the delivery lowers the mask:
  - the deferred VBI runs at IPL 2, VERTB masked: a DLI preempts it, with the deferred VBI's
    registers;
  - the presenter runs after it, also at IPL 2. A DLI preempts it with the registers the VBI
    saved, since the presenter holds no guest register. Its build runs with VERTB masked, its
    conversions with VERTB enabled. A VBI that preempts them runs the OS's VBI and the
    deferred VBI with the saved registers too, drops the frame being collected, and returns
    into the conversions; the presenter does not run again inside itself.
  - An interrupt that comes in one of exec's level-1 or level-2 handlers finds none of the
    guest's registers. The VBI or DLI stays requested with its enable off, owed. The level-1
    and level-2 autovectors are wrapped while the machine is taken: exec's handler runs, and on
    its return to guest code the owed enables come back, so the interrupt comes at the guest's
    next instruction. PORTS stays on exec's chain (FS-UAE's host filesystem needs it).
  - Runtime C code never runs with interrupts enabled, since an interrupt would take its
    registers for the guest's: the waits' spin enables them only between its calls
    ([runtime](runtime.md), "Pacing").
- **The frame bytes are not written exactly.** The delivery cannot know the guest PC at an
  arbitrary 68000 instruction, and it doesn't need to. DERIVED:
  - No handler reads its frame, since there is no TSX and every handler runs at depth ≥ 0.
  - No code reads page one below S other than by pulling what it pushed. MEASURED: the one
    page-one absolute access, `LDA $01D3,Y` at `$4536`, reads BOOTAD.
  - So page one below S is dead, and the comparisons mask it.
  - Pointer accesses that might reach page one are checked by the host monitor.
- **The generation-time proof** (`translator/irq.py`, run by `make gen`) re-derives this
  footprint and the handlers' D, and adds the OS RAM the runtime's own interrupt services write:
  the VBI's RTCLOK, attract state, timers and controller shadows, and the keyboard's CH, CH1,
  KEYDEL, SSFLAG and SRTIMR. It counts each main-code instruction's guest-memory lines against a model of its
  touches. A guest instruction that touches the footprint twice fails generation, with one
  exception below. The host monitor checks every access the run makes (below).
- **Masked shifts.** MEASURED by `make gen`: 770 main-code instructions touch the footprint
  once. Six touch it twice: `LSR $12`/`ROR $13`/`ROR $14`, twice, at `$376A–$3774`, shifting
  RTCLOK, which the runtime's VBI advances. A 68000 has no byte shift of memory, so the load,
  shift and store run with interrupts masked. `move.w #$4000` to INTENA (`rt_intena`, the
  Amiga's `$DFF09A`, writable in user mode) comes before the load, and `#$C000` after the store.
  This assumes main code runs with INTENA's master bit set. The proof checks the bracket in the
  lowering, and `make test-m68k` checks the masked form against the oracle and that INTENA ends
  at `$C000`. DERIVED cost: 40 cycles each, at six sites in one room's code.

**Sync points in the test harness:** host runs take the reference's NMIs and IRQs
at the reference's recorded points.
- **The recorded point** is the interrupted guest PC and the number of times execution reached
  that PC since the previous interrupt or named state. refrun's `host` trace writes both, with
  the registers and the RAM's block CRCs, to `host-sync.txt` ([reference
  loop](reference-loop.md)).
- **On the host** (`make test-host`, `tests/m68k_host.py`): the run hooks the 68000 label of
  that guest instruction and delivers on the given visit (lesson 56). Every guest instruction's
  lowering starts at its own label, except one that emits no code: it shares the next one's
  label (a CLC before an RTS, whose C comes home in the RTS), and an event at the later one is
  taken there.
  - The delivery runs inside the label's hook, as nested runs of the host 68000 core, with
    the CPU context saved and restored whole. Unicorn's lazy condition codes are not synced
    at a hook, so a run that stopped mid-block and restarted would resume with stale flags
    (MEASURED; [host 68000 core](m68k-core.md)).
  - The runtime stub is the OS ROM on the host 6502 core, on the same 64 KB: the OS entries,
    the interrupt entries and the ROM's VBI stages run there. A JMP (VVBLKD) or JMP (VDSLST)
    enters the translated handler, which returns natively to the delivery.
  - An OS entry gets only the flags live at its site (T6), so the stub carries the others as
    not passed until the ROM writes them. MEASURED on every tape: the ROM writes each before
    it reads it; SETVBV's PHP and PLP move them through the stack unread.

**The host monitor** (`tests/m68k_host.py`, every run of `make test-host` and of the stress run)
checks the proof and the frame rule on the accesses the program makes, as SWOTL's
`docs/irq-plan.md` I3 does. The footprint is the proof's (`translator/irq.py` `footprint`); a
memory hook sees each 68000 access to guest memory, and a code hook each 68000 instruction. The
boot image's code runs before the game's image is loaded, so no game handler can come in it, and
its touches are of the runtime's own interrupt writes alone (`RUNTIME_WRITES`). A loud stop
names the guest instruction when:
- **a touch is split:** in main code (no interrupt being delivered), a guest instruction's
  lowering, from its label to the next label and the support routines it calls, touches the
  footprint, and then again after a 68000 instruction boundary at which INTENA's master bit is
  set: an interrupt could come between them;
- **a handler stores outside the footprint:** a 68000 store inside a delivered handler reaches a
  guest RAM byte outside the footprint and page one;
- **dead stack is read:** when an interrupt returns, page one at and below the interrupted S
  (`$0100`–`$0100+S`) is dead, since the delivery does not write the frame exactly; a 68000
  store revives a byte, and a 68000 read of a dead byte stops. An RTS at depth 0 reads no guest
  memory (T10), but counts as reading S+1 and S+2 at its `lea`, after any interrupt delivered
  there: the native return is right only while they hold what the JSR pushed.

The run reports how many touches, handler stores and page-one reads it checked; zero of any
fails. Plants, each of which must stop: `monitor-split` (the footprint all of RAM, so an indirect
instruction's pointer read and its access are two touches), `monitor-store` (the DLI counter
`$02A8` out of the footprint) and `monitor-dead` (the dead range one byte higher, over the top of
the interrupted stack).

**The stress run** (`tests/m68k_host.py --stress SEED`, `make test-stress`) delivers each NMI the
reference takes in translated code at a 68000 instruction boundary drawn after its recorded
point, as production's VERTB and copper interrupts come between any two 68000 instructions:
- At the recorded visit's label it draws k from 0 to 63 and delivers after k more 68000
  instructions, or earlier, before the first instruction that is a cut: one with a memory
  operand other than through `a4` (the stack), `a7` (the native stack), the PC or an absolute
  address of the runtime's (G_V, G_D, G_I); a write of `rt_intena`; a runtime entry; or a label
  the next event's hook watches.
- Up to the cut the moved delivery is equivalent to the recorded one: the code between makes no
  access a handler can see or change, other than the registers, the CCR and the state bytes,
  which the delivery saves (above), and pushes and pulls through `a4`, whose page-one bytes the
  frame rule covers. So the run must match the reference as the sync run does, every event,
  chip access and state, under the monitor.
- The harness's delivery saves the whole CPU context and the state bytes, as the production
  delivery saves every register, the SR and G_V, G_D and G_I (`rt_level3`). It pushes the frame
  as the sync run does.
- IRQs and the NMIs the reference takes in the ROM stay at their recorded points.
- It reports how many NMIs moved, by how many instructions, and how many came inside a guest
  instruction's lowering (not at a label); zero moved or zero inside fails.
- Plant `stress-temps`: after each delivery the scratch registers (d6, d7, a0, a1, T4) are
  clobbered. At a label they are dead, so the sync run passes with it; the stress run must
  fail.

MEASURED (`make test-host`, `make test-stress`, every tape): the monitor checked 10,095,653
footprint touches, 605,074 handler stores and 12,572,146 page-one reads, with none stopping.
The stress run moved 317,194 NMIs with seed 1 and 317,220 with seed 2, by 1.8 68000
instructions on average (a cut comes soon: most guest instructions reach memory), 84,997 and
84,870 of them inside a guest instruction's lowering, and every tape matched the reference.
`stress-temps` failed the stress run (an unmapped write, a0 or a1 clobbered while live) and
passed the sync run. The four monitor
and stress plants are caught by `make test-host`'s plants.

### T14 Undocumented opcodes and BRK (decided)

The decoder covers the 151 documented opcodes, plus the two undocumented ones the survey
found in executed code: LAX abs (`$AF`, 26 sites) and LAX abs,Y (`$BF`, 7 sites). LAX loads
the operand into A and X and sets N and Z from it, like LDA and LDX at once; MEASURED equal to
the oracle over every case of `make test-6502` ([6502 oracle](cpu-oracle.md)). Any other
undocumented opcode in executed code fails generation. BRK pushes the address + 2 and P with B
set, sets I and goes through the IRQ vector; the IR and the interpreter model it, and the
differential checks it. No BRK runs, so the lowering makes BRK a loud stop.

### T15 HLE (decided)

`annotations/hle.csv` (G3): `image,first,last,service,reason,oracle`. Empty by default; each
row authorized by the owner. `translator/hle.py` names each service: the guest instructions it
models, which the row's range must hold, and its entries. At the range's first instruction
`jsr rt_hle_<service>`; callers stay generated. A service may instead replace one access in the
range by its own entry (`pace_alley`). A row may also be a **hook**: a call before the first instruction's own
lowering, which replaces no code (`last` empty). The owner authorized the pacing rows of T16
(O10): `pace_alley`, `pace_room`, the hook `pace_title` (with its skip of idle passes, T16) and
`pace_fishbowl`.

### T16 Pacing and the timing surfaces (decided)

O6 (decided) runs the passes by the original's cycle time, an NTSC frame's passes (29,868
machine cycles) each 50 Hz frame, with the runtime waiting at the delay loops. The VBI runs at
50 Hz. This contract says how. It also covers
the three chip reads that depend on time: VCOUNT, WSYNC and RANDOM. The owner chose option A, authorized its
three HLE rows and the dropped lag (O10, [design](design.md)). Built: the guest clock
(`translator/clock.py`), the rows (`translator/hle.py`) and the runtime's timing
(`src/runtime/clock.cpp`, [runtime](runtime.md), "Pacing"), held by `make test-blocks` and
`make test-pace`, and on the `a1200-030` setup the alley's rate by `make test-input` and the rooms'
by `make test-route`.

**What it rests on.** MEASURED by `make budget` and DERIVED from the code ([source
inventory](source-inventory.md), "CPU budget"; [external surface](external-surface.md),
"Timing"):

- **The alley's pass** (`$55E3`) ends in its delay loop (`$55FB–$560E`): X = `$9800` turns (20
  in play). Each turn reads VCOUNT, and where it reads `$41` it calls `$66BA`. That routine is
  game logic: it reads RANDOM and moves state. It ran 8,904 times in 10,718 alley frames (0.83
  a frame). So the delay loop's game effect depends on where in the frame its turns fall.
- **The rooms' pass** (`$1E31`) ends in `DEX`/`BPL` at `$1E41`: X = 4 × `$9800` less a
  per-room bias, with no other effect.
- **The title's pass** (`$5726`) has no delay: it polls, and every 81 passes it takes an
  attract step.
- **Passes a second** on NTSC: alley 1,121, rooms 1,091, title 13,892. An alley frame holds 1
  to 35 passes: their length follows their work.
- **VCOUNT** is read by main code only: the delay loop, and the Oops! colours at `$38CB`.
- **WSYNC** is written by main code on a few lines (45 writes on the tapes), and by the DLIs
  before their register writes.
- **RANDOM** is read in main code (114,902 reads) and in the game's VBI (19,803).

**The contract (option A).**

1. **A guest clock** (built, `translator/clock.py`). `a5` holds a 32-bit count of the 6502 cycles
   of translated main code.
   - `a5` left T4's carriers. MEASURED: the generated program used none of `a2`, `a3` and `a5`.
   - At every leader of main code, `lea n(a5),a5` adds the block's cycles: the NMOS base timing
     of its instructions (no page crossing, no taken branch). Every branch ends a block (its
     fall-through is a leader), so a block runs whole once entered, or leaves by a stop. `lea`
     leaves the CCR alone, so the flags in flight are safe. It takes 8 cycles.
   - A JSR's return point, when the JSR is its only predecessor, has no lea: the JSR's block
     counts it, since the callee returns there or stops (T10). Such points chain.
   - The VBI's handler code (T13) does not count: it runs per Amiga frame, and K below already
     accounts for the NTSC interrupts' share. A DLI's handler code counts, for its own writes
     only (point 8): the delivery restores the interrupted `a5`.
   - **A read's offset.** A runtime entry that reads the clock (VCOUNT, WSYNC, RANDOM, and the
     collision reads and HITCLR, which the collision model places among the scanlines) takes in
     `d6.w` the cycles its block (with the folded points after it) counts after the access's
     instruction: the access's guest time is `a5 − d6`. The VBI's handler code passes 0. The
     indexed and pointer paths pass 0 too (the end of the block).
   - When the counted offset fits an unsigned word, the fractional product and the
     origin's fraction fit in one unsigned long. Its upper word carries into the sum
     of the origin's whole cycles and the integer product. Both this calculation and
     the signed wide calculation round the same way and wrap at 32 whole-cycle bits.
     The cached NTSC frame origin can also advance by one frame after a sample crosses
     its end. A sample across the whole-cycle wrap uses the full phase calculation.
   - **The oracle:** `make test-blocks` holds every block's change of `a5`, and `a5 − d6` at
     every clock read and every DLI's timed write, against the base cycles of what the host 6502
     core ran, the folds the test finds by its own rule, with the plants `clock-fold` and
     `clock-read`.
2. **Guest time.** NTSC machine cycles = the clock × K. K is a per-screen constant: the
   screen's machine cycles over its main code's charged cycles (`make budget`). K includes DMA
   and the NTSC interrupts' share. It also corrects the static count's bias: base timing
   under-counts by 2.4–3.3%, the taken branches and page crossings (MEASURED, below).
3. **The waits, four HLE rows (T15), each needing your authorization:**
   - `pace_alley`, `$55FB–$560E`, the alley's delay loop:
     - computes the X turns natively on guest time: the VCOUNT each turn would read, and for
       each turn at `$41` the translated `$66BA`, called as the loop calls it (TXA, PHA, JSR,
       PLA, TAX);
     - leaves A, X and the flags as the loop leaves them;
     - adds the loop's cycles to the clock;
     - then waits. The `JMP $55E3` stays translated.
   - `pace_room`, `$1E40–$1E43`: the X + 1 turns' cycles, X and the flags as the loop leaves
     them, then the wait.
   - `pace_fishbowl`, `$868D–$868F`: the fishbowl's (room 5's) own main loop at `$8687` starts
     with `LDX $8674,Y` from the game speed and a DEX/BNE delay, its only timing (MEASURED by
     `make budget`: 6,287 of an NTSC frame's 17,830 CPU cycles, 19.7 passes a frame on
     random-347's fishbowl). The X turns' cycles, X and the flags as the loop leaves them, then
     the wait. Without it the fishbowl was an unpaced screen and ran at the 68000's own speed.
   - `pace_title`, at `$5726`: a wait at the pass head that replaces no code. This needs a new
     T15 form, a hook that runs before an instruction's own lowering. Before the wait check the
     hook skips the title's idle passes (O10, owner 2026-12-13): the loop polls STRIG0, STICK0
     and the console keys and takes an attract step every 81 passes, and idle passes are 93% of
     its main code at the original's 13,892 a second. When the coming pass is idle (the attract
     counter `$9913` 1–`$7F`, no trigger edge, the stick centred, no console key),
     `rt_hle_skip_title` runs k passes at once: the counter less k, a pass's stores (`$9917`,
     `$4D`, CONSOL's latch, the return address on the stack), A and X as the last pass leaves
     them, and a5 k passes' counted cycles (73, or 77 with the trigger held; the translator
     verifies both paths instruction by instruction and gives their sums, `hle.TITLE_IDLE`). k is
     at most the counter and at most a3 − a5 over a pass's cycles: the passes whose guest time
     real time had already reached at the last wait, so the skip never runs ahead of real time
     and the next pass reads the inputs as they are. No 6502 flag is live at the hook.
   - **The wait** spins until real time reaches guest time. Real time is the VBI count plus
     VPOSR and VHPOSR's beam position. When guest time falls behind by more than one NTSC frame
     (the 68000 cannot keep up), the origin moves up, so the lag does not pile up into a later
     burst (O10).
   - **As built** (`translator/hle.py`, `entries.s`, `clock.cpp`). A row's guest code must be
     the instructions the service models, entered only at its first, and its exit a leader that
     only the range reaches. A replaced range needs no 6502 flag live at its exit
     (MEASURED: none of N, Z, C at `$560F`, `$1E44`, `$5726`, `$8690`).
     - `pace_alley` replaces only the VCOUNT read at `$55FE`: `moveq #turn,d7`,
       `move.w #d6,d6`, `jsr rt_hle_pace_alley`, with `turn` the base cycles of one turn
       that does not call `$66BA` (12). The rest of the loop stays translated. The entry runs
       natively the turns that would not read `$41`, up to the last, adds their cycles to `a5`
       and counts X down by them, and returns in `d7` the VCOUNT of the turn it stops at. The
       translated CMP, BNE, `$66BA` call and DEX/BNE then run that turn, so `$66BA` is called
       as the loop calls it, at the guest time of its turn.
       The native search tests the first turn's scanline pair and finds the next half-open
       interval for VCOUNT `$41`, guest cycles 14,820 through 15,047 of an NTSC frame.
       A run of at most 256 samples with stride at least 1 and below 117 guest cycles spans
       less than one NTSC frame, and a stride in that range cannot jump over the interval.
       If the run reaches the start of the interval, the first turn in it is the ceiling of the
       distance in 16.16 units divided by the stride. The upper eight fractional bits give a
       word divisor. The divisor is at least 256 and the exact quotient is at most 255.
       Truncating the divisor can therefore raise the ratio by less than one. Truncating
       the numerator cannot take the quotient below the exact floor. Testing the estimated
       turn at full precision resolves the rounding. Otherwise the last turn supplies
       VCOUNT. The 32-bit whole-cycle wrap is
       at frame phase 8,632, outside the interval. If it comes before the next interval, the
       search measures to the interval after cycle zero. Other strides keep the turn-by-turn
       search. Both paths count the last turn and a `$41` hit independently.
       The built-in alley timing uses a table of the exact 16.16 advances for up to 255 turns
       at the row's 12 counted cycles and its normal K. The exact search also accepts other
       strides and origins, including the whole-cycle wrap.
       - **Without C.** At the row's turn and the alley's K, a call leaves the frame of its read
         in counts of `a5` (`rt_alley_frame`): the next window, the first count `c0` of its
         NTSC frame and the time at `c0` past the frame's start, `r0` (16.16, under K), and the
         first count for which that window is the next. Guest time at a count c is then
         `r0 + (c − c0) × K` past the frame's start, while guest time is not set anew. The
         entry takes a read with a frame and the window next without C: in the window, the
         turn at `$41`; else if the last turn's count reaches the window, the first turn in
         it, ceil(distance / 12) by one MULU; else the last turn's VCOUNT from its phase, `2x +
         (r0 + x × 27,124) >> 16` (K = 2 + 27,124 / 65,536), less a frame past one, then a MULU
         by 36,793 and a shift by 23. Both are proved over their whole ranges at compile time.
         A wait's or VBI's fold moves the frame's counts by the count folded. One that sets
         guest time anew (the wait's drop or entry, an unpaced VBI) or finds the window passed
         makes the frame again from guest time at `a5` = 0 at the alley's K (none at another);
         WSYNC drops it. It is not
         filled within four frames of the 32-bit whole-cycle wrap, where frames do
         not follow one another by 29,868 cycles. The other reads call `rt_clock_alley`, which
         fills the frame.
     - `pace_room` replaces `$1E40–$1E43` with `moveq #2,d6`, `moveq #4,d7`,
       `jsr rt_hle_pace_room`: TAX's and a turn's cycles. X ≤ `$80` runs X + 1 turns and
       leaves `$FF`, above it one turn; N and Z as the last DEX leaves them, the X bit kept.
     - `pace_fishbowl` replaces `$868D–$868F` with `moveq #2,d6`, `moveq #4,d7`,
       `jsr rt_hle_pace_fishbowl`: X turns (256 for 0) of 4 cycles; X 0, Z set, N clear, the X
       bit kept.
     - **The wait** is a hook at the exit (`$560F`, `$1E44`, `$8690`) or at `$5726`, before the
       block's lea: `cmpa.l a3,a5` / `bcc.w` to a cold `jsr rt_hle_wait_<row>`. `a3` holds
       the count at which guest time can next be ahead of real time, so a pass that cannot be
       ahead costs 18 cycles and no call. The wait folds `a5` into guest time with the row's
       K, which becomes the current K, spins while guest time is ahead, drops the lag past one
       frame, zeroes `a5` and sets `a3` to the lag / K. The wait uses one real-time sample
       to enter a paced screen or rebase a late wait. The VBI's fold lowers `a3` by what it
       folds.
     - **Unpaced screens.** Screens without a row (screen changes, the bonus, the love
       screen, Oops!) wait on RTCLOK at the 68000's own speed, so their guest time would run
       ahead of real time (MEASURED: 3.5 times, on the boot). Where no wait has run for 4
       VBIs, the VBI sets guest time to real time; entering a paced screen, the first wait
       does. This is what an Atari's guest time is between VBIs.
4. **VCOUNT** in main code: the guest time's line. The timing surfaces keep the most recently
   found 29,868-cycle frame boundary. Subtraction gives the phase for a whole-cycle timestamp
   in that frame. Any other timestamp, including a 32-bit wrap, updates the boundary with the
   exact remainder. A word product by 36,793 and a shift by 22 gives the exact line for every
   phase in the frame, proved over all 29,868 values at compile time. VCOUNT
   is the line / 2. A guest NTSC frame lasts one Amiga frame of real time, but guest time is
   paced only at the waits, so VCOUNT's phase against RTCLOK is not the Atari's. The delay
   loop's `$66BA` calls keep their rate a guest frame.
5. **WSYNC** in main code moves guest time to the next line's start. In a DLI it is a step of
   the handler that the presenter's timing model halts to cycle 106 (point 8).
6. **RANDOM**: POKEY's 17-bit polynomial at the guest machine time, as atari800 reads it: its
   16,385-byte table of the sequence, 8 steps per byte, indexed by the time modulo 131,071.
   SKCTL's low bits clear (POKEY in reset) read `$FF`; AUDCTL's poly9, which the game never
   selects, is a loud stop.
   - In main code, with POKEY running, poly9 clear and the read's count in a word, the entry
     reads without C: the whole cycle `g_guest + count × K` by K's two words, then modulo
     131,071 by one fold (2^17 is 1 modulo it), and two adjacent table bytes for the eight
     bits at any bit offset. The other reads call `rt_clock_random`, which caches the last
     sample's whole-cycle time minus its polynomial index. Subtracting that origin from the
     next sample advances the previous index by elapsed cycles. A sample outside the cached
     period recalculates the exact residue, including when the guest clock is rebased or
     wraps.
   - In the deferred VBI and in a DLI (where it only feeds AUDF2's sound), the time is the
     interrupted guest time plus the Amiga time since the delivery. VCOUNT there is a loud stop:
     the game's handlers make none. WSYNC in the deferred VBI moves nothing: the love screen's
     handler (`$407B`) writes it at `$4143`, before its HSCROL write, in the vertical blank,
     where holding the CPU to a line's end draws nothing.
   - Rescue on Fractalus's `rof_pokey_random` steps one place per read instead. That is
     cheaper, but blind to time.
7. **The oracles:**
   - `make test-pace` (built): each row on the host 68000 core against the translated loop it
     replaces, with the same guest clock and VCOUNT: the same `$66BA` calls, exit state and
     clock; the hooks and the wait entries; the clock's functions against their definitions;
     with plants;
   - on the `a1200-030` setup (`make test-input`, [runtime](runtime.md), "Input"): the alley's
     passes and `$66BA` calls an NTSC frame on the keys tape, play to pause, against the
     reference's on the same frames (its budget run), where the load is under 100%, from the
     report's `rate` line: the passes within 5%, the calls within 15%. The rooms' on the route's
     steered run (`make test-route`, [runtime](runtime.md), "Route"), beside the reference's
     rooms with no tolerance, as their work differs by room; no cycle dropped on any screen. The
     A500's is item 25's.

8. **A DLI's writes** (built; the owner's timing model, O11 in [design](design.md)). The
   presenter places a DLI's writes by atari800's line timing ([runtime](runtime.md), "The
   DLIs"), from the cycles the handler has run at each write:
   - The delivery keeps `a5` as interrupted and saves it (`rt_dli_a5`); the handler's leas count
     on it. The handler's code is the closure of the DLI handlers (`emit.Program.dli_code`),
     disjoint from the VBI's (else generation fails).
   - A store the presenter reads (`translator/chips.py` DLI_TIMED: HPOS, SIZE, the colours,
     PRIOR, GRACTL, ANTIC's DMACTL, CHACTL, HSCROL, VSCROL, PMBASE, CHBASE and WSYNC) calls its
     timed entry `<entry>_t` with `d6.w` the cycles after it, as a clock read; it must be a
     4-cycle absolute store. An indexed chip store (5 cycles, STA abs,X or abs,Y) calls
     `rt_chip_wx_t` with the count in `d6`'s upper word, the address in its lower. The entry
     latches and records the write, its end at `a5 − d6 − rt_dli_a5`.
   - POKEY's sound registers stay untimed. A store to any other chip register, or one through
     a pointer that may reach the chips, fails generation; an indexed store the presenter does
     not read, and a pointer store that reaches the chips, stop at run time.
   - The A500's handler starts at a nominal cycle of its line (`kPresentDliX0`, 32: the NMI's 7
     cycles and the OS dispatch's 11 after cycle 14), with base cycles: a write's line can
     differ from atari800's where page crossings, taken branches or the NMI's own cycle move
     it across cycle 28. `make test-present` reports that share per handler (96.4–99.9% of the
     writes on the tapes) and holds the exact model, fed atari800's cycles, to every traced
     instruction.

**Its cost, MEASURED by `make feasibility --clock`** from the emitted leas (`cycles.csv`'s
`clock` column, in the load). K is the screen's NTSC machine cycles per counted cycle, main
code of every class; the static count is against the busy cycles atari800 charged. The load
includes the rows: the hooks' compare and branch at every pass head, and a runtime call for
`pace_room`:

| Screen | Clock | Load with it | K | K × 65536 | Base timing | With the taken branches |
|---|---|---|---|---|---|---|
| alley | 5.1% | 96.3% | 2.4139 | 158,196 | −2.37% | −0.17% |
| rooms | 6.5% | 100.1% | 2.1746 | 142,513 | −3.34% | −0.28% |
| title, attract | 9.9% | 96.8% | 1.6666 | 109,220 | −2.72% | −0.01% |
| fishbowl | 3.4% | 103.0% | 2.5627 | 167,947 | −3.18% | −0.88% |
| other | 6.7% | 210.9% | 1.8379 | 120,448 | −3.24% | −0.03% |

The fishbowl's and other's rows are from the run that gave the fishbowl its own screen
(2026-12-08: random-347's NTSC run continued into the fishbowl's loop, `fishbowl-idle`); the
alley's, rooms' and title's K are the same in it.

The load is with the runtime estimate ([design](design.md), "Feasibility", which also gives it
with the measured runtime). The clock takes 9.9% of the A500 on the title, and the hook's 18
cycles at each of 13,892 passes a second 3.5%.

**Other options:**

- **B: pace by each screen's mean NTSC pass time, with no clock.**
  - Every pass waits until a CIA timer reaches the screen's mean pass time.
  - VCOUNT comes from the Amiga's beam through a line mapping, and RANDOM from the Amiga's time.
  - It costs no translated cycles. But every pass gets the same time, where the Atari's follow
    their work (1 to 35 an alley frame). That departs from O6's "the original's cycle time".
- **C: option A with the adds placed only on the edges outside a spanning tree** of each
  routine's CFG. A read of the clock (VCOUNT, WSYNC, RANDOM, the waits) adds the static
  offset of its own block. The total is the same with fewer adds. Its saving is not measured.

**Decided (O10):** option A; the alley's, rooms' and title's rows and T15's hook form for the
title, and the fishbowl's row (2026-12-08); the lag dropped
past one NTSC frame. B and C are not built; C's saving can be measured later as an optimisation
(item 25).

### T17 DLIs on the copper (decided)

The evaluator leaves memory untouched when the next DLI's start is after the
requested line and cycle. It starts with live memory, and only swaps in kept
bytes when there is a due DLI to replay or run. It restores the live bytes
before returning to the caller.

The owner's decision O14 ([design](design.md)), settled by the read-time measurement below.

1. **The generator.** The translator compiles each DLI handler (the closure of
   `emit.Program.dli_code`) into a band generator, emitted 68000 code that never runs as an
   interrupt. Given the DLI counter's value, it walks the handler's path and gives each chip write
   the presenter reads (`translator/chips.py` DLI_TIMED) as a step: the register, the value and its
   cycle from the handler's start, by the base cycles, WSYNC a halt (T16 point 8's model). Values
   come from constants, registers and guest memory, read by the rule of point 4. POKEY's sound
   writes go to the latch, and RANDOM is read from the guest clock, as in the handler.
   - **Table handlers (O14).** A handler is a table when, for each value c of its counter (0–31,
     the read set's bound), its code has one path, and every chip write on it is a constant or
     the byte at an address fixed by c (`translator/dlitable.py`). The counter is the address of
     the handler's first memory read, an absolute LDA, LDX or LDY before any branch. Its path is
     run from the handler's entry on the instructions' IR (`translator/dlipath.py`), with
     registers and flags unknown, every memory read unknown, and that read known as c. Each of
     the following refuses the handler: a branch on a flag c does not decide, a transfer other
     than a fall-through, a constant jump or the RTI, a chip read, or a chip store other than to
     a DLI_TIMED register by constant address. So do a store into memory other than a push and
     one INC of the counter, a timed write whose value is unknown and not a byte at a known
     address, a source in the OS's RAM (`$0000–$047F`, which the runtime's OS services write
     outside main code's stores), and a path past `dlipath.MAX_STEPS` instructions. `make gen`
     emits `dli_table_index`, parallel to `dli_eval_table` (0 for a handler that is not a
     table). Each table holds the counter's address and, for each c, its writes in path order:
     the register's latch index, the source (a constant, or a byte's address), and the
     write's end in the handler's counted cycles, as the generated handler's timed entry gives
     it to `rt_present_dli_w`. It also holds its reader map: each source address with the
     counter values that read it.
     The runtime evaluates a table handler's DLI without running its code. Each counter value
     has a record: its writes as compact steps (point 6), values from guest memory as of the
     DLI's start (point 4's kept bytes), its collision indexes, and record and timing
     identities (point 5, the timing one changing only with an HSCROL or DMACTL value). A
     main-code store into the read set marks the counter values whose writes read the byte.
     The marks apply to this frame's evaluation and to the next frame's: a DLI that starts
     before the store reads the byte the store replaces. A DLI whose counter value carries no
     mark keeps its record and reads no memory. A marked one fills its record again, and gets
     new identities only for a changed value. SIOV, a handler other than the last one
     evaluated, and the start mark them all. This is exact because every write into the read
     set goes through `rt_keep` and the access log (point 4). Interrupt handlers never store
     into it (a loud stop). The handler's only store is its counter, and its sources lie
     outside the OS's RAM.
     The DLI appends its record's steps and collision indexes, and stores c + 1 into the
     counter. Each frame-input buffer keeps the range of DLIs its table batches appended last,
     with the counter value's offset from the DLI's index and a stale mask of the counter
     values whose records changed since. A batch whose first DLI lies in the range, at the same
     offset and with its descriptor at the buffer's current step and index ends, keeps the
     range's due DLIs in place and copies only the stale values' identities and steps; within
     the range the DLIs fit by construction. Other DLIs append; they extend the range when they
     follow it at the same offset, and start a new one otherwise. A changed record marks its
     value stale in both buffers, a new table empties both ranges, and presentDliBegin and an
     evaluation before a handler's run cut the range at the input's DLIs. No table DLI changes NMIEN, VDSLST or the
     registers presentDliBegin compares (a table that writes NMIEN, or whose counter is
     VDSLST, is a loud stop; its writes go to the latch and the input's registers alike), so a
     batch of due DLIs checks them once and takes consecutive counter values. The latch and the
     input's registers get each register's last write in the batch but WSYNC's, whose timed
     entry latches nothing, and PresentInput.at the last write's end. A counter at 32 or more
     is a loud stop. `tests/dli_table_diff.py` checks each table against the generated handler
     run on the host 68000 core, for every c and from random memory, and
     `tests/dli_table_run_diff.py` the runtime's batch (entries.s's `rt_dli_table`) against
     this contract, each with plants. A `DLI_TABLE_CHECK` build compares each batch with the
     handler's runs, one a DLI, from the same state.
2. **The evaluation.** The runtime runs the generator of VDSLST's handler for each DLI line of
   the walked display list, in order. The handlers' own state (the DLI counter `$02A8`, `$9A78`
   on the love screen) is taken at the frame's start, after the VBI and its deferred VBI (where
   `rt_present_top` takes the frame's top registers), and the handlers' stores to it are applied
   as they make them. It evaluates lazily: up to a collision read's line at that read, and the
   rest at the frame's end, before the presenter places the steps (O11). The steps go to the
   collecting frame's input, as the counted handler's do now, and the collision model reads them.
3. **What it cannot express** fails generation for that handler, which keeps the copper
   interrupt's delivery. That covers a chip read other than RANDOM and the DLI_TIMED stores, a
   loop not bounded by constants, a code write, an indirect transfer, a call outside the
   handler's closure, and a read of the handlers' own state by code other than the handlers and
   the VBIs. At run time it is a loud stop if main code writes VDSLST or NMIEN between a frame's
   DLIs, if a DLI's handler is not the one the frame started with, or if the counter passes the
   read set's bound.
4. **The read instant: as of the DLI's line, by kept bytes.** A DLI on the Atari reads memory at
   its own scanline, after main code has run part of the frame. MEASURED
   (`tools/dli_readtime.sh`, refrun's `--trace readtime`, every tape): of 1,789,229 memory reads
   in 339,717 DLIs, 40,158 differ from the memory at the VBI's RTI before them (with the DLIs' own
   stores applied). The title's DLIs never differ. The alley's `LDA $98DC,X` (`$773A`, HPOSP2)
   differs in 22,029 of 140,478 reads, `LDA $9A65` (`$7710`) in 1,014 of 10,806, the love
   screen's `$49D4` and `$49DD` in 7,504 and 7,508 of 32,560. Every differing read follows a
   store by main code into a few small tables (`STA $98DC,Y` and `STA $98DD,Y` at `$7A5C` and
   `$7A5F`, the `$989C,Y` stores at `$339F–$33B1`, `STA $9A65`), none by an interrupt. So reading
   at one instant would move those bands by a frame's motion. Instead:
   - The translator derives the handlers' read set (`emit.read_set`): each read operand's
     address, and for an indexed one its base and the next 31 bytes in a cacheable handler (the
     counter's bound, at most 25 DLIs a frame on the tapes) or 256 bytes in another; not the
     chip registers. A pointer read in a handler fails generation. The runtime checks each
     logged read of every run against the set, and a read outside it is a loud stop.
   - A main-code store in the game image that may reach the read set or a screen range
     (`display.csv`'s `screen`) calls `rt_keep` before it lands, its host address in `a1` (a LEA,
     which leaves the CCR alone), as `rt_pm_store` does for PM memory; a pointer store calls it
     at run time with the address it computed. Both entries log the store (the access log): its
     `a5`, address, the byte it replaces and its kind, with the VBI masked and no C call. The
     log is resolved, in order and with memory as of each store, before anything that reads
     what the stores' calls leave or that moves `a5`'s counts: the guest clock's folds (the VBI,
     a pacing wait, WSYNC), the collision reads and HITCLR, main code's HPOS, SIZE and colour
     writes, NMIEN and SIOV, and a full log of 256. An interrupt's resolution holds back the
     last entry while memory still holds its byte before, as its store, after the entry's
     return, has not landed; main code's next resolution makes its call. So a store's keep and its PM keep are made
     at the store's position, as if the store had called C, and the DLIs evaluate at the same
     accesses as before. A PM store evaluates no DLI: no handler stores into PM memory. A store
     into the read set keeps the byte it
     replaces and its frame position by the guest clock (T16) where a DLI of the frame may read
     the byte before it: after the frame's first DLI start, and the byte's first store since the
     latest DLI start. Not only the frame's first store: MEASURED (`tests/keep_diff.py`),
     random-121 stores `$98E4` at lines 43 and 245 of one frame with its DLI at line 95 between.
     Not every store: main code's loops store more than 256 read-set bytes in a frame on the
     loading screen, which has no DLI, on the 68060 (MEASURED, `make test-amiga`). Nor a store
     after only DLIs already evaluated (an access's), and an evaluation drops the kept bytes no
     later DLI needs: a full list evaluates the DLIs before the store's position, never earlier
     than the frame's last keep's (MEASURED, the `a1200-030` setup: more than 256 after the
     title's first DLI start at the fire button; a store at line 61 after keeps up to line 247,
     the guest clock in the next frame before the VBI, on the title after game over). A store into a screen range keeps, for
     each mode line that shows the byte and that ANTIC has fetched, that line's bytes before the
     store (point 2's lines convert from them).
   - A generator's read for the DLI of line L gets memory with each byte stored after L's start
     back to the byte before its first such store, and the handlers' own stores to such a byte
     become the byte that store replaced. `tests/keep_diff.py` holds every DLI read of every
     `make test-present` run to atari800's, and `make test-present` the frames.
5. **The cache: a DLI whose reads are unchanged replays its steps.** Running and recording a
   DLI's handler costs about 10,900 A500 cycles, and the alley runs 25 a frame (MEASURED: an
   FS-UAE profile of 20 alley fields at play+60, built with `DLI_CACHE_OFF`); replayed, about
   3,200 (the same run with the cache). Most DLIs repeat: of the A500 steps atari800's traces give,
   68.6% of random-121's 63,195 DLIs and 77.7% of keys' 3,030 equal the steps of the previous
   frame's DLI at the same index (MEASURED, `tools/dli_repeat.py`).
   - **The log.** In a cacheable handler's code each memory access of an operand is logged
     through `a2` (T4: a carrier no other code uses), 6 bytes an entry: the host address, the
     byte, and 0 for a read or `$FF` for a store. A read is logged before its instruction with
     the byte it reads, a store after it with the byte stored; a read-modify-write logs both.
     The stack's pushes and pulls are not logged. A store to a POKEY sound register logs a store
     to its latch byte (`rt_chip_latch`). One that stores RANDOM's value logs instead its form:
     the kind 1–4 (alone, AND, ORA, EOR: `emit.RANDOM_KIND`) and the operand's byte (0 alone).
     That byte is the immediate, or the byte at the operand's address as the store finds it.
   - **Cacheable.** An evaluable handler whose code is no other handler's and no other code
     transfers into, with no JSR, that reaches memory by constant and indexed operands only (no
     pointer, no T12 form), touches the chips only by stores to the DLI_TIMED registers and, by
     constant address, to POKEY's sound registers (`chips.DLI_SOUND`) and reads of RANDOM, stores
     into no display or PM memory (T9), and whose every path reaches its RTI within 256
     instructions (`translator/dlipath.py`). RANDOM's value (`dlipath.Rnd`) may sit in a
     register and set N and Z until an instruction sets them again. It may be combined once by
     AND, ORA or EOR with an immediate or with a byte at a constant address that the handler
     never stores. It may be stored only to a sound register, and only in one form on every path
     that reaches that store. Anything else refuses the handler: a branch on its flags, a push,
     an index, another op, a second combination, an operand of unknown address, and a sound store
     that gets it on some paths only. A path runs the instructions' IR from the
     handler's entry with a register or flag known only where the handler set it from
     constants: its entry and every read leave it unknown. A branch on a known flag goes its one
     way, one on an unknown flag both ways, so a loop counts by constants or the handler is not
     cacheable. An indexed chip store's index must be known on every path, and its register
     DLI_TIMED but WSYNC (those `rt_present_dli_wx` places). The log's bound is the most logged
     accesses on any path, each instruction's as its code logs them (a read or a store 1, a
     read-modify-write 2). The translator emits it with each evaluable handler, 0 for a handler
     not cacheable; a bound above the runtime's log (`DLI_LOG_MAX`, 32) makes the handler not
     cacheable.
   - **The entry.** The runtime keeps, for each DLI of the frame by its index in the display
     list, the handler, its log, the steps it appended after `presentDliBegin`, and
     PresentInput.at after them. A DLI whose handler is the entry's and whose entry's logged
     reads all find their byte in guest memory replays it: the steps appended (their writes'
     registers into the latch and the input's registers, the noted ones into the noted list),
     PresentInput.at set, the logged stores made. A RANDOM store is made by reading RANDOM again
     (`rt_dli_random`) and combining it with the logged byte by its kind. Otherwise the handler runs and logs into the
     entry. A DLI past `kPresentMaxDli`, or one whose steps meet the input's end, runs and leaves
     no entry.
     Replay code appends the collision indexes along with the timed steps after the read and
     step-capacity checks. The indexes are relative to the input's first appended step and follow
     the original write order. If all indexes fit, the generated code writes them directly. If
     the list would overflow, the shared append loop writes the prefix that fits and marks the
     overflow. The timed steps are still all appended for the collision walk's overflow path.
     Each final register byte is loaded once and stored into both the latch and the input's
     registers. The ordered timed writes remain in the steps.
     The batched path can retain a DLI's bytes in a reused input buffer. At restart the
     buffer remembers how many complete descriptors it held. At replay the same descriptor
     slot must have the current record identity and the same starting step and collision
     index offsets. Appends before those offsets cannot have overwritten the retained bytes.
     The replay still checks the kept reads and capacity, advances both counts and applies
     all latch and guest stores. Collision index overflow keeps the ordinary append path.
   - **Why it is exact.** At `rt_dli_eval_call` the handler's registers, flags, D, I and `a5`
     are constants, so its path, its stores, its timed writes and their counts are a function of
     the bytes it reads. A read of a byte the handler stored earlier reads that store, itself
     fixed by the reads before it. The bytes the handler pushes are below main code's S; a
     replay does not write them, as the evaluation already writes them at no DLI's time.
     RANDOM's value takes no part in the path, the steps or another store, so it only reaches
     its store's byte. The replay recomputes that byte from RANDOM as a DLI reads it at the
     replay: the delivery's guest time plus the real time since, as in the handler
     (`clock.cpp`). The operand byte is one the handler does not store, so the replay reads the
     byte the run read.
   - **Tested.** `make test-blocks` checks each cacheable handler block's log against the
     accesses of the 6502 it runs, entry by entry, with a plant (a read not logged), and runs
     each cacheable handler whole on the host 6502 core from random memory and registers: the
     accesses its code logs never pass its bound, the most of them reach it, and its chip
     accesses are stores to the registers above and reads of RANDOM, with a plant (each bound
     one less). Sound stores and RANDOM forms are checked as log entries too, with plants (a
     sound store not logged, a form's kind rotated). `tests/dli_bound_check.py` holds the
     RANDOM rule on small handlers written for it (10 accepted, 13 refused), with six plants.
     `make test-present` checks the replay (`rt_dli_replay`, with the entry's code that
     `dlicode.cpp` writes) on the host 68000 core against
     this contract, RANDOM stores included, with plants (`tests/dli_replay_diff.py`), and the loop that replays the
     DLIs due (`rt_dli_run`) against `dliEvalTo`'s path (`tests/dli_run_diff.py`). On the A500, a build with
     `DLI_CACHE_CHECK` runs the handler after each replay from the same state and compares the
     steps, the noted steps, PresentInput.at, the latch, the input's registers and the stores,
     with a plant.

6. **The Copper template (O14).** DLIST and its fetched bytes, the walk's DMA and scrolling,
   DLI lines and paths, and sprite MOVE destinations define the structure. A DLI placement
   distinguishes kinds, registers and cycle counts from values. DMACTL and HSCROL values also
   key the timing as the DMA model reads them. A replay entry keeps a timing identity on a
   value-only refill, and a record identity when every step byte is unchanged. A frame carries
   them only for an entire DLI without a jump prefix. With the same walk, step slots, first
   cycle and entry DMACTL and HSCROL, a timing match reuses the source slots. A frame whose
   records all match also keeps the placed values. A table record's change and a table change
   advance one sequence; a buffer whose DLIs are all its table range's, from step 0 and none
   stale, carries the sequence from its swap (point 1), and a frame with the last placement's
   nonzero sequence and range base, over the same walk and top, keeps the placement without
   looking at its DLIs. Untagged records use the step comparisons.
   When the placed bands are grouped by DLI, a value refresh visits the source slots from the
   first changed record's bands to the last's. Interleaved bands retain the full merge.
   A placed write retains its source even if another write uses the same line and register.
   The Copper program keeps the merge of DLI bands and main-code writes while their source
   slots, lines and registers match. Sprite values can update without changing that merge.
   A change to PRIOR's fifth-player bit changes the palette binding. Each dynamic MOVE has a
   slot independent of whether its current value equals the one above it. It names its source,
   including both source bytes for mode 2's mixed colour, and its word in the list.
   The emitter derives the normal and fifth-player source selectors from the same palette
   mapping used by full emission. Mode 2's hue remains a second source.
   The runtime sets up a list when that buffer is safe to write. It patches values in that same
   buffer on later builds with the same structure. A matching template may also be copied
   into a free buffer. Its sprite pointers and each group of list-owned plane pointers are
   rebased to the destination's DMA addresses. Shared plane pointers and WAIT positions are
   copied as emitted. A new walk can keep the template when the plane mapping, delays, DLI
   schedule, sprite destinations and palette bindings all match. A PM-only change can keep
   the palette values and the raster colour record while the template matches. A free buffer
   can skip its palette patch only when it already holds those values or copies them from a
   current buffer. A simple sprite layout keeps its positions when the HPOS segments and
   placement-relevant occupancy match. A single HPOS segment depends only on whether that
   sprite has any occupied rows.
   The Copper and COP1LC may own two distinct buffers, and neither can be modified while it
   is owned. With VERTB masked, the presenter finishes the walk and sprite preparation and
   sets the display work for the frozen input. It then enables VERTB for the Copper and the
   conversions. A nested VBI restarts only the collecting input and uses the current list
   for DLI delivery. The Copper emitter reads the frozen input and prepared layout, and writes
   only the free list. Publication follows conversion and is indivisible with respect to VERTB.
   A quit or service stop during preparation after the unmask prevents publication.
   The DLI generators retain their own
   stores and the read instants of point 4. HPOS and SIZE are shared with the collision walk.
   A cacheable handler can use a second lowering. Its indexed reads are either statically
   inside the kept ranges or checked against the same set before the read. Sound stores and
   RANDOM keep their runtime entries and RANDOM receives the usual elapsed-cycle count.
   Each timed store writes its elapsed
   cycle, register and byte directly to the DLI's frame input, and latches the byte as the
   ordinary entry does. A compact record occupies one step slot. Its first word contains the
   end cycle with bit 15 set, its third byte is the value as in a regular step, and its last
   byte is the register with bit 7 set for an indexed write. Placement expands the gaps only
   on a timing miss and maps each output band to its original record's value byte. Collision
   notes index the same input slots. Copper palette sources name byte offsets in the frame
   input, including for top registers and writes by main code. On the direct display path the
   runtime selects the compact entry for a handler whose proof rules out collision-register
   writes. Within one evaluation, consecutive due DLIs using the same compact entry share the
   initial jump check and the final copy of jump registers from the latch. No main code runs
   between those DLIs. Each runs with its own kept bytes, and the batch checks NMIEN, VDSLST,
   the next DLI's start and the space for its records before including it. The handlers that
   write collision registers use batched replay on the A500, with the same slot binding.
   The full recorder and replay also serve the fast-memory path and cache diagnostics.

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
`interp`, the host 68000 core, the 68000 backend and the runtime (phase 6). Phase 7's work is
in [open work](open-work.md). Copied where [donors](donors.md) says the donor module is
neutral; the rest is new.

| Module | Role | Source |
|---|---|---|
| `translator/image.py` | built: the proved boot and game images ([runtime image](runtime-image.md)) and the annotation reader | new, on the donor's structure |
| `translator/decode.py` | built: the table-driven 6502 decoder | new |
| `tools/oracle/` | built: the host 6502 oracle, atari800's `cpu.c` as `liba8cpu` ([6502 oracle](cpu-oracle.md)) | atari800; the perfect6502 driver from perfect6502 |
| `translator/cfg.py` | built: recursive descent from `annotations/` seeds, per resident image | donor framework, new 6502 edges |
| `translator/map.py`, `names.py` | built: `make map` and `make static-map-check` ([static map](static-map.md)), rough names | the donor's `tools/sweep.py` and `tools/code_writes.py` roles, new code |
| `translator/ir.py`, `sem.py` | built: IR ops; lifting of every decoded instruction | `ir` from the donor, 6502 contents; `sem` new on the donor's builder |
| `translator/interp.py` | built: host IR interpreter (the semantics under test) | donor structure, new 6502 state |
| `translator/dlipath.py` | built: a DLI handler's paths on the IR with the values it sets from constants, for the cache's log bound (T17 point 5) | new, with `interp`'s flag and decimal helpers |
| `tests/m68k_core.py`, `uc.py` | built: the host 68000 core, Unicorn's M68000 model with the odd-address, instruction and exception checks, and `assemble` (vasm `-m68000`) ([host 68000 core](m68k-core.md)) | `uc.py` copied from the donor; the core new on its `M68k` class |
| `translator/flow.py` | built: the program analyses: stack depth, routines, flag liveness with summaries, decimal mode, per-instruction live flags (T6, T7, T10) | moved from `tools/contracts.py` |
| `translator/flags.py` | built: flag places, effects of emitted lines, carry polarity, moving flags home (T6) | donor framework, new places |
| `translator/chips.py` | built: the chip registers and their runtime entries (T8) | new |
| `translator/support.py` | built: the decimal helpers `rt_adc_d`, `rt_sbc_d` (T7) | new |
| `translator/lower.py` | built: one instruction → 68000 text under T4–T14, test and program modes | new |
| `translator/emit.py` | built: program mode: leaders, labels, transfers, calls (T10), dispatch (T11), cold paths, far branches, `program.s` | donor framework |
| `translator/smc.py` | built: T12 forms | new |
| `translator/irq.py` | built: the T13 footprint proof, the masked shifts | donor structure, new analysis |
| `translator/cycles.py` | built: the static 68000 cycle table | new |
| `translator/hle.py` | built: the HLE services and their guards: what each row's range must hold, the lowering's plan (T15, T16) | new |
| `translator/clock.py` | built: the guest clock's plan: the base 6502 timing, each leader's count, the folds, the reads' offsets (T16) | new |
| `translator/gen.py`, `check.py` | built: `make gen`, coverage, audit, G1 header and regeneration check, G2 lint | donor |
| `translator/compute.py` | `kind=compute` HLE rows, if any are authorized | donor |
| `src/runtime/` | in part ([runtime](runtime.md)): the entries, the ATR, the OS's cold start and SIOV; to come: the OS VBI services, chip models, interrupt delivery | RoF for the chip models ([donors](donors.md)); the rest new |
| `tests/` | the oracles below | donor harness structure |

## Annotations (`annotations/`, CSV)

In use ([static map](static-map.md)):
- by hand: `entries.csv` (seeds: the boot and game entries, and the handlers the vector
  check finds), `os.csv` (the OS entries guest code calls or jumps to), `handoffs.csv` (the
  jump from the boot image into the game) and `stops.csv` (reachable sites that never run
  and are not code to translate);
- written by `make map`: `indirect.csv` (site → traced targets) and `self-modifying.csv`
  (T12 sites, bytes and classes).

- by hand: `display.csv` (the T9 ranges) and `hle.csv` (T15, G3: a row per owner
  authorization; the three pacing rows of O10).

To come: `tables.csv` (jump and RTS-dispatch tables sized by evidence), if a table needs sizing
beyond the traced targets.

## Tests

| Target | What | Oracle |
|---|---|---|
| `make test-oracle` | the host 6502 core against perfect6502 over the decoder's opcodes, and Klaus Dormann's functional and decimal tests on it, with controls ([6502 oracle](cpu-oracle.md)) | perfect6502, Klaus Dormann's tests |
| `make test-6502` | the IR interpreter, instruction by instruction (random, boundary and every decimal ADC/SBC immediate) and on the images' short blocks, with access probes and its sabotage plants ([6502 oracle](cpu-oracle.md)) | the host 6502 core (`make oracle`) |
| `make contracts` | the measurements behind T4–T13: stack depth, flag liveness with routine summaries, decimal mode, addressing, the handlers' footprint; expected exceptions listed with their reasons, and controls that clearing a list fails | the images, their CFGs and the map runs' state dumps |
| `make test-m68k-core` | the host 68000 core: bare-model controls, 68000 controls and plants for odd addresses, 68020 forms, CPU directives and exceptions ([host 68000 core](m68k-core.md)) | the 68000's address-error and instruction rules |
| `make gen` | generation: the interrupt proof, the program assembled, the HLE table, the audit against `tests/audit.csv`, and the coverage of every executed instruction start of the 14 survey runs | the survey runs |
| `make gen-check` | G1: headers, digests and byte-identical regeneration; G2: the register and CPU-directive lint of the generated text and the guest-name lint of hand-written code; with the generation and guardrail plants | — |
| `make test-m68k` | each lowered instruction in test mode (forms, boundary, every decimal ADC/SBC immediate, masked shifts) and the images' short blocks; every exit through a stub, the live flags compared; with the lowering plants (`tests/m68k_sabotage.py`, lesson 41) | the host 6502 core, against the host 68000 core (`make test-m68k-core`) |
| `make test-blocks` | the generated program as emitted (`tests/m68k_blocks.py`), from every executed leader to the next leader or runtime entry, random states on the image's memory; the call and return protocol, the dispatch chains, the marks, the guest clock's count and its reads' offsets (T16); with the program plants | the same |
| `make test-host` | the whole program on the host 68000 core in program mode, with the OS ROM on the host 6502 core as the runtime stub (`tests/m68k_host.py`); every tape from `game-entry`, the boot tape from `boot-loader`; the reference's chip accesses replayed and its NMIs and IRQs at its sync points (T13); registers, D and I, the flags a leader reads, and RAM at every event, the whole RAM at every named state; coverage over the run equal to the reference's, none executed but unclassified; the host monitor (T13); the host plants (a one-flag plant, every NMI a visit late, a PHP read as the flags not passed, the monitor's three) | atari800 tapes (`reference/tapes.txt`) with `--trace host` |
| `make test-stress` | the stress run (T13): every tape as `make test-host` runs it, with each NMI in translated code moved to a drawn 68000 instruction boundary before the next cut, under the monitor, seeds 1 and 2; the plant `stress-temps` fails it and passes the sync run | the same |
| `make test-os` | the runtime's OS VBI services built for the host (`tests/os_diff.py`): random cases derived from every tape's named states, through the ROM and through the service on the same memory; RAM, chip accesses, the outcome, registers and flags; every ROM instruction of the VBI and SETVBV run; with its plants ([runtime](runtime.md)) | AltirraOS on the host 6502 core |
| `make test-pace` | the pacing rows and the guest clock (`tests/pace_diff.py`, `tools/pace_check.sh`): each row on the host 68000 core against the translated loop it replaces, from the boot tape's play state, with the runtime's own entries and `clock.cpp` built for the host behind both; `pace_alley` over X and the clock at random (the `$66BA` calls with their X and clock, A, X, the clock, S and memory), `pace_room` for every A, the hooks and the wait entries; the clock's functions against their definitions (the exact time scale, VCOUNT, RANDOM against the polynomial's bit recurrence, WSYNC, the wait's policy, the unpaced rule, the deferred VBI); the alley hook's turns and RANDOM without C on the host 68000 core over sequences of reads, folds and WSYNCs, against definitions of their own (`tests/clock_fast_diff.py`); with plants in the runtime's text, the rows and `clock.cpp`. `make test-blocks` and `make test-host` run the program without the rows, their translated loops in place ([runtime](runtime.md), "Pacing") | the translated loops; the polynomial's recurrence; the formulas of T16 |
| `make test-amiga` | the Amiga build on the FS-UAE A500 model: the link audit, the ATR refused unless it is the pinned one, the quit from the VBI, and the translated boot from the boot record's entry to `$932D`, with the RAM and registers at both states, then RTCLOK advancing once per vertical blank, each with its controls ([runtime](runtime.md)) | atari800's boot-loader and game-entry dumps |

Every comparison counts its cases; zero cases fails (lesson 36).
