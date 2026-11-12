# Open work

The only work queue, in order. Remove an item in the commit that completes it; the other
items keep their numbers. Each item serves the gate of the phase it is filed under
([phases](phases.md)). The design it builds toward is in [architecture](architecture.md),
the translator's contracts in [translator design](translator-design.md).

**First version:** the game boots from the user's ATR on the FS-UAE A500 model (1 MB) and
plays from the title through its screens, with joystick and sound. All guest code is
generated, the lockstep is clean at the reference milestones, and the speed is measured
(item 24). Phases 7 and 8 follow it.

## Phase 2: static and live map

7. **Decoder, image and CFG.**
   - `translator/` gets `image` (the captures [runtime image](runtime-image.md) proves),
     `decode` (the 151 documented opcodes plus LAX abs and LAX abs,Y, [external
     surface](external-surface.md)) and `cfg` (recursive
     descent from `annotations/entries.csv`).
   - Seeds: boot `$0706`, init `$0714`, `$0400`, `$932D`, the four deferred VBIs and six DLI
     handlers the survey found, and the indirect and RTS-dispatch targets. `$0054`, the RTS
     the mover leaves in ROWCRS, is code: `JMP $0054` at `$6B5F` runs it.
   - Two resident images: the boot loader, and the game after the move.
   - Accept:
     - `make map` writes the annotations.
     - `make static-map-check` shows no executed byte unclassified and every SMC site
       classified (operand or opcode patch).
     - `disasm/symbols.csv` has rough names with evidence classes.

## Phase 3: 6502 semantics

