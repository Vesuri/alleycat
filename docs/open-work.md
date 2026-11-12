# Open work

The only work queue, in order. Remove an item in the commit that completes it. Each item
serves the gate of the phase it is filed under ([phases](phases.md)). The design it builds
toward is in [architecture](architecture.md).

**First version:** the game boots from the user's ATR on the FS-UAE A500 model (1 MB) and
plays from the title through its screens, with joystick and sound. All guest code is
generated, the lockstep is clean at the reference milestones, and the speed is measured
(item 24). Phases 7 and 8 follow it.

## Setup

1. **Copy the translator method.**
   - Take Secret Weapons of the Luftwaffe's standing rules and guardrails G1–G8,
     `translator-design.md` and `translation-lessons.md` from the pinned commit, after X-Wing's
     `docs/port-plan.md` ("What SWOTL's history says to do differently").
   - Rewrite every x86 statement for the 6502 and the 68000, starting from the contract
     proposals in [architecture](architecture.md). Mark what is not settled.
   - Accept:
     - `AGENTS.md` carries the rules.
     - `docs/translator-design.md` states the register, memory, flag, call, SMC and interrupt
       contracts, each as open or decided.
     - `docs/donor-changes.md` lists what was copied.

## Phase 1: Atari reference loop

2. **Instrumented atari800.**
   - Pin the atari800 7.2.1 source by SHA-256 in `manifest/`. Keep in-repo patches in
     `tools/atari800/patches/` with an `ORDER` file. A make target builds it into `build/`.
   - Run modes: headless, a disposable copy of the ATR, built-in AltirraOS (O7), PAL and NTSC.
   - Input: a script by frame for joystick, trigger, console keys and keyboard.
   - Stops: at named states (PC hit count, frame, RAM predicate), each with a distinct exit
     reason.
   - Dumps: 64 KB RAM, the CPU registers, the chip write latches and the frame.
   - Traces: executed PCs with cycles, NMI and IRQ entries with the retired instruction
     count, every I/O read with its value, I/O writes with line and cycle, and writes to
     executed bytes.
   - Starting points: Rescue on Fractalus's FIFO-monitor practice and `atari-dl-analyzer`
     ([donors](donors.md)).
   - Accept:
     - `make ref-boot` stops reproducibly at the loading screen, the first `$932D`, the title
       and the first playable screen.
     - Two runs give byte-identical dumps, and a changed input script changes them (control).
     - An unknown state name fails.
3. **Prove the runtime image.**
   - Read the boot sectors and settle how the loader ends the stream
     ([source inventory](source-inventory.md)).
   - Apply the loader's semantics and the `$0400` copy independently of atari800.
   - Accept: the result equals the reference RAM at the first `$932D`, except for named
     OS-written ranges, each with a reason.
4. **Reference tapes.** Fixed input scripts with named milestones:
   - boot to title, and the attract mode;
   - the first screen, and each kind of screen the cat reaches;
   - losing a life, and game over.

   Accept: listed in `docs/reference-loop.md`, and each reproduces its dumps.
5. **External-surface survey** (`docs/external-surface.md`), MEASURED over the tapes:
   - **OS:** the OS ROM addresses executed and the vectors set; OS RAM variables read.
   - **Chips:** every chip register read and written, with its sites.
   - **Display:** the display lists per screen (modes, LMS, DLIs, HSCROL/VSCROL, CHBASE,
     PRIOR, GTIA mode).
   - **Players and missiles:** resolution, widths, VDELAY, mid-frame HPOS changes.
   - **Collisions:** the registers read and HITCLR timing.
   - **POKEY:** AUDCTL, distortions, timers and IRQs, RANDOM, the keyboard.
   - **Timing:** WSYNC and VCOUNT; the PAL check at `$D014`.
   - **CPU:** SED, undocumented opcodes, writes to code.
   - **ROM data:** which OS ROM bytes are read (the font: O9).
   - Accept: every surface item has a runtime owner in [architecture](architecture.md), or a
     question raised to the owner.
6. **CPU budget.**
   - The busy share per frame: cycles outside identified idle loops, over the cycles left
     after ANTIC DMA, per tape, PAL and NTSC.
   - The instruction mix and the instructions per frame.
   - Accept: MEASURED in `docs/source-inventory.md`, the feasibility estimate in
     [design](design.md) updated with them, and O5–O7 raised with the owner with these
     figures.

## Phase 2: static and live map

7. **Decoder, image and CFG.**
   - `translator/` gets `image` (the proved captures), `decode` (the 151 documented opcodes
     plus any the survey found) and `cfg` (recursive descent from `annotations/entries.csv`).
   - Seeds: boot `$0706`, init `$0714`, `$0400`, `$932D`, the VBI/DLI/IRQ vectors seen in the
     trace, and the indirect and RTS-dispatch targets.
   - Two resident images: the boot loader, and the game after the move.
   - Accept:
     - `make map` writes the annotations.
     - `make static-map-check` shows no executed byte unclassified and every SMC site
       classified (operand or opcode patch).
     - `disasm/symbols.csv` has rough names with evidence classes.

## Phase 3: 6502 semantics

8. **The host 6502 oracle.**
   - Build atari800's CPU core from the item 2 source as a host library, so the oracle is the
     reference's own core.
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
      pass, and `make gen` prints the HLE table (empty) and the coverage.
13. **Feasibility checkpoint.**
    - Predicted 68000 cycles per frame: the reference's instruction counts per tape times the
      static cost of their lowering, plus the runtime estimate. Compare with the 141,876-cycle
      PAL frame.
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
    - The guest image and the OS cold-start state that item 5 measured.
    - SIO served from the ATR, the OS VBI services, and the I/O entry points.
    - Accept: on the A500 model the translated boot runs to `$932D`, and the guest RAM there
      equals the reference capture (gdb probe).
17. **Presenter for the loading screen and the title.**
    - A display-list walker builds the copper list.
    - Lookup-table conversion of the dirty lines, for the modes item 5 found, and the palette.
    - The host model is checked against atari800 frames first.
    - Accept: the loading screen and the title on the A500 model, from generated code,
      decoded from bitplanes, match atari800 crops.

## Phase 6: whole game

18. **Players and missiles on sprites.** Widths, PRIOR, and HPOS changes if the survey found
    any. Accept: the sprite words and positions match atari800 frames on the tapes.
19. **Collision model.** Accept: the model's values match atari800's for every collision read
    on the tapes, with a control that a shifted player changes them.
20. **DLIs**, if the game uses them: a copper interrupt runs the translated handler. Accept:
    the per-line colours match atari800.
21. **POKEY on Paula.**
    - Copy Rescue on Fractalus's audio and its tests, then adapt them to the AUDCTL and
      distortions the game uses.
    - Accept: the Paula periods and waveforms derived from atari800 `-pokeyrec` streams match
      the model, and the divider tests pass.
22. **Input and the remaining OS services.** Joystick, trigger, CONSOL and keyboard, and the
    shadows the game reads. Accept: scripted input reaches the same milestones as on the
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
