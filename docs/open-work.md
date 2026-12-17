# Open work

The only work queue, in order. Remove an item in the commit that completes it; the other
items keep their numbers. Each item serves the gate of the phase it is filed under
([phases](phases.md)). The design it builds toward is in [architecture](architecture.md),
the translator's contracts in [translator design](translator-design.md).

**Phase 6 is done** on the FS-UAE `a1200-030` setup ([design](design.md), O2): the game boots
from the user's ATR and plays from the title through the alley and the rooms to game over and
the title again, with joystick and sound (`make test-input`, `make test-route`). All guest code
is generated, and the lockstep is clean at the reference milestones (`make test-host`). The
A500's own checks and speed are item 25's.

## Phases 7 and 8

25. **Performance.** The meter is built: `make profile`'s A500 scenes, nearly deterministic
    (to 18 cycles in 2.84 million), are the bench for runtime steps (judged by cycles a call),
    and `RUNTIME=... make feasibility` weighs a screen with a profile's measured runtime
    ([Amiga build](amiga-build.md), "Profiles").
    Change only the runtime, the translator or HLE rows. The A500's work is here too (phase 6 is
    verified on the `a1200-030` setup, [design](design.md) O2):
    - **The title's plan** (owner, 2026-12-13; [design](design.md) O10, O14, O19), in order, each
      step one commit judged by `make profile`'s title before and after. MEASURED by an FS-UAE
      profile of 100 title fields at title+120 on the A500 setup (the 0.3 tree; the title scene
      asked for 150 fields, and the capture held 100): main code 4,400 cycles a field (3%),
      the presenter 70,100, the DLIs 31,500, the OS's VBI 14,800 (19 `chipWrite` and 18
      `chipRead` calls), the guest clock 7,900, the collisions 5,700 (the title reads none); 961
      passes at `$5726`, 9.6 a field against the 231.8 of an NTSC frame that O6 gives each
      displayed frame; 15 frames built at 88 vertical blanks, the other 73 dropped while the
      presenter converted. A build costs about 227,000 cycles (`buildSprites` 98,000,
      `presentBuild`'s own 47,000, `placeDlis` 31,000, `emitCopper` 20,000), and the conversions
      after it 266,000 of `presentConvert`'s own: the mode 6 and 7 loop about 170,000 (about 19
      scanlines' glyph rows a build, 440 cycles a character's row), `copyPlanes` about 79,000
      (each converted scanline copied into the three lists' planes, a long in 36 cycles). DERIVED
      from `make budget`'s NTSC title frames and `build/gen/cycles.csv`: idle passes (the counter
      at `$9913`, STRIG0, STICK0 and the CONSOL poll) are 93% of the title's main-code cycles, 386
      cycles each; the rest is 2,270 cycles an attract step, one every 81 passes, 2.86 a frame
      (18,408 steps in 6,431 frames). At the pass rate the idle passes alone would take about
      89,000 cycles a field, the steps about 6,500.
      `make profile`'s title (100 fields; its report gives the passes, the attract steps and the
      frames) on this build: 751 passes (7.51 a field), 10 attract steps, 88 vertical blanks
      served, 15 frames presented, 72 dropped. MEASURED (gdb on the A500 setup at title+120, at
      `showLines`' queueing): the conversions are the title's whole text, its ten mode 6 lines
      (scanlines 28–108, screen `$A600–$A6C7`, in player 2's PM memory at PMBASE `$A0`), all
      marked, at each build that follows one from a pacing wait's PM snapshot: `presentBuild`,
      back on guest memory, marks every PM granule (vertical blanks 731 and 755, each followed by
      the ten lines). The reference stores nothing there in the attract (refrun `--trace ram`,
      frames 1400–2500). Step 1 done: the title's idle passes skipped (O10, T16); `make
      profile`'s title with it: 35 attract steps against 10 (0.35 a field, the reference's 2.86),
      main code 1,500 cycles a field, 19 frames presented, 66 dropped. Step 2 done: the OS's
      VBI through inline chip accesses, 14,300 cycles a field to 2,640 (the plan's 1,500 not
      reached: the rest is the C of about a hundred accesses; lower takes assembly, or the
      shadows whose values never change written once, if `make survey` shows the game never
      writes them). Step 3 done (O19): without fast memory the planes on show are the
      converted ones, with each list's own only on the HSCROL lines (64 slots, so the A500's
      chip memory fits); with fast memory the conversions write it and the lists copy, as
      before (a conversion into chip memory dropped cycles on the 68030). `make profile`'s
      title: `copyPlanes` gone, the presenter 78,100 cycles a field, 21 frames presented, 64
      dropped, 31 attract steps (the window falls on another stretch of the title on each
      build).
      4. Finish the Copper template (O14, [T17](translator-design.md#t17-dlis-on-the-copper-decided)).
         The display-list stores mark their ranges, each free Copper buffer keeps its template,
         and `buildCopper` patches its palette, sprite positions and delays on a matching frame.
         The title's generator and one love-screen generator write timed-store streams, and a
         stable DLI path reuses its placement. MEASURED by `make profile`'s 100-field title
         windows on the step 3 build and this build: 24 full emissions before, 3 full emissions and
         19 patches after. The timing model ran 58 times before and zero after. The DLI surface
         took 33,593 and 26,355 cycles a field. Sprite and conversion work differed between the
         windows. The title made 42 and 41 attract steps, with 64 and 66 dropped presentations.
         Copper palette slots now bind directly to the frame input where placement resolves
         each write. All seven cacheable handlers can emit compact timed stores into that input.
         Stable palette changes reuse placement and the band split. The A500 runs the compact
         lowering where the handler's proof rules out collision-register writes. It uses batched
         replay for the other handlers, which bind to the same Copper slots.
         MEASURED by `make profile` over 100 A500 fields from title+120 on each build, DLI
         work fell from 26,355 to 20,029 cycles a field. `presentDliPokes` took 2,683 and 511
         cycles a call, and `buildCopper` took 23,795 and 15,964 cycles a call including its
         callees. The title made 41 and 63 attract steps and presented 22 and 28 frames, with
         66 and 63 dropped. Consecutive due compact DLIs now share the first jump check and
         last latch copy. MEASURED in the same 100-field title profile, the 368 handler calls
         needed 100 checks and copies. DLI work fell from 20,029 to 17,163 cycles a field.
         The title made 74 attract steps and presented 34 frames, with 58 dropped.
         `presentBuild` took 55,945 cycles a field including 32,252 in `buildSprites`.
         `presentConvert` took another 39,369. The target remains under 10,000 cycles a field
         for the title's build and DLIs, with no frame dropped. The sprite row updates, display
         conversions and their measurements are in [runtime](runtime.md#the-presenter).
         The 20-field alley profile at play+60 took 48,407 and 43,155 DLI cycles a field with
         these two builds, presenting 13 frames in both windows. The trial that ran all seven
         compact handlers on the A500 dropped all 19 presentations due in its alley window.
         With compact batching the alley window served 20 vertical blanks against 17 and
         presented 16 frames against 13, with 4 dropped on both builds. The DLI surface took
         52,647 cycles a field against 43,155. `rt_dli_run` took 2,933 cycles a call against
         3,356, by its own cycles.
      8. Accept (the title), on `make profile`'s title: at least 2.80 attract steps a displayed
         frame (the reference 2.86), a frame built at every vertical blank whose frame changed,
         none dropped, and most of the title's waits spun; [runtime](runtime.md), [translator
         design](translator-design.md) and [design](design.md)'s feasibility tables brought to
         the result.
         MEASURED on the A500 in 100-field title+120 windows, the preceding build ran 193 attract
         steps and dropped 28 presentations. The current build ran 233 steps (2.33 a field),
         published 98 Copper lists, dropped one presentation and spun on none of its 390 waits.
         The pacing hook dropped 405,960 guest cycles. The presenter used 55,982 cycles a field,
         including 12,642 self cycles in sprite row updates and 7,736 in Copper palette patches.
         A repeat of the current build ran 207 steps, published 96 lists, dropped four
         presentations and spun on none of 311 waits.
    - **The alley's plan for 50 full frames per second on the PAL A500.** Run one NTSC
      frame's worth of guest time per PAL field at the original's pass rate. Each PAL
      scanout counts at most once and must show the entire game picture due for that
      field, including the playfield, scrolling, palette, players and missiles, with
      the original's timed changes. Publish in time for its Copper start. Reuse the
      displayed frame when the entire picture due for the new field is identical. Use
      one verified change per commit and compare each optimization with its parent on
      the same workload. ([Design](design.md) O2, O6, O10, O14, O19.)

      7. **Restore alley speed.** The PAL A500 setup in FS-UAE took 1,453 fields (29.06 s)
         from the first alley list to the cat visibly reaching centre. The original completes
         the guest walk in 56 NTSC frames, about 1.12 s at O6's PAL rate. Use up to 60 PAL fields for
         the automatic walk-in and at least 95% of the reference pass rate on the keys tape
         as the working speed checkpoint. Step 8 still requires 50 complete, current pictures
         per second. The measured A500 trace had 20 visually identical outputs across 21
         comparable Copper publications. [Measurements](design.md#automatic-alley-walk-in)

         1. **Reuse the picture before building it.** Start with the player and missile
            comparison in `presentBuild`. Changes in recorded HPOS and SIZE writes, PM
            bytes and PM dirty marks selected the changed path first in 20 of 21 completed
            changed builds in the walk-in trace. Use the existing marks to limit the
            comparison to affected inputs. Prove equality on occupied, visible sprite
            rows and effective positions and widths. Use the selected PM source and
            preserve snapshot-to-live changes that alter the picture. Combine this
            with the display-list, plane, scroll, palette and DLI schedule checks against
            the buffers due to be on show. Keep those buffers and skip sprite generation,
            Copper patches and publication when the picture and its timed effects agree.
            Measure the admission cost, builds, publications and guest passes on the
            same 50 physical fields. Exercise unused writes and marks that prove
            reusable, and sprite, colour and scroll changes without a new pass that must
            reach the display.
         2. **Cut the DLI cost in every field.** Price the alley's `$76E3` warm replays,
            their record copies, and `placeDlis` by matched DLI index and step count.
            Reuse the placed bands and value sources when the entry latch, timed path and
            saved dependencies agree. When the same display record can be reused, apply
            the handler's guest stores and latch effects without copying that record
            again. Cover keep-set changes, collision-register writes, timing and cache
            misses with the existing differential and sabotage checks.
         3. **Cut the collision cost in every field.** Time `collideFrame`, its PM scan
            and walk, and the work charged to collision reads and HITCLR. Use the scan's
            existing occupancy and reuse machinery to avoid rescanning unchanged inputs.
            Reuse a result only with the same timed DMA and position inputs, occupied
            rows and latch interval. Keep the before-read and before-clear ordering and
            compare every affected read against atari800.
         4. **Make genuinely changed pictures meet their deadline.** Update the sprite
            words and Copper value slots that changed. Keep sprite placement and the Copper
            layout while their effective inputs hold. In the long walk-in and first-bin
            windows, `buildCopper` averaged 37,765 and 53,103 cycles per recoloured build.
            Price the template match, palette patch and full emission separately. Trace
            the longest VERTB-masked builds and the keys startup conversion stall. Where
            the deadline still fails, shorten the masked section by preparing work from a
            frozen input into a free buffer. Publish only a complete list with matching
            planes and sprites before the Copper latches it. Count every missed deadline.
         5. **Fit the guest passes in the time saved.** The walk-in needs about 21.4
            passes per field at reference speed. At 142,100 cycles per field, that leaves
            about 6,630 cycles a pass if the guest gets the entire field. The keys model
            prices a pass at 10,071 cycles before per-field work. Measure the translated
            path, pacing and `$66BA`, keeps, PM stores, position writes and collision reads
            on matched input. Reduce the hot paths in the translator and runtime, preserving
            the original timing and the `$66BA` call path.
         6. **Close the budget against the reference.** Measure the work per pass and
            the unchanged, changed and startup field costs separately. Price them at the
            original's counts, including work the overloaded run missed. A working split
            for the automatic walk-in is about 35,000 cycles of field work and 4,800 per
            pass. Rebalance it using the measured mixes and check the longest fields.
            Use the automatic walk-in, keys to pause and first-bin approach to check
            both speed and cadence, and recheck the title for shared changes. Extend the
            ledger to pair each scanout with the full atari800 picture due under O6 from
            matched guest state and input. Track guest passes, the Copper list actually
            latched, failed fields, the longest failure run and the worst rolling second.
            The meter must catch a single moving sprite over a stale field and a full
            picture delivered one field late. [Validation scope](checks.md)
      8. **Accept the alley.** On the PAL A500, repeat the automatic walk-in, the 20-field
         window, the extended walk-in and first-bin approach, and the play-to-pause capture.
         Require one VBI and one complete, current game picture in every PAL field. Verify
         the entire scanout against the expected frame for that field. A stale region, a mixed frame that
         disagrees with the reference's raster timing, a late publication or a dropped
         presentation fails the field. The A500 keys and joystick tapes and their controls
         must pass, with no guest cycles dropped in the alley and the existing reference
         tolerances of 5% for passes and 15% for `$66BA` calls. Apply the same full-frame
         check to the moving alley segment of the A500's steered route. Record the
         result in the runtime, translator design and feasibility docs. The full A500
         route acceptance below covers the rooms and return to the title as well.

    - A500 input and full route. The input reaches the registers (TRIG0 0 and PORTA `$F7`
      with the fire button and the stick right, MEASURED). The title's main code misses a
      trigger held 4 frames. Run `make test-input`'s full tapes and pacing and
      `make test-route`'s full route on the A500 setup, including their existing controls.
    - `make test-amiga`'s A500 boot probe captured the title at the 501st vertical blank on the
      compact batch build (MEASURED, one run). Accept: the probe under 600 in five runs, at
      an unchanged limit.
    - First targets, by the owner's decision, through translator optimisations
      ([design](design.md), "Feasibility"):
      - the title and attract mode: 96.1% of the 68000 with the runtime estimate, the guest
        clock and the pacing hook (a pass 411 cycles against a budget of 430), but 174.3% with
        this build's A500 title profile, main code at 12% of the NTSC pass rate (below): the
        runtime fills the field, not the translated code (83.0%). Done: the CONSOL write and
        read at `$7488` and `$748B`, 464 of the 466 runtime calls a frame, are moves of the
        runtime's bytes (T8, "Inline registers");
      - screen changes: 218.0%, mostly the presenter's screen and character-set granules.
        MEASURED on the A500 (the boot check's report): the title's first conversions take
        about 11,800 lines, 38 frames;
      - the collision model ([runtime](runtime.md), "Collisions"): on the A500, before the
        DLIs' timing, a build with no PM store check and no frame walk had the title's dump at
        the 445th vertical blank against the 480th, from the PM store checks, `rt_pm_store`'s
        C calls (one per scanline while main code stores into PM memory) and the frame walk,
        which tests no line on the title, but builds the frame's registers by line for the
        pairs whose objects share rows; with the DLIs' timing it comes at the 512th;
      - the DLIs ([translator design](translator-design.md) T17): MEASURED by FS-UAE profiles
        of 20 alley fields at play+60, the same run built with and without the cache
        (`DLI_CACHE_OFF`), all 25 DLIs a frame replay and cost about 79,000 A500 cycles a frame
        against about 272,000 without the cache. The VBI then comes every field instead of
        every 2.5, and the runtime fills the field: the DLIs (the replay about 1,300 cycles a
        DLI, `dliEvalTo` about 900, `presentDliBegin` about 700), the collision walk about
        20,000 a frame, the OS's VBI about 8,000. Main code gets about 1,500 cycles a frame (1%;
        without the cache about 19,000 in a frame of 2.5 fields). On the title, by an
        instruction profile of 38 fields of its first conversions: `presentDliStep` 7.1%,
        `presentDliBegin` 4.9% and `rt_present_dli_wx` 2.2% of the cycles. Done: the DLIs due
        replay in one loop in entries.s (`rt_dli_run`), MEASURED (`make profile`'s alley, the
        DLIs' self cycles over those replayed) 2,870 cycles a replayed DLI before, 1,790 after;
        and a list's sprites are kept while their sources are unchanged, `buildSprites`
        387,000 cycles a call before and 44,000 after on the title (181,000 and 61,000 in the
        alley). With them the profiles give
        a runtime of 128,000 cycles a field on the title (the presenter 51,000, the DLIs 36,000,
        the OS's VBI 15,000) and 141,000 in the alley (the DLIs 69,000, the presenter 44,000).
        Done in the translator: no return-address compare at an RTS, the stack page guarded at
        the stores (T10); then CONSOL inline (T8). `make feasibility` with those two profiles'
        runtime (`--runtime title=... --runtime alley=...`) and the runtime calls at its
        INFERRED 60 cycles put the title at 216.3% of the A500 and the alley at 174.1% before
        both, 197.4% and 167.7% after T10, 174.6% and 165.9% after CONSOL; the title's
        generated code alone 105.1%, 86.2%, 83.0%. MEASURED by `make profile`'s title on the T10
        build and on CONSOL's: a call of the CONSOL poll at `$7486` takes 156 cycles before and
        76 after, where the static cost and the inferred calls gave 212 and 76: the static cost
        is the A500's to a cycle, and each entry's body takes 32 cycles a call, not 60.
        `--runtime` now costs main code's runtime calls per pass, at their entries' measured
        cost a call, and leaves the DLIs' translated code to the profile; it had the calls'
        bodies in the measured runtime and again at 60 a call, and the DLIs' code in both. With
        the CONSOL build's profiles it puts the title at 174.3% of the A500 (a runtime of 126,200
        cycles a field: the DLIs 44,000, the presenter 42,000, the OS's VBI 17,000; main code at
        12% of the NTSC pass rate) and the alley at 158.0% (140,000 a field: the DLIs 68,000,
        the presenter 43,000, the collisions 13,000; main code at 0%), where the old model gave
        176.2% and 165.8% on the same profiles. From main code, a RANDOM read costs 3,200
        cycles a call and a collision read or HITCLR 2,000 to 2,200: the alley's calls add 636
        cycles to its pass of 3,049, most of them these. The two title profiles of one runtime
        divide it differently (`buildSprites` 20,000 and 5,000 cycles a field), as the guest's
        work in their windows differs. With main code and its calls at 85% of the A500, the
        title's runtime would have to fit about 21,000 cycles a field.
        Done: `placeDlis` keeps a DLI's bands while its steps, first cycle, entry state and the
        walk are those of the last time ([runtime](runtime.md), "The presenter"). MEASURED by
        `make profile`'s alley before and after: a call 183,000 cycles and 45,000, timing about
        25 DLIs (`presentTimeDli`, 4,400 cycles a DLI) and none. The alley's VBI then comes every
        field, not every 1.8, and its runtime stays at 139,000 a field (the DLIs 67,000,
        `placeDlis` among them; the presenter 24,000; the collisions 22,000; the OS's VBI
        17,000; main code 800). The window's presenter builds 9 frames, every one unchanged,
        where the window before built 4 and emitted 2 copper lists: an unchanged frame costs
        93,000 cycles, `compareLast` 48,000 (most of them `bandDiff`'s passes over the bands) and
        `placeDlis` 45,000. `make feasibility` gives 170.2% against 158.0%, from the VBI every
        field and from main code's RANDOM reads, which this window has (3,200 cycles a call) and
        the one before did not (60). On the title main code gets 12,500 cycles a field against
        9,600 (14% of the NTSC pass rate), at 172.3%. Done: `compareLast` compares the bands
        with the last frame built's as longs, and leaves only bands that differ to `bandDiff`.
        MEASURED by `make profile`'s alley, both windows' builds all of unchanged frames (9 and
        12): `build` 48,000 cycles a call before and 13,800 after, an unchanged frame 59,000
        with `placeDlis`' 45,300; the presenter 24,000 cycles a field and 10,800. `make
        feasibility`: the title 171.0% (main code at 15% of the NTSC pass rate), the alley
        168.9% (3%). Done: the title's DLI handler at `$5ABA` replays. The cache takes a handler
        whose every path reaches its RTI within 256 instructions, its log bound the most accesses
        on any path (`translator/dlipath.py`, T17 point 5); `$5ABA`'s loop, refused before for
        its backward branch, has a bound of 7, and only the room's `$8BEF` then ran every
        time. MEASURED by `make profile`'s title, both windows with the same builds and RANDOM
        reads: main code 13,300 cycles a field before and 21,300 after, the DLIs 41,100 and
        31,300; `make feasibility` 171.0% and 164.1%, main code at 24% of the NTSC pass rate; the
        generated code alone 83.0% and 83.7% (the interrupts' static cost 3,700 cycles a frame
        and 4,600). A `DLI_CACHE_CHECK` build's title checks 308 replays against their
        evaluation, none differ; its plant makes all 312 differ. Done: the walk lists the
        scanlines where BPLCON1 changes, and `emitCopper` goes from one to the next where it
        compared every line's delay. MEASURED by `make profile`'s title: those compares took
        11,900 cycles of `emitCopper`'s own 21,700 a call; after, its own cycles are 10,300 a
        call (10 calls each; with `setColours` 41,000 and 31,100). The window's guest work
        differs (10 builds against 11), so the field's figures are not compared. Two title runs
        of builds from one source reached the game's entry at vblanks 374 and 372, and in the
        first the profile has the window's main code, `title_main_loop` at `$5726`, in
        supervisor mode under an interrupt's frame for all 20 fields, the DLIs' level-3
        entries nested in it: explain it (the trace, or main code left in an interrupt).
        Done: a `placeDlis` call whose walk, top and DLIs (first cycles and steps) are the last
        call's leaves that call's bands, its steps compared as longs by `cmpm.l`. MEASURED by
        `make profile`'s alley: a call of 25 DLIs and 191 steps, all unchanged, 45,900 cycles
        before (11 calls) and 17,800 after (4 calls). The windows' work differs (11 unchanged
        frames against 4 recoloured ones, with their copper lists and sprites), so the field's
        figures are not compared; at the first window's 0.55 calls a field the call saves
        15,400 cycles a field (DERIVED). Over the alley's run, 121 of the 141 frames built
        were recoloured (players and missiles moved, or colours changed), at about 345,000
        cycles a build: `emitCopper` 180,000 with 42 `setColours` calls, `buildSprites`
        115,000. Done: `emitCopper` calls `setColours` only at band lines that change one of
        COLPM0 to PRIOR. MEASURED by `make profile`'s alley, recoloured frames whose
        `buildSprites` cost the same to 50 cycles a call: `setColours` 42 calls a list before
        and 24 after, `emitCopper` 179,700 cycles a call and 152,000. Done: `buildSprites`
        scans for lines with data up to the next band of DMACTL, GRACTL, PMBASE or PRIOR, not of
        any register. MEASURED by `make profile`'s alley, recoloured frames whose `emitCopper`
        cost the same to 20 cycles a call: `buildSprites` 114,900 cycles a call before and
        79,800 after, `pmScan` called 42 times a build and once. Done: `emitCopper` visits only
        the lines whose bands change a colour register's value. MEASURED by `make profile`'s
        alley, recoloured frames with the same 24 `setColours` calls a list and `buildSprites`
        cost: `emitCopper`'s own cycles 71,300 a call before and 51,300 after (152,000 and
        131,900 with `setColours`). Done: `emitCopper` keeps each kind's next line (a delay
        change, a sprite's move, a colour change, a DLI) and takes the lowest. MEASURED by
        `make profile`'s alley, recoloured frames whose `buildSprites` cost the same to 100
        cycles a call (24 and 21.8 `setColours` calls a list): its own cycles 51,300 a call
        before and 32,200 after; on the title 11,700 and 8,500. Done: `setColours` goes over
        the colours once, the care bits shifted down. MEASURED by `make profile`'s alley,
        recoloured frames whose `buildSprites` cost the same to 20 cycles a call: 3,040 cycles
        a call before and 2,200 after; on the title, lists whose sprites were kept in both, 3,720
        and 3,380. Done: `pmScan` reads four scanlines' PM bytes a long, and `buildSprites`
        filters the bands of DMACTL, GRACTL, PMBASE and PRIOR once, for its signature and its
        scans. MEASURED by `make profile`'s alley, recoloured frames whose `pmSegments` and
        `emitCopper` cost the same to 60 and 220 cycles a call: `buildSprites` 79,600 cycles a
        call before and 50,900 after (its own 42,400 and 23,900), `pmScan` 22,500 and 8,100. On
        the title, both windows' sprites kept, 13,300 and 13,000; a title window of short scans
        (data on most lines) is not measured on this build. Done: `rt_dli_run` replays inline
        (entries.s's REPLAY macro, also `rt_dli_replay`'s body), with no saves a DLI, and the
        input's DLIs and the counters added once at its return. MEASURED by `make profile`'s alley, windows whose replayed DLIs read
        5.29 and 5.24 bytes and copy 7.68 and 7.53 steps each: 1,765 cycles a replayed DLI
        before (the replay 1,143, the rest of `rt_dli_run` 622) and 1,521 after (1,047 and 474).
        Done: a `placeDlis` call that leaves the last call's bands compares the DLIs' steps as
        one block, the DLIs' slots in order and the last call's, and `compareLast` compares the
        bands with the last frame built's only when `placeDlis` filled them anew since they last
        matched. MEASURED by `make profile`'s alley, calls of 25.1 and 24.9 DLIs and 184.8 and
        185.5 steps: `placeDlis` 20,900 cycles a call before and 16,100 after (164 cycles a DLI
        where it took 317, and the steps' `cmpm.l` loop at 44 a step); `build`'s own 15,300 and
        10,400 (13 unchanged frames and 2 recoloured, against 16 and 1), its band compare of 64
        longs, 4,600 cycles a call, not run. The title, every frame recoloured with new bands,
        the same to 2%. Done: a recoloured frame skips `checkBands` (its registers are
        structural: their bands and the top are the last frame built's, which passed it), the
        top's colours are set by their own loop, and a band line's `setColours` compares by
        pointer and copies the change record as longs. MEASURED by `make profile`'s alley,
        recoloured frames of 24 and 23.7 `setColours` calls a list: `setColours` 2,233 cycles a
        call before and 1,746 after, `emitCopper` with them 97,000 and 87,700, `checkBands`
        14,200 not run; on the title, 4 band lines' calls a list in both, 28,200 and 23,900, and
        `checkBands` 3,100 not run. Done: the bands are split once into HPOS and SIZE's, the
        sprites' registers' and the colours' (without repeats), again only when `placeDlis`
        fills them anew or the frame is walked; `emitCopper` walks the colours' list, and
        `setColours` compares only the colours of the registers a line changes. MEASURED by
        `make profile`'s alley, recoloured frames of 23.7 and 23 `setColours` calls a list:
        `setColours` 1,746 cycles a call before and 1,438 after, `emitCopper` with them 87,700
        and 73,100; `buildSprites` 49,400 and 40,800 (`pmSegments` 19,900 and 13,900), and the
        split 17,400 when it runs (one call of the window's three). On the title, 4 calls a
        list in both, `emitCopper` 23,900 and 21,800. Done: `buildSprites` places the lines
        between two bands of the registers they read in a function of its own (`spanLines`),
        reads a line's PM bytes before it scans (`pmScan` only past an empty line), and takes
        the segments at a data line where one starts. MEASURED by `make profile`'s title,
        windows of 4 rebuilds each (204 and 234 data lines): the lines' loop with its scans
        1,935 cycles a data line before and 1,330 after, `pmScan` called 208 and 76 times; the
        alley's rebuilds, with no data lines, 46,600 and 45,500 a call. Done: the collision
        walk keeps the pairs it chose while the top's HPOS and SIZE, the writes' extents and the
        bits set are the last choice's. MEASURED by `make profile`, windows of the same walks
        (20 on the title, 48 in the alley), none of which went past the choice: `walk` 8,500
        cycles a call before and 2,500 after on the title, 9,000 and 6,700 in the alley (the
        choice made again at 5 of its 29). Done: `timeScale` skips the high half's products of a
        count below 2^16. MEASURED by `make profile`'s title, 251 and 250 calls: 441 cycles a
        call before and 367 after. Done: `bandDiff` takes bands of the same lines and registers,
        band for band, in one pass. MEASURED by `make profile`'s title, 15 runs of 15 bands and
        17 of 14: 327 cycles a band before and 141 after. Done: each cache entry holds its
        replay as 68000 code (`dlicode.cpp`: a read a `cmpi.b` of its byte, a step a `move.l`
        of it, a register immediate stores to the latch and the input), written at its first
        replay whose reads find their bytes, which REPLAY calls; `rt_dli_run` compares a DLI's
        line as a byte and VDSLST as a word, and makes `presentDliBegin`'s empty count, its
        cycles and the display shown only at a miss and at its return. MEASURED by `make
        profile`'s alley, windows of 454 and 507 replayed DLIs of 5.26 and 5.31 reads and 1.0
        stores each, more work after (7.6 and 8.7 steps, 3.5 and 4.05 writes, 57 and 75 calls
        of `rt_dli_run`): 1,542 cycles a replayed DLI before and 1,089 after (`rt_dli_run` 551,
        the entries' code 538), 35,000 cycles a field and 27,600. On the title, the same 472
        DLIs evaluated and 338 and 339 replayed: the DLIs' replay and runs (`rt_dli_run`,
        `dliEvalTo`, the entries' code and its writing) 12,100 cycles a field before and 12,600
        after: the code written at 5 of the 41 replays that found it not yet written (a build that
        wrote it at each run wrote it 23 times, 3,200 cycles each). That alley profile had the DLIs'
        replay (27,600 cycles a field, about 1,090 a DLI: the entries' code 540, `rt_dli_run`'s
        loads and checks 550), the unchanged frame's compare
        (`placeDlis` 17,300 cycles a call, 8,100 of them its steps', which the replays could
        vouch for: entries.s, dlieval.cpp and present.cpp), the recoloured frame's own costs
        (`emitCopper`'s 32,000, `setColours`' 16 colour bytes, 480 cycles of a call), the
        collision walk's frame scan (`scanStep` and `scanWrite`, 6,600 a field); on the title,
        `placeDlis`' placing (15,000 a call), `build`'s compare of the screen's marks (4,200 a
        call, near the bus's floor as longs);
      - the rooms' fishbowl, which freezes on the A500: the picture stops while its DLIs keep
        storing RANDOM into AUDF2. The VBI's work (the DLIs and the collision model) fills a
        field, the VBI nested in the presenter's conversions drops its frame, and the
        conversions never finish. Done: `$8BEF` replays (RANDOM's stores in the cache, T17
        point 5). MEASURED by FS-UAE profiles of 20 fishbowl fields at room-5+60 on the A500,
        built before and after from a program that forces the fishbowl (a scratch annotation):
        the DLIs 83,300 cycles a field before and 28,400 after, the collision model 48,000 and
        93,500 (`scanStep` 252 calls a field, the walk 34,000 cycles of its own a call,
        `scanWrite` 21,000), main code about 100 and 60. Then the collision model's scan over
        only the noted steps (255 a frame, the fishbowl's about 110): the collision model 26,000,
        the presenter 48,000 (1,500 before), the DLIs 51,200, main code 640; the VBI's service
        reaches only 60–70% of the fields. MEASURED by the scratch freeze check (that build, the
        stick moved at random every 25 VBIs): the picture moves, 3 to 6 frames per 25 VBIs, for
        1,550 VBIs, then freezes again with the VBI's DLI evaluation nested in the presenter's
        conversions. Next: the DLIs' evaluation (`rt_dli_run`, `rt_dli_cache`'s entries,
        `presentTimeDli`) and the presenter's `placeDlis` in the fishbowl, until the freeze
        check runs 5,000 VBIs without a freeze;
      - the guest clock itself (T16): 5–10% of the A500, a lea per block; option C (adds only
        off a spanning tree) is its named optimisation.
      - the sound's renders ([runtime](runtime.md), "The sound"): MEASURED on the A500 setup
        outside the game, about 1.4 raster lines a window; a filtered tone's beat loop 307–355
        lines and filtered noise's 534, at every change of the filtered sweeps, which change
        AUDF every frame.
    - The figures above, before the 50 Hz step (O6, 2026-12-04), weigh main code at the NTSC
      pass rate, 1.2 times today's. Since the display's per-list planes and the pacing waits'
      PM memory, the A500 reaches the title at the 485th vertical blank against the 429th
      (`make profile`, one run each): find what costs it (the planes' copies, the sprites
      rebuilt at each wait's marks).
    - Accept: `make feasibility` with the measured runtime puts the title at the pass rate, or
      the owner accepts what remains.