8. **The host 6502 oracle.**
   - Build atari800's CPU core from the pinned source (`manifest/tools.tsv`, as `make
     atari800` does) as a host library, so the oracle is the reference's own core.
   - Cross-check it once against perfect6502 and Klaus Dormann's tests (pinned from Revs,
     [donors](donors.md)) on every opcode the game executes, decimal mode included.
   - Accept: a make target builds it, and a sabotage (one wrong flag) makes the differential
     fail.
9. **IR, semantics and interpreter.**
   - `ir`, `sem` and `interp` for every opcode the game executes.
   - `make test-6502` runs randomized and boundary cases against the oracle: page wraps,
     `JMP ($xxFF)`, zero-page wrap, BCD with valid and invalid digits, BRK.
   - Accept: the instruction and short-block differentials are clean, and every sabotage
     plant is caught.

## Phase 4: 68000 backend

10. **Prove the host 68000 core.**
    - Unicorn's M68000 model (`$AMIGA_UNICORN`, as in the donors) with a memory hook that
      fails any odd-address word or long access.
    - vasm `-m68000` for generated code.
    - Accept: a plant with an odd-address `move.w` and one with `bfins` both fail.
11. **Settle the contracts** in `docs/translator-design.md`, before mass generation. Accept:
    every contract decided, each with the measurement or proof behind it.
12. **Lowering and program emission.**
    - `lower`, `flags` (carry polarity), `emit` (leaders, the JSR/RTS protocol, compare chains
      and the dispatch table), `smc` (operand reads), `irq` (the VBI/DLI footprint proof),
      `gen` (G1 hash header, G2 lint) and display-store marks.
    - A static 68000 cycle table per emitted instruction.
    - Accept: `make test-m68k` and `make test-blocks` are green against the oracle, the audits
      pass, and `make gen` prints the HLE table (only the pacing rows of item 16, once authorized)
      and the coverage.
13. **Feasibility checkpoint.**
    - Predicted 68000 cycles per frame: the reference's instruction counts per tape times the
      static cost of their lowering, plus the runtime estimate. Compare with the 141,876-cycle
      PAL frame.
    - The game is paced by main-loop passes ([source inventory](source-inventory.md), "CPU
      budget"). So the figure that matters is the work per pass at the NTSC pass rate O6
      sets, not the work per frame.
    - Accept: the figures are recorded. If a tape is over budget, raise it with the owner
      before phase 5: translator optimisations, HLE rows, or O6.
14. **Whole program on the host.**
    - The generated program and a host runtime stub on the host 68000 core.
    - NMIs are injected at the reference's instruction counts, and I/O reads are replayed
      from the trace (address-checked, a loud stop on mismatch).
    - Registers and RAM are compared at every NMI and named state.
    - Accept: `make test-host` is clean on every tape, a one-flag sabotage diverges, and
      coverage shows zero executed-but-unclassified instructions.

## Phase 5: first vertical slice on the Amiga

15. **Scaffold the builds** (AmigaXDev new-port playbook §6).
    - The framework subset from `$AMIGA_FRAMEWORK`, `amiga/Makefile` with `-m68000`, and
      `run.sh`, `debug.sh` and `diag_run.sh` on `$FSUAE_COMMON`.
    - Rescue on Fractalus's `diag_run.sh` is the A500 template.
    - Accept: an empty Amiga executable that `./run.sh` boots and quits cleanly on the A500
      setup.
16. **Runtime core.**
    - ATR load and SHA-256 check through DOS before takeover (error 20 otherwise).
    - Takeover and VERTB from Rescue on Fractalus.
    - The guest image, and the OS RAM the game reads before writing it ([external
      surface](external-surface.md)).
    - SIO served from the ATR, the OS VBI services, and the I/O entry points.
    - **Pacing (O6):** passes at the original NTSC rate.
      - Each translated block adds its static 6502 cycle count to a guest clock.
      - At the alley and room delay loops (`$55FE`, `$1E41`) the runtime waits until the
        guest clock reaches the NTSC time the pass would have taken (DMA included, from the
        budget).
      - The title loop (`$5726`) has no delay loop, so it needs the same wait at its pass head.
      - These are HLE rows (T15), each with its owner authorization; the oracle is passes per
        frame against `make budget`.
    - Accept: on the A500 model the translated boot runs to `$932D`, and the guest RAM there
      equals the reference capture (gdb probe).
17. **Presenter for the loading screen and the title.**
    - A display-list walker builds the copper list.
    - Lookup-table conversion of the dirty lines, for modes 2, 4, 6, 7 and 8, and the palette.
    - The host model is checked against atari800 frames first.
    - Accept: the loading screen and the title on the A500 model, from generated code,
      decoded from bitplanes, match atari800 crops.

## Phase 6: whole game

18. **Players and missiles on sprites.**
    - Single-line players, with double width on players 2 and 3.
    - The fifth player.
    - Reuse down the frame by the DLIs.
    - Main-code HPOS writes in the middle of the frame.
    - Accept: the sprite words and positions match atari800 frames on the tapes.
19. **Collision model.** Accept: the model's values match atari800's for every collision read
    on the tapes, with a control that a shifted player changes them.
20. **DLIs.** There are six handlers, up to 25 a frame.
    - A copper interrupt runs the translated handler.
    - Where a handler is proved beam-free, its writes may become copper moves instead
      ([external surface](external-surface.md)).
    - Accept: the per-line colours, positions and CHBASE match atari800.
21. **POKEY on Paula.**
    - Copy Rescue on Fractalus's audio and its tests, then adapt them to the AUDCTL and
      distortions the game uses, including the high-pass filters (AUDCTL bits 1 and 2),
      which Rescue on Fractalus never modelled.
    - Accept: the Paula periods and waveforms derived from atari800 `-pokeyrec` streams match
      the model, and the divider tests pass.
22. **Input and the remaining OS services.**
    - Joystick, trigger and CONSOL, and the shadows the game reads.
    - The space bar, through the OS keyboard handler to CH.
    - The OS VBI's attract colours. Accept: scripted input reaches the same milestones as on the
    reference.
23. **Asynchronous interrupts in production.**
    - VBI from VERTB, and DLIs, guarded by the footprint proof.
    - Accept: the host monitor and a stress run that injects NMIs at random instruction
      boundaries are clean.
24. **First version.**
    - Replay builds reach every reference milestone with equal RAM on the A500 model.
    - The user's route (boot from the ATR, title, play, game over) works at real time.
    - The speed per tape is measured.
    - Accept: phase 6's exit, and the README describes how to run it.

## Later: phases 7 and 8

25. **Performance.** A deterministic cost meter and a fixed-work bench before any speed step.
    Profile several heavy scenes, and change only the translator or HLE rows.
26. **Package.**
    - A WHDLoad slave and an installer that copies the user's ATR.
    - A release audit: no 64-byte block of the ATR, forwards or reversed, in any member, with
      the Atari character set as the stated exception (O8, O9).
