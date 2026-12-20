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
      the same workload. ([Design](design.md) O2, O6, O10, O14, O19; the measurements so
      far: [picture reuse](design.md#reusing-the-picture-after-pm-only-changes),
      [DLI replay](design.md#retaining-dli-records),
      [collision scans](design.md#reusing-collision-rows),
      [changed pictures](design.md#making-changed-pictures-cheaper),
      [guest passes](design.md#reducing-the-cost-of-guest-passes),
      [reference-weighted budget](design.md#pricing-the-original-alley-workload).)

      MEASURED by `make profile PROFILE_SCENES=alley-walk-centre` and `a500_profile.py
      demand`: the automatic walk-in with the stick centred takes 774 PAL fields. The first
      alley list comes at field 30, the sprite reaches the centre at 772 and the guest
      finishes at 774. The reference runs the same 1,200 passes in 56 NTSC frames, 21.43 a
      field under O6. The A500 runs 1.55 passes a field (7.2% of the reference's rate), and
      the translated main code gets 2.5% of the CPU. The meter charges the deferred VBI to
      field service even when its generated entry is the root of the captured stack. Each
      item below is priced at the reference's rate.

      The walk-in's workload is not fixed while the A500 is this slow: guest time follows
      real time (each VBI unpaced, each wait dropping lag), so RANDOM and VCOUNT, and with
      them what the game draws, differ with any change of speed. Over the same 1,200 passes
      the keeps ranged from 1.59 to 2.52 a pass (522 to 1,269 cycles a call), the walk-in
      from 741 to 1,095 fields and the full emissions from 20 to 33 on builds whose changes
      did not touch them. Judge a commit by the per-call costs of the entries it changes,
      on matched profiles, and read the field's total as indicative.

      | Work | Now | Target |
      |---|---:|---:|
      | Translated main code, a pass | 2,270 | 2,300 |
      | Runtime calls from main code, a pass | 7,456 | 1,000 |
      | DLIs, a VBI | 48,427 | 5,000 |
      | Collisions beyond the calls, a VBI | 22,006 | 4,000 |
      | Delivery, OS VBI, sound, clock, waits, guest VBI, the rest, a VBI | 18,339 | 9,000 |
      | Presenter, a changed picture | 152,281 | 25,000 |
      | Presenter, an unchanged picture | 50,938 | 2,000 |
      | A field: 21.43 passes, one VBI, a changed picture | 449,465 (317%) | 114,000 (80%) |

      The runtime has to fall about sixfold, from about 403,000 cycles a field at the
      reference's rate to about 64,000. At the busiest reference field's 24 passes the
      targets come to 122,000 (86%). The field's own work (88,772 cycles a VBI and the
      picture) fills the field before a single pass, and the runtime calls from main code
      cost about 3.3 times the code that makes them. The pacing hook (564 cycles a call)
      and RANDOM (640) run without C from the frame position in `a5`'s counts (T16), and the
      keeps and PM stores append to the access log (step 1); the wait costs 10,623 a call, of
      which the PM snapshot (`presentPmWait`) 4,230. On the
      8c1b289 profile at 453,340 cycles a field, no function took more than 9% of the
      cycles. On that parent,
      runtime calls from main code worked out the guest time and the frame position, and
      most brought the frame's keeps or collisions up to it before returning. They took
      875–1,771 cycles a call besides the DLI evaluation and collision walk they triggered
      (keeps 1.94 a pass, PM stores 1.27, the pacing hook 1.01, P0PL and P1PL 0.52 each,
      RANDOM 0.22, HITCLR
      0.26, HPOSP0 and HPOSP1 0.10 each, the wait's setup 0.15 at 6,312). Nearly every DLI
      (19,795 of 19,979) replayed its recorded steps for about 1,920 cycles a DLI. The
      writes of `$76E3` are constants and bytes at addresses fixed by the DLI counter. An
      unchanged picture cost 51,964 cycles (`placeDlis` alone 9,135) because the presenter
      worked out the picture's placement and keys before comparing. Steps 1–5 proceed
      in this order, each step's parts one commit each (a contract revision in [translator
      design](translator-design.md) before the code that depends on it). Each commit is
      judged by `a500_profile.py demand`'s per-call costs on `alley-walk-centre` against its
      parent, with the checks of the code it changes ([checks](checks.md)), and `make
      profile`'s title again where the code is shared. The figures reached go into the table.

      1. **The resolution from the log.** Main code's keeps and PM stores append to the access
         log (T17 point 4: 240 and 332 cycles a call, against 1,062 and 1,094), but its
         resolution still makes each store's call in C, about 400 cycles a store, in the call
         that resolves it: P0PL 4,828 cycles a call (1,688 before), the wait 10,623 (7,400),
         HPOSP0 4,854 (1,462). Steps 2–4 take the bytes before from the log instead: the slot
         map's fill replaces the read-set keeps, the candidate rows' walk the PM keeps, and the
         presenter's rows the screen keeps and the wait's PM snapshot (4,230 cycles a wait, its
         loop 160 cycles a marked row). Each of those steps drops the matching call from the
         resolution, and the step that drops the last drops the resolution.
      2. **The alley's DLIs as a slot map** (O14's table handlers, T17 point 1). `make gen`
         proves `$76E3`, `$4956` and `$49F4` tables and emits each counter value's writes:
         register, source and cycle, WSYNC included (`tests/dli_table_diff.py` holds them to
         the generated code). The runtime evaluates them by T17 point 1's records and marks,
         without running the handlers (entries.s's `rt_dli_table`, about 350 cycles a DLI,
         copying only the changed records' steps in each buffer's range, and a frame whose
         records are the last placement's keeping it by their sequence): the walk-in's DLIs
         32,480 cycles a VBI, against the replay's 48,427
         ([runtime](runtime.md), "The tables"). Where the rest goes (MEASURED, `make
         profile`'s 20-field alley window on d0f4284's DLI code, 25 DLIs a field): the DLI surface 30,719
         cycles a field; `rt_dli_table` 8,957 (2.1 calls a field at about 4,250, nearly all
         fixed per call: its checks, the range's test and the cover's latch loop, about 800);
         `placeDlis` 8,123 (0.6 calls a field, about 90% in `sameFrame`'s and `refreshFrame`'s
         loops over every DLI); `dliEvalTo`, `refill`, `dliEvalBegin` and `dliTableStore` the
         rest. A loop over the frame's DLIs costs 300–600 cycles a DLI on the A500 however it is
         written: fusing the two placement loops into one made an unchanged build's
         `placeDlis` 14,644 cycles a call, against 9,174. So the target needs per-frame
         work only for each changed record, none for each DLI. Left: each write gets a slot in the Copper
         template. At the VBI the runtime fills the off-screen list's slots from guest
         memory, taking from the frame log the byte before the first store after each DLI's
         start, so that no DLI is appended to the frame input. The handlers that are not
         tables (`$2F1D`, `$49A3`, `$5ABA`, `$8BEF`) keep the replay. Target: the alley's DLIs
         5,000 cycles a VBI. Checks: `make test-present` and its plants, `make test-blocks`,
         `make gen-check`, `make test-host`.
      3. **Collisions on candidate rows.** The walk visits only the rows where the players
         whose collision registers the game reads have data. The walk-in reads only P0PL
         and P1PL: the cat's two players against the others. A read walks the candidate
         rows the beam has passed since the last read, and takes the PM byte or position
         from before the store for a row drawn before it (the frame log). Targets: a
         collision read 300 cycles (1,688 and 1,745 now, besides the walk), the frame's
         collisions 4,000 a VBI (18,914). Checks: `make test-collide` with its
         shifted-player control and plants, and `tests/access_entry_diff.py`.
      4. **The presenter on a kept template.** A frame with no log entry and no chip write
         that reaches the picture keeps the shown list without working out its keys. A
         changed frame converts only the PM rows the log names (796 cycles a changed row
         now), rewrites the sprite control words only for the bands whose position or size
         changed, and pokes values into the template's slots (O14). A full emission only
         when the display list or the playfield's DMA changes: the walk-in now emits 20 full
         lists, 179,127 cycles each, in pairs 4–6 fields apart from field 163 on, at 506,226
         cycles a picture. Targets: an unchanged picture 2,000 cycles, a changed one 25,000,
         and no full emission in the walk-in after the alley's first picture. Checks: `make
         test-present` and its plants, `make test-amiga`.
      5. **The translated pass and the VBI's fixed work.** Each JSR (eight in the pass's
         loop, more in its routines) pushes the return address's two bytes on the guest
         stack (24 cycles) besides the native call: call without them where `make
         contracts`' stack analysis proves that no code reads them (T10 revised first). The
         cat's redraw at `$6FA4–$6FAB` (16 rows, two self-modified stores a row, each 16
         instructions with its range check and dirty mark) reads the patched operands at
         every store: read them once where the loop stores nothing into them. Take the rest
         from `make feasibility`'s reference-weighted instructions. Cut the interrupt delivery (4,391
         cycles a VBI), the OS VBI (2,894) and the sound (2,051). Targets: 2,300 cycles a
         pass (2,345 observed, 3,177 reference-weighted) and 9,000 a VBI for the fixed work.
         Checks: `make test-m68k`, `make test-blocks`, `make test-host`, `make
         test-stress`, `make gen-check`, `make contracts`, and `make test-os` for the VBI.
      6. **Restore alley speed.** At most 60 PAL fields from the first alley list to the cat
         shown at the centre, on `alley-walk-centre` and unprofiled with
         `tools/a500_walk_in.py`, and at least 95% of the reference's pass rate on the keys
         tape. The alley's first picture (272 slots converted, 2,965,536 cycles over fields
         4–25 of the walk-in) comes before the first alley list and is a screen change's.
      7. **Accept the alley.** On the PAL A500, repeat the automatic walk-in, the 20-field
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

    - The alley's `$66BA` rate. `make test-input` fails it on the seal's build: 0.88 calls
      a frame in two runs against the reference's 1.08 (−18.9%, tolerance 15%). The seal
      changes no guest state (the `DLI_TABLE_CHECK` build: every frame it kept equal by
      `sameFrame`), and the rate moves with the runtime's speed: the same build with the seal's
      test off gave 0.95, d0f4284 0.98. Every rate the target has given is below the
      reference's (0.83–0.98 in the commits since ac08a4f), so it is a bias of the pacing's
      VCOUNT, not spread: guest time scales main code's cycles by one K a screen (T16 point
      2), while (INFERRED) on the Atari the CPU's share of the 228 machine cycles VCOUNT reads `$41`
      depends on those lines' DMA and DLIs. Find the bias against the reference (where its
      `$66BA` runs fall in its frames, and how many a frame) before more of the alley's
      speed work, which moves the rate; step 7 needs the tolerance met on the A500.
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
