# Open work

The only work queue, in order. Remove an item in the commit that completes it; the other
items keep their numbers. Each item serves the gate of the phase it is filed under
([phases](phases.md)). The design it builds toward is in [architecture](architecture.md),
the translator's contracts in [translator design](translator-design.md).

**First version:** the game boots from the user's ATR on the FS-UAE A500 model (1 MB) and
plays from the title through its screens, with joystick and sound. All guest code is
generated, the lockstep is clean at the reference milestones, and the speed is measured
(item 24). Phases 7 and 8 follow it.

## Phase 5: first vertical slice on the Amiga

16. **Runtime core.** The translated boot runs on the A500 model from the user's ATR to `$932D`,
    and the guest RAM there equals the reference capture ([runtime](runtime.md), `make
    test-amiga`). After `$932D` the game waits for RTCLOK (`$733D`). Remaining:
    - VBI delivery from VERTB (T13), with the game's deferred VBI.
    - The OS VBI services: stages 1 and 2, SETVBV and XITVBV. This includes CDTMV1, SIO's timeout,
      which the cold start leaves counting and which calls CDTMA1 at zero.
    - The I/O entry points the game reaches, which stop as not built yet.
    - A way to quit from the running game.
    - **Pacing (O6):** passes at the original NTSC rate.
      - Each translated block adds its static 6502 cycle count to a guest clock.
      - At the alley and room delay loops (`$55FE`, `$1E41`) the runtime waits until the
        guest clock reaches the NTSC time the pass would have taken (DMA included, from the
        budget).
      - The title loop (`$5726`) has no delay loop, so it needs the same wait at its pass head.
      - These are HLE rows (T15), each with its owner authorization; the oracle is passes per
        frame against `make budget`.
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
    - First targets, by the owner's decision, through translator optimisations
      ([design](design.md), "Feasibility"):
      - the title and attract mode: 124.5% of the 68000 with the runtime estimate, so about
        80% of the NTSC pass rate. A pass costs 454 cycles against a budget of 329. Its two
        JSR/RTS pairs cost about 116 cycles each, and the CONSOL write and read at `$7488`
        and `$748B` make 464 of the 466 runtime calls a frame;
      - screen changes: 207.7%, mostly the presenter's screen and character-set granules.
    - Accept: `make feasibility` with the measured runtime puts the title at the NTSC pass
      rate, or the owner accepts what remains.
26. **Package.**
    - A WHDLoad slave and an installer that copies the user's ATR.
    - A release audit: no 64-byte block of the ATR, forwards or reversed, in any member, with
      the Atari character set as the stated exception (O8, O9).
