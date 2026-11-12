# Phases and gates

Adapted from Secret Weapons of the Luftwaffe's gates (`docs/donors.md`). Each gate must pass
before work of the next phase is committed. Exit criteria name generated-code coverage, not
pictures.

| # | Phase | Exit |
|---|---|---|
| 1 | Atari reference loop | The original boots unattended under atari800 from a disposable copy of `ref/`; deterministic input; the loaded RAM image and registers captured at the game's entry and at named states; the image reproduced independently from the ATR and the k-file loader's semantics. The busy share per frame is measured. |
| 2 | Static/live map | Entry points, VBI/DLI and other vectors, indirect targets (`JMP (abs)`, RTS dispatch), self-modifying sites, OS calls, chip registers and display lists mapped; static and trace agree; no executed byte unclassified. |
| 3 | 6502 semantics | Decoder and IR cover every opcode the game executes, decimal mode included; randomized instruction and short-block differential against the pinned host 6502 core is clean. |
| 4 | 68000 backend | Generated code assembles for a plain 68000 (`-m68000`) and blocks match the 6502 oracle on a host 68000 core that faults on odd-address word access; audits pass (no unexpected spills, full-flag materializations, dispatcher exits); the whole generated program, with the reference's I/O reads and NMI points replayed, matches the reference's registers and RAM at every NMI on every tape. |
| 5 | First vertical slice | A traced subgraph runs on the A500 model from generated code only, with the minimum chip runtime; RAM and frame match the reference at a named point. |
| 6 | Whole game | All code translated; the chip runtime complete for the surfaces the game uses; lockstep against atari800 clean over the reference milestones; coverage shows HLE share and zero unclassified. |
| 7 | Performance | Profiled on the A500; optimizations in the translator or the HLE table only; all relevant fidelity gates green. |
| 8 | Package | WHDLoad slave, installer that takes the user's own ATR, release audits. |
