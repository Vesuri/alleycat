# Translation lessons

Rules for building the offline 6502 → IR → 68000 translator. Copied from Secret Weapons of
the Luftwaffe's `docs/translation-lessons.md` at the commit pinned in `manifest/donors.tsv`,
with every x86 statement rewritten for the 6502 and the 68000 ([donor changes](donor-changes.md)).
Format: **rule**, why, *provenance*. Abbreviations: SW Secret Weapons of the Luftwaffe,
XW X-Wing, SL Slicks, RoF Rescue on Fractalus, RV Revs, VT Vette, PK Pokeri. Paths are
relative to each project. The generic translator rules are in AmigaXDev
`docs/playbooks/new-port-playbook.md` §7; the measurement and validation method in AmigaXDev
`docs/reference/measurement-method.md` and `docs/reference/validation-harness.md`.

## Guardrails

The numbered guardrails are Alley Cat's own, cited by number from code, tests and docs.

| # | Guardrail | Enforced by |
|---|---|---|
| G1 | Guest routines exist only as generator output. Generated files carry a hash header (translator sources, annotations, input image) and are never edited. | Build check: every `.s` under `build/gen/` has a valid header; regeneration is byte-identical. |
| G2 | Hand-written code is the **runtime** only: Atari OS services, chip models (ANTIC, GTIA, POKEY, PIA), SIO from the ATR, interrupt delivery, display, audio, input. Named by surface item (`os_setvbv`, `gtia_w_hposp0`, `pokey_r_random`), never by guest address. | Lint: no guest-address-named symbol outside generated code. |
| G3 | Native replacements of guest routines (HLE) are an explicit table in `annotations/hle.csv`, each entry: guest range, reason (device-bound or measured hot), oracle. Default empty; each row authorized by the owner. Callers of a replaced routine stay generated. | `make gen` prints the table and its count; RV `MANUAL_FUNCS` empty precedent. |
| G4 | A wrong result is fixed in IR semantics, lowering or annotations, then regenerated, never by patching output or adding a hand routine. | G1 hash check. |
| G5 | Phase order is a hard gate: the instruction differential is green before block lowering; block lowering is green before any target build links game code. No target milestone counts unless its pixels come from generated code. | [phases](phases.md) exit criteria name generated-code coverage, not pictures. |
| G6 | `make gen` reports coverage against the atari800 traces: executed guest instruction starts translated / self-modified / HLE / unclassified (no interpreter). The HLE and self-modified shares are tracked numbers. | Trace-driven report; fails on executed-but-unclassified bytes. |
| G7 | First visible output early **from the translator**: the boot loader, the `$0400` mover and the loading screen are the first traced subgraph on the target. | Phase 5 met it: the loading screen on the A500 comes from generated code ([runtime](runtime.md), "The boot check"). |
| G8 | No captured frames, invented behaviour or speculative names in shipped code. Names carry an evidence class. | SL `7c89a44`, `f4728a1`, `fa6060d`, `d71b7af`; VT `symbols.csv` evidence column. |

## Process and scope

1. **Standing rules must name both failure modes you expect**: emulation and hand-porting.
   SL's rules blocked emulation but not hand-porting, and it hand-ported. *SL AGENTS.md;
   AmigaXDev playbook §7*
2. **Build discovery and validation infrastructure exhaustively up front, not reactively**:
   every reactive addition on RoF was a scar. *RoF postmortem*
3. **Translator output quality is a prerequisite milestone before mass generation**: one
   generator fix upgrades the whole corpus; late fixes left every intermediate regen worse.
   *RoF postmortem 2.1; RV transpiler.md*
4. **Generation fails rather than emitting a plausible stub** (unknown OS entry, annotation
   address not an instruction start, unresolvable target): a silent stub reads like a
   routine that runs and does nothing. *RV transpiler.md §What make gen reports*
5. **Unknown control flow, code writes, interrupts, chip registers and OS entries fail
   loudly until deliberately supported.** *SL AGENTS.md*
6. **Oracle-tested code that is never linked is deleted**: SL removed 2,035 such lines.
   *SL `974ff50`*
7. **Profile an end-to-end slow skeleton on the target before choosing optimisation work**:
   RoF's "algorithmic floor" was wrong; the ceiling was GCC. *RoF postmortem 4.1*
8. **A structural fix is not a performance fix**: measure separately. *RV transpiler.md
   (build_regions bought no framerate)*

## Runtime image and static map

9. **Disassemble the image that executes, not the file**: the k-file stream is loaded by
   the boot sectors and then moved down by `$0400`. Prove the runtime image by two
   independent means (the reference capture, and the loader's semantics applied offline).
   *SL README; RV static-map.md §REVS2 unpacks itself*
10. **One address convention, never mixed**: the 6502 guest address, qualified by the
    resident image (`boot`, `game`) where code differs. *VT static-map.md; SL README*
11. **The entry-point sweep is complete before the first generated line**: `JMP (abs)` and
    RTS-dispatch targets with their full tables, every vector (VDSLST, VVBLKI, VVBLKD,
    VIMIRQ, the POKEY IRQ vectors, DOSINI, RUNAD), callbacks, mid-routine entries. Seeds
    live in a reproducible `annotations/entries.csv`. *RoF postmortem 1.1; RV
    entrypoint-sweep.md*
12. **Definition of done: no referenced-but-undecoded address; residue counted and
    reported**: RV accepted 685 bytes explicitly; VT reports 5.2%. *RV static-map.md; VT
    static-map.md*
13. **A coverage number that improves because the tool got looser is worse than no
    number**: RV's widened pointer lookback fabricated targets and was reverted. *RV
    static-map.md*
14. **Never use linear sweep to classify mixed code and data**: every byte decodes as some
    6502 opcode, so a sweep turns tables and graphics into plausible code. *VT
    static-map.md; SW x86-notes.md*
15. **Combine static and live evidence; static is an upper bound, the trace a lower
    bound.** *SL source-inventory.md; VT static-map.md*
16. **A body no scenario drives is unproven, not dead**: trace absence is not proof. *RV
    faithfulness-seam.md*
17. **Code at an address can be different code at another time**: the boot loader's pages
    are overwritten by the game, and RV builds code in pages at run time. Key translated
    code by resident image, not address alone. *RV entrypoint-sweep.md*
18. **Orphan runs and nested calls are classic boundary bugs**: RV dropped code that ended
    in a terminator and turned a call into a goto. Report every orphan; never infer
    membership from fall-through alone. *RV transpiler.md §Porting checklist*
19. **Loops spanning a mid-routine entry must stay branches**: splitting at entries turned
    loops into mutual recursion and stack growth in RV's C. A guest jump is a `bra`, a
    guest call a `jsr`; never conflate. *RV transpiler.md §build_regions*
20. **Behavioural naming is an early concentrated pass; one symbol file feeds the
    generator; names need evidence.** *RoF postmortem 1.2; VT static-map.md*

## Self-modifying and runtime-built code

21. **Classify every code write mechanically and emit a faithful runtime form; do not
    hand-stub**: RV had 59 sites in five classes (operand, opcode, branch, call, extent).
    Unhandled values report, never pick a branch. *RV transpiler.md §Self-modifying code*
22. **Prove the absence of code writes with a byte-level trace check, per path and per
    resident image.** *SL external-surface.md*
23. **A patched call or jump target set is explicit and checked at generation time.** *RV
    transpiler.md*

## Seam between translated and native code

24. **Write the seam rule before the first native routine**: is the behaviour defined by
    the guest code? Then it stays generated and validated; platform variation is a small
    guarded addition. *RoF postmortem 5; RV faithfulness-seam.md*
25. **Price chip access per register before choosing the seam**: an Atari game writes its
    chips directly, so per-register entries are the natural seam only while each is a
    direct call and the access counts ([external surface](external-surface.md)) are small. RoF measured a generic
    bus path too slow on the A500; SL saw 1.36 M VGA writes from 16 sites, which favour a
    routine-level seam. *RoF; SL external-surface.md*
26. **Every seam has an explicit register, flag and memory contract in both directions.**
    *SL native-graphics-abi.md*
27. **A seam hands over every register live at that address, not what the default callee
    reads**: RV shipped a months-long corruption from a stale Y. *RV faithfulness-seam.md*
28. **Treat an OS call as clobbering everything its contract does not preserve**: RV's MOS
    calls clobbered registers invisible in the listing. *RV faithfulness-seam.md*
29. **Flags can escape a routine**: RV's V survived `CMP` to the caller. Default: flags
    live at return unless interprocedural analysis proves otherwise; exits all-live. *RV
    faithfulness-seam.md*
30. **A trap or exit happens at the guest instruction boundary, after preceding stores.**
    *RV faithfulness-seam.md*
31. **The VBI and DLI are asynchronous state, not calls**: they interrupt game code
    anywhere SEI does not mask them (they are NMIs). Deliver them from the Amiga interrupt
    with a generation-time footprint proof and a host monitor; sync points belong in the
    test harness. *SW irq-plan.md; AmigaXDev playbook §7*
32. **Spin-waits: a wait on a chip register (VCOUNT, WSYNC) is a device-model gap; a wait
    on RAM (RTCLOK) is a hook candidate. Report the candidates; hook only waits that own a
    frame**: RV used 1 of 41. *RV transpiler.md §Spin-waits*

## Validation

33. **Ground truth is the original under atari800, never the port or a host
    approximation.** *SL, RoF, RV*
34. **The differential oracle must be independent of the translator**: RV's transliteration
    oracle shared the generator, so generator changes were invisible to it. The original
    bytes on the host 6502 core against generated code on the host 68000 core are
    independent. *RV validation-harness.md; SL validation-harness.md*
35. **Name what the two sides of a differential share; check that thing another way**: the
    6502 oracle is atari800's own core, so it is cross-checked once against perfect6502
    and Klaus Dormann's tests. *RV validation-harness.md*
36. **No vacuous green: zero comparisons fails; a registered test without fixtures
    fails.** *RoF postmortem 3.1; RV validation-harness.md*
37. **Compare the complete live-out: registers, flags, memory, the chip-write sequence,
    interrupts, stops**: RV saw 4 of 9 sabotages pass a memory-only diff; the order of
    hardware writes is semantic. *RV validation-harness.md*
38. **Mask undefined flags; do not canonise them** (the NMOS N, V and Z after a decimal
    `ADC`/`SBC` where the game never reads them). *SL validation-harness.md*
39. **Randomise the whole state including gating bytes; decorrelate flags from values**: a
    branch on a flag is not a branch on the value. *RoF postmortem 3.1; RV
    faithfulness-seam.md*
40. **Add explicit boundary cases random state cannot reach**: equality, page crossings,
    `$FF`/`$00` wraps, `JMP ($xxFF)`, zero-page index wrap, stack wrap, BCD digits above 9.
    *RV validation-harness.md*
41. **Sabotage every new oracle before trusting its green.** *RV validation-harness.md*
42. **Endianness cannot hide behind a host run**: the 6502 is little-endian and the 68000
    big-endian. Run every differential on the big-endian host 68000 core and lint wide
    aliases of guest RAM. *RoF postmortem 3; RV validation-harness.md*
43. **Whole-run determinism: byte-equal guest RAM at a frame against a recorded reference,
    on more than one tape; record from a clean tree.** *RV validation-harness.md*
44. **Every negative observation needs a positive control; a time limit is never
    success.** *SL validation-harness.md*
45. **Build-flag changes must invalidate objects, or a "green" tests stale code.** *RoF
    transpiler.md*
46. **Count fallback and dispatcher entries in production scenarios and fail on any
    unexpected one.** *RV `make transtrap`; SL architecture.md*

## Reference loop products

47. **Record per milestone: executed addresses and block entries, direct and indirect
    edges, NMI and IRQ entries with their instruction count, chip reads and writes,
    code-region writes, SIO sector reads, frame and RAM hashes.** *SL reference-contract.md*
48. **Record every machine personality the program probes**: PAL and NTSC (`$D014`), and
    the OS ROM if the game depends on it (O7). *SL reference-contract.md (286 and 386)*
49. **Instrument the reference emulator by patch, kept in the repo**: atari800 patches in
    `tools/atari800/patches/`. *SL `tools/patches`*

## What Secret Weapons of the Luftwaffe did late

From X-Wing's `docs/port-plan.md` ("What SWOTL's history says to do differently"), applied
to Alley Cat. SW drew its first picture from generated code 28 hours after its first
commit; about 40% of its later commits went to speed, much of it undoing early choices.

50. **Settle the memory and register contract before mass generation**: SW redesigned its
    contract on days 8–10 and re-plumbed its harness and sabotage plants. *SW speed-plan.md
    §5, `276a0dd`*
51. **Interrupts asynchronous from the start**: SW's polls at 2,096 loop heads cost 5.15%
    of the meter's cycles and kept native routines behind exact-poll scopes. *SW
    irq-plan.md, `f790ab0`*
52. **Do the display once**: SW rebuilt its display four times before settling on dirty
    rows from the graphics code's own stores, presented at the frame boundary. *SW
    `749b4ba`, `90ae46d`, `a86b15c`, `deec51c`*
53. **A deterministic cost meter and a fixed-work bench before any speed step**: SW's first
    speed round, judged on frame times, was noise. *SW speed-plan.md §5–6, `b9b6374`*
54. **Profile several heavy scenes, not the opening frames**: SW tuned on one fixture for
    2.5 weeks. *SW `4838add`*
55. **Pin the emulator builds before the first baseline**: SW's FS-UAE x86_64 → arm64
    switch invalidated every number. *SW `f10fde2`*
56. **Choose gates by what changed; never hook Unicorn per instruction**: SW's count hook
    made a host run 291 s instead of 43 s. *SW `9d7600d`, `d4d254e`*
57. **Find self-modifying regions in the map, and range-check every indirect transfer that
    can land in one**: SW's unresolved `call dx` into its cell walk crashed after two
    minutes of play. *SW `df529b7`*
58. **Quitting and every input device are milestones before the first release.** *SW
    `c3b06de`, `4f2e480`*
