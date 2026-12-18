# Design and owner decisions

Only the owner changes a row of this table. Rows marked *open* are decision points to raise with
the owner when the work reaches them; until then the stated default applies.

| # | Decision | Value | Status |
|---|---|---|---|
| O1 | Original | *Alley Cat* (Synapse Software, 1983), Atari 8-bit, US release, the k-file ATR in `manifest/originals.sha256` ([source inventory](source-inventory.md)) | decided |
| O2 | Target | Amiga 500: 68000 at 7.09 MHz, OCS, PAL. Phase 6 is verified on the FS-UAE `a1200-030` setup; the A500's checks and its speed are phase 7's (item 25) | decided (owner, 2026-12-06: phase 6 on the `a1200-030` setup) |
| O3 | Approach | Offline static translation of the game's 6502 code to 68000 assembly, on the method of the Secret Weapons of the Luftwaffe, X-Wing and Wing Commander 2 translators. Not a transliteration to C (the Rescue on Fractalus method) | decided |
| O4 | Atari custom chips | The models of ANTIC, GTIA, POKEY and PIA (display, colour, players/missiles, collisions, audio, input) come from Rescue on Fractalus ([donors](donors.md)) | decided |
| O5 | Memory | 512 KB Chip + 512 KB slow ("trapdoor") RAM, the common A500. The tapes execute 7,237 distinct game instructions; with the 64 KB guest image, the runtime and the chip buffers it should fit with room to spare (INFERRED; [source inventory](source-inventory.md), "CPU budget") | decided |
| O6 | Frame rate and speed | The original is NTSC (60 Hz) and is paced by main-loop passes in CPU time, not by frames (MEASURED, "CPU budget"). The port runs an NTSC frame's passes in each displayed Amiga frame: the runtime paces them by the original's cycle time with one NTSC frame (29,868 machine cycles) to each Amiga frame, waiting at the delay loops, so the game takes one NTSC frame's step a displayed frame, and slower only where the 68000 cannot keep up. The VBI, and with it the sound and the music, follows the display. On a PAL display (50 Hz) that is 5/6 of the game's NTSC speed, as on a PAL Atari; on an NTSC display (60 Hz) the game, its VBI and the music run at the original's speed. The display's standard is graphics.library's at the takeover | decided (owner, 2026-12-04: the 50 Hz step, for smooth movement; before, the NTSC pass rate. Owner, 2026-12-06: the rate follows the display's standard, PAL or NTSC, the VBI and the music with it) |
| O7 | Atari OS | The reference runs under atari800's built-in AltirraOS, and the runtime implements the OS services the game uses from its behaviour. MEASURED: the game's only revision-dependent read is VBREAK's low byte, which changes 6 cycles at two sites ([external surface](external-surface.md)) | decided |
| O8 | Release | As in the other ports: no original asset or byte-derived data ships. The executable loads the user's own ATR from disk, checks it by SHA-256 through AmigaDOS before taking over the machine (DOS error 20 otherwise), and builds the guest memory from it at run time. Only translated code ships, so the translator never copies the original's data (tables, graphics, text, sound data) into its output. WHDLoad installation copies the user's ATR | decided |
| O9 | Atari OS character set | May ship in the executable, as in Rescue on Fractalus. It is the only exception to O8's audit. Any other Atari OS ROM data the game turns out to read is a new decision | decided |
| O10 | Pacing | O6 by a guest clock (T16, option A): the translated main code counts its 6502 cycles in `a5`, and the runtime waits for real time to reach that guest time. HLE rows authorized: `pace_alley` (`$55FB–$560E`, the alley's delay loop, its `$66BA` calls kept), `pace_room` (`$1E40–$1E43`), `pace_title` (a wait at `$5726`, by T15's hook form, which also skips the title loop's idle passes: while the attract counter `$9913` is 1–`$7F`, with no trigger edge, the stick centred and no console key held, k passes at once, `$9913` less k with a pass's own stores, registers and flags and the guest clock k idle passes' counted cycles, up to the step pass, the next VBI or a console key's change; owner, 2026-12-13: idle passes are 93% of the title's main code at the original's 13,892 passes a second, more than the 68000 has) and `pace_fishbowl` (`$868D–$868F`, the fishbowl's own delay loop; owner, 2026-12-08: without it the fishbowl ran at the CPU's speed, far too fast on a 68060). When guest time falls more than one NTSC frame behind real time, the lag is dropped, not caught up | decided |
| O11 | DLI timing | A DLI's writes show on the lines atari800's line timing gives them: the translated handler counts its 6502 cycles in `a5` (T16 point 8), and the presenter computes each write's scanline from the NMI's cycle, each line's DMA and WSYNC's release (atari800's model, not cycle-exact hardware). The host check feeds atari800's traced cycles and must match it exactly; the A500 takes a nominal NMI cycle and base cycles, and `make test-present` reports the share of writes that land on atari800's line | decided |
| O12 | Noise on Paula | Statistical, not exact: poly17 noise (AUDC `$80`) is the real poly17 bit sequence in one table, played at the channel's period, or at Paula's fastest with the volume scaled to the in-band power (1/√m for m events a sample); poly5-gated noise (`$00`) is one of 31 pre-rendered gated tables, one per stride mod 31. Checked against atari800's own output: the period, the gate pattern and the in-band power within a stated tolerance ([runtime](runtime.md), "The sound") | decided |
| O13 | Long filtered loops | A filtered or faster-than-Paula channel is a loop of exact windows when it repeats within 128 windows; past that, a beat loop of at most 128 windows: whole periods of the slower of the channel and its filter's clock, ending where the other's events come back nearest (least slip), from a typical phase of the two, played at the period that makes the loop last its ticks. A filtered noise or poly distortion past 128 windows is at most 128 exact windows over its poly round where that fits in four times their width, looped. Checked against atari800 statistically, as O12: every window of the loop exact, its ticks and period, and its in-band power within a stated tolerance of atari800's level on the same windows ([runtime](runtime.md), "The sound") | decided |
| O14 | DLIs on the copper | The display list and its DLIs become the copper list. Each DLI handler is translated to a band generator: for a value of the DLI counter (`$02A8`), the chip writes its path makes, each write's value source and its cycles. The runtime evaluates the generators in DLI order, each read as of its DLI's line (T17), applying the handlers' own stores, and the copper makes the writes at the lines O11's timing model gives, from the generator's static cycles instead of a counted handler. A handler the generator cannot express keeps the copper interrupt's delivery; anything else unexpected is a loud stop. The copper list is a template, built once per display structure (the display list and its bytes, the playfield's DMA, each DLI's line, path and timing, the sprites' layout) with a slot for each value a MOVE carries: each frame the generators, run as the handler's own code with its chip writes stored into their DLI's slots, the shadows and main code's timed writes poke values into the slots of a list off screen, and the placement, the timing and the whole list are made again only when the structure changes. A handler the translator proves to be a table (each write a constant or the byte at an address fixed by the DLI counter, its branches only on the counter) is emitted as each counter value's writes, with their registers, sources and cycles, instead: each frame the runtime fills their slots from guest memory as of each DLI's start, without running the handler's code. The result is checked by `make test-present` against atari800's frames | decided (owner, 2026-11-14; the template, 2026-12-13; table handlers, 2026-12-18) |
| O15 | The border on ECS and AGA | Black: every copper list sets ECSENA (BPLCON0 bit 0) and BRDRBLNK (BPLCON3 `$0C20`). The A500's OCS ignores both, and its border is COLBK, as the Atari's | decided (owner, 2026-11-15) |
| O16 | Volume-only on Paula | Volume-only mode (AUDC bit 4), which main code writes at a sample rate (the fishbowl's eel shock, `$8CD2`: AUDC1 `$1F` and `$10` about every 96 cycles), is a timed stream: main code's AUDC writes into or out of it are recorded with their guest time, and at each VBI a channel volume-only in the frame plays the frame's levels, each sample their sum over a window of 63 machine ticks (Paula period 125) at full scale, over the frame's guest time up to its last NTSC frame, a frame's stream queued live after the last. Pitch and duty follow guest time; a frame shorter in guest time than the PAL frame repeats its stream, a longer one plays its last NTSC frame; another mode's level counts 0 in a stream. Checked against mzpokeysnd fed the same timed writes, every sample exact ([runtime](runtime.md), "The sound") | decided (owner, 2026-12-06) |
| O17 | The release | Pre-alpha versions, 0.1 (06.12.2026), 0.2 (07.12.2026) and 0.3 (08.12.2026): one archive with the executable, a WHDLoad slave and an Installer 43 script that installs the user's ATR, as in Rescue on Fractalus and Revs ([release](release.md)). The installed drawer has two game icons: `Alley Cat` starts the game directly, `Alley Cat (WHDLoad)` through WHDLoad. The ReadMe and the README are written for the user | decided (owner, 2026-12-06; 0.2, 2026-12-07; 0.3, 2026-12-08) |
| O18 | Equal RAM and the target | The equal-RAM gate against the reference is the host lockstep (`make test-host`: the generated program on the host 68000 core, registers and RAM at every interrupt, the whole RAM at every milestone, on every tape). The target is verified live: the input tapes, the user's route through the rooms to game over, the screens against atari800's frames, and the pacing and speed from the program's report. No replay builds. The route is steered closed loop from the game's memory to its goals (`tools/a500_steer.py`), not recorded tapes: a runtime change moves the game's course, and the driver follows it | decided (owner, 2026-12-06; the steered route 2026-12-14) |
| O19 | Bitplanes on show | On a machine without fast memory (the A500; its slow memory is on the chip bus) the mode lines convert into one set of planes in chip memory, the set on show, as the Atari shows a stored byte at its line's next fetch, but on the HSCROL lines: there each copper list shows planes of its own, copied into at its build, so the scrolled bytes and BPLCON1's delay change together, at the vertical blank. Where there is fast memory the conversions write it, and each list shows only its own planes, copied into at its build: on the 68030 a conversion into chip memory costs more than the copies (MEASURED, `make test-input`'s tapes on the `a1200-030` setup, 2026-12-14) | decided (owner, 2026-12-13; fast memory, 2026-12-14) |

## Feasibility

**The original's load** is MEASURED in the [source inventory](source-inventory.md) ("CPU
budget", `make budget`).

- **The game is paced by main-loop passes, not by frames.** Its routines count passes, and a
  delay loop of `$9800` turns ends each pass. So its speed is whatever rate the CPU runs passes
  at. A translated port runs at the speed of its translated code, unless the runtime paces the
  passes (O6).
- **Busy share** (the CPU's cycles outside idle code, over the cycles ANTIC DMA leaves): NTSC
  alley 66.7% (p95 72.8%), rooms 73.9% (p95 78.7%). The title and attract mode are 100%: a
  polling loop whose passes time the attract mode.
- **Work instructions per frame** (game, VBI, DLI and OS code, idle code excluded): alley
  3,163, rooms 3,674, title 5,492. The most in any frame is 8,853.
- **Instruction mix:** 3.60 cycles per instruction; JSR and RTS are 13.3% of the instructions
  and 22% of the cycles.

**The checkpoint** (`make feasibility`, `tools/feasibility.py`, report in
`tmp/feasibility/report.txt`).

- **Method.** The game phase of every NTSC tape. Each guest instruction's executions (MEASURED,
  `make budget`'s profile, with its branches taken) are multiplied by the static 68000 cost of
  its lowering (DERIVED, `build/gen/cycles.csv`), the guest clock's leas and the pacing rows'
  hooks included (T16). On the one call a profile timed, the CONSOL poll, it was the A500's to
  a cycle (item 25).
- **Pacing.** O6 runs an NTSC frame's main code in each 50 Hz frame, so it is needed 50 times
  a second. The VBI and DLI code runs once per 50 Hz frame.
- **Left out:** idle code. O6 replaces the delay loops with the runtime's wait, and a wait loop
  spins until an interrupt either way.
- **The runtime.** Two forms:
  - the estimate: INFERRED unit costs (a runtime call 60 cycles, an interrupt delivered 400,
    display granules, a fixed 9,000 a frame for the display list, the copper, collisions, Paula
    and input) times MEASURED counts;
  - the measured runtime (`--runtime`): the runtime per field MEASURED by an A500 profile
    (`make profile`, [Amiga build](amiga-build.md), "Profiles"), with main code's runtime calls
    at their entries' MEASURED cost a call.
- **The CPU.** The load is the 68000 cycles needed per second over the A500's 7,093,790, which
  is 141,876 per 50 Hz frame. With at most four lores bitplanes, the display DMA takes no 68000
  cycles (AmigaXDev's amiga-hardware.md, "The Chip bus").
- **Bounds.** "Bus" rounds every 68000 instruction up to the Chip bus's 4-cycle grid, an upper
  bound. The p95 assumes each frame's work instructions cost the screen's mean, which is
  INFERRED.

**With the runtime estimate**, at the build of the 50 Hz step (O6):

| Screen | Frames | 68000 cycles per guest instruction | Main cycles per pass (budget at the pass rate) | Translated code alone | With the runtime (bus bound) | Runtime at half, double | p95 frame |
|---|---|---|---|---|---|---|---|
| alley | 10,718 | 26.8 | 3,049 (3,935) | 53.0% | 88.3% (89.7%) | 70.6%, 123.7% | 95.3% |
| rooms | 3,828 | 24.6 | 3,987 (4,772) | 58.2% | 89.9% (91.7%) | 74.1%, 121.6% | 99.3% |
| title, attract | 6,431 | 19.2 | 411 (512) | 70.4% | 83.5% (84.9%) | 76.9%, 96.6% | 84.0% |
| other (screen changes, bonus, love screen, Oops!) | 1,179 | 21.1 | — | 80.9% | 201.7% (205.2%) | 141.3%, 322.5% | 208.2% |
| pause | 1,523 | 25.8 | — | 1.5% | 15.2% | | |

**With the measured runtime** from `make profile`'s PAL A500 scenes and `RUNTIME=... make
feasibility`. The load and pass budget use the reference's main-code pass counts, including
the title's idle passes. The model prices keeps and PM stores by their measured entry names
and uses observed calls per pass for these entries in the alley, where checked stores can
take either path. It also uses observed calls per pass for the VCOUNT hook and wait setup.
The load is projected demand at the reference rate. It combines the saturated run's
average frame work with the estimated cost of running the reference's passes each field.
Skipped builds and missed VBIs change the amount of frame work measured by that run.
The field ledger records guest progress and publication timing. Video samples show
whether pixels changed. Full-frame acceptance requires the whole picture due for each
PAL field, with the reference's raster timing. [Alley plan](open-work.md)

| Screen | Runtime a field | Of it | Estimated load | Estimated pass capacity |
|---|---|---|---|---|
| title+120 | 102,036 | presenter 50,012, DLIs 23,366, collisions 7,889, delivery 4,417 | 164.2% | 29% |
| alley, play+60 | 118,841 | DLIs 49,725, presenter 40,145, collisions 15,817, clock 1,591 | 217.5% | 11% |
| alley, keys to pause | 124,559 | presenter 54,585, DLIs 46,758, collisions 12,244, clock 1,493 | 251.7% | 7% |
| alley, extended walk-in | 123,973 | DLIs 47,939, presenter 43,640, collisions 20,271, clock 1,589 | 227.6% | 8% |
| alley, extended first-bin approach | 126,230 | DLIs 49,550, presenter 44,789, collisions 19,775, clock 1,632 | 266.8% | 6% |

The 100-field title+120 windows ran 248 and 241 attract steps (2.48 and 2.41 a field
against the reference's 2.86). Both published 97 Copper lists and dropped no presentations.
They emitted one and five templates, respectively.

The current keys estimate leaves 846 cycles per pass for an estimated 12,348 at the
reference's 18.7 passes per field. The translated main path accounts
for 3,177 cycles per pass. Its two hottest stores
at `$6FA6` and `$6FAB` cost 174 and 162 static cycles on the emitted PM path, excluding runtime
bodies. The highest per-field costs are the presenter and DLIs. [Alley plan](open-work.md)

- **The translated code fits every screen but the screen changes.** Alone it takes 53.0% of
  the A500 in the alley, 58.2% in the rooms and 70.4% on the title. The heaviest alley and room frames come near
  the limit or past it (p95 95% and 99%, the most 116% and 113%); O6's wait counts from the
  guest clock, so lighter passes make the time back, up to one NTSC frame of lag (O10).
- The runtime consumes most of an A500 title or alley field. The presenter's cost on the title
  includes sprite row updates and Copper palette patches. The alley's largest costs are DLI
  evaluation and the presenter.
- **Screen changes** clear and redraw the screen and the character sets as fast as they can.
  123,000 of the runtime estimate's 171,000 cycles a frame are screen and character-set
  granules: the presenter's conversions, item 25's.
- **Owner decision: translator optimisations, in item 25.** The title's and the screen
  changes' shortfall is to be met by optimising the translator, not by HLE rows; the runtime's
  own cost is cut in the same item. Done in the translator: a call and return
  without T10's return-address compare, and CONSOL's reads and writes inlined (T8). O6 applies
  meanwhile: the passes run as fast as the A500 manages.

Two consequences of the 68000 shape the memory contract: a word access at an odd address
faults, so the x86 ports' byte-reversed guest RAM with native little-endian words cannot be
used unchanged for 6502 pointers at arbitrary zero-page addresses; and there is no scaled
index or 32-bit multiply, so the translator lowers through the 68000 form of every idiom.

### Measured alley cadence

MEASURED on the `261661a` runtime in deterministic FS-UAE on the PAL A500 setup. The
standard alley, keys and fence captures repeated their field ledgers from the previous
profiling session. The extended walk-in starts at play+60 with the stick held right.
The extended first-bin approach starts at X 48 on the ground, play+484 in this run,
with right held throughout.

| Capture | PAL fields | Guest passes | Fields without a VBI | Copper publications (late) | Projected load |
|---|---:|---:|---:|---:|---:|
| Play+60, stick right | 20 | 47 | 0 | 8 (8) | 196.6% |
| Play+1 to pause | 227 | 277 | 24 | 70 (69) | 222.7% |
| Extended walk-in | 400 | 336 | 63 | 120 (120) | 241.0% |
| Extended first-bin approach | 250 | 180 | 47 | 64 (63) | 249.8% |

The keys capture's first 50 fields completed five passes and published two lists. Its
longest completed build-to-publication interval was 1,879,552 cycles, about 265 ms
including preemption. The first 93 video samples of the extended walk-in were identical
despite 39 Copper publications in the 92 intervening fields. Across the walk-in capture
there were 52 changes between consecutive video samples. During the 250-field first-bin
approach the visible cat's silhouette changed 31 times, with four to eight changes in a
rolling second. These emulator measurements track activity in the recorded input.
Full-frame throughput still needs a field-by-field comparison against the expected
whole picture.

The presenter phase ledger repeats these field counts on the same build. Of the 63
walk-in fields without a VBI, 53 spent the entire field inside `presentBuild`, where
VERTB is masked. The first-bin approach spent 34 of its 47 missed-VBI fields entirely
inside that phase. The keys capture's longest stretch without a publication was its
first 23 fields. It spent 87.8% of those fields' elapsed cycles between conversion
entry and publication or return to the interrupted code, including preempting services.
[Profile method](amiga-build.md#profiles)

The long walk-in converted zero playfield slots. On its 120 recoloured builds
`buildSprites`, `buildCopper` and `placeDlis` averaged about 106,000, 66,300 and 13,900
inclusive cycles per call respectively. Those three calls already exceed a field's
budget. The DLI surface averaged 42,100 cycles per field across the capture. The keys
estimate prices a guest pass at 10,034 cycles, which at 18.7 passes per field exceeds
the full field budget before any frame work. [Alley plan](open-work.md)
[Profile method](amiga-build.md#profiles)

MEASURED with sprite patches allowed across empty size and HPOS segments, using the same
scenes and machine settings as the parent. The extended first-bin approach again started
at X 48 on the ground, at play+405 on this build.

| Capture | PAL fields | Guest passes | Fields without a VBI | Copper publications (late) |
|---|---:|---:|---:|---:|
| Play+60, stick right | 20 | 41 | 0 | 10 (9) |
| Play+1 to pause | 222 | 281 | 15 | 78 (73) |
| Extended walk-in | 400 | 460 | 13 | 144 (143) |
| Extended first-bin approach | 250 | 175 | 14 | 84 (83) |

The walk-in averaged 214,436 elapsed cycles from build entry to publication over 144
completed publications, with a maximum of 458,906. The parent averaged 303,243 over
120 publications with a maximum of 620,042. The new run served more VBIs and dropped
188 presentations and 644,669 guest cycles, against 179 presentations and 459,787
guest cycles on the parent. Fields spent entirely in the masked build without a VBI
fell from 53 to 5 in the walk-in and from 34 to 9 in the first-bin approach. The keys
capture's lowest rolling second had 10 passes and 5 publications, against 5 and 2 on
the parent. The longest keys stretch without a publication was still 23 fields.
`buildCopper` still averaged 37,765 and 53,103 inclusive cycles per recoloured build in
the current walk-in and first-bin approach. `patchCopper` averaged 28,049 and 29,761
cycles over 140 and 75 calls. The 4 and 9 full emissions averaged 174,688 and 175,570.
The short and first-bin runs completed fewer guest passes. Each capture's guest workload depends
on how far that build advanced in game time. [Sprite costs](runtime.md#the-presenter)
[Profile method](amiga-build.md#profiles)

### Automatic alley walk-in

The owner timed about 32 seconds on an A500 and one second on `a1200-fast`, from the
first alley picture to the cat reaching the middle. MEASURED on `3491abd` in deterministic
PAL FS-UAE, with the same executable and the stick centred. `tools/a500_walk_in.py`
counts physical fields from the first alley Copper list. The guest completes the walk at
X `$78` by clearing `$990F`. The sprite endpoint uses the active list's sprite 0 position.

| Setup | Fields to sprite endpoint | Fields to guest endpoint | Passes at guest endpoint |
|---|---:|---:|---:|
| A500 | 1,453 (29.06 s) | 1,460 (29.20 s) | 1,200 |
| A1200-fast | 80 (1.60 s) | 78 (1.56 s) | 1,200 |

The original under NTSC atari800 ran 1,200 alley passes from the first `play` marker to
`$64BB`, the store that ends the walk, over 56 reference frames. The displayed position
closely followed the guest on both Amiga setups. The A500 executed zero pacing spins in
the walk-in.

MEASURED over 50 A500 fields from 60 fields after the first alley list. The guest ran 82
passes, with 35 fields without a pass even though 49 fields serviced a VBI. Out of 142,101
cycles per field, the presenter took 53,965, DLI work 46,736 and collisions 17,564. The
translated main code got 4,289 cycles, or 3%. In a diagnostic build, `rt_vbi_present`
returned after sound on three of every four VBI counts once the current list had the
alley's 25 DLI requests. The walk-in completed after 889 fields (17.78 s) with 1,200
passes. The diagnostic repeats displayed lists and was built separately. The next changes
need to give guest code more time while meeting the full-picture deadline on each field.
[Profile method](amiga-build.md#profiles) [Alley plan](open-work.md)

#### Rebuilding an identical picture

MEASURED in the same 50-field automatic walk-in trace. Of the 35 fields without a new
pass, 24 executed zero user-mode instructions from the translated program. In 19 of those
24 fields the VBI still called `presentSwap` to admit a build. Its input comes from the
field that ended, and its build and publication can span later fields. The OS's VBI and
the DLIs can also affect that input independently of main code.

`compareLast` calls `placeDlis`, then checks display marks, PM bytes, PM registers and timed
writes. When its input comparison returns `kRecolour`, the presenter builds sprites and
updates the Copper list even if the change never reaches a visible row. The first branch
into `kRecolour` in the 21 completed changed builds was an HPOS or SIZE register mismatch
at the top (7), mismatch in their write count (5), changed PM bytes in the selected source
(6), or a PM dirty granule (2). One took the top-register or band difference branch. These
are the branches taken and some builds had several differences.

In that trace, `buildSprites` averaged 26,308 inclusive cycles per field and `patchCopper`
11,263. `rt_dli_run` averaged 27,070 inclusive cycles per field and `frameScan` 6,302.
These averages include fields where the calls did not run.

The trace has 22 Copper publications, including one whose build started before the
window. Of the 21 with both scanouts available for comparison, 20 were followed by
identical RGB pixels. A write in field N takes effect at the next Copper start in
field N+1. Compare the screenshots of those two fields, stored with trace fields N+1
and N+2. This comparison establishes when the output repeated. The full-picture gate
checks each scanout against the reference picture due in that field.
[Alley plan](open-work.md)

#### Reusing the picture after PM-only changes

MEASURED on the PAL A500 before and after the reuse check with
`tools/a500_walk_in.py`. From the first alley list to the sprite at centre took
1,453 and 1,114 fields (29.06 and 22.28 s). The guest completed the walk in 1,460
and 1,120 fields (29.20 and 22.40 s) and ran 1,200 passes on each build. The current
build repeated its timings without tracing.

Over the 50-field profile from first alley list+60, the parent and current build ran
82 and 101 guest passes and published 22 and zero lists. All 50 `presentBuild` calls
in the current capture kept the same picture. The calls took 119,120 and 50,380
inclusive cycles per call across 24 and 50 calls. Of the 50 checks on the current
build, 34 entered the PM-only comparison after preparing the sprite segments.
`spritesUnchanged` averaged 6,855 inclusive cycles a call, excluding that preparation.
The window ended with more guest passes and VBIs serviced, which changed the work in it.

| Capture | PAL fields | Guest passes | Copper publications (late) | Full emissions |
|---|---:|---:|---:|---:|
| Play+60, stick right | 20 → 20 | 41 → 44 | 10 (9) → 0 (0) | 0 → 0 |
| Keys to pause | 222 → 231 | 281 → 291 | 78 (73) → 15 (14) | 4 → 6 |
| Extended walk-in | 400 → 400 | 460 → 400 | 144 (143) → 67 (67) | 4 → 40 |
| Extended first-bin approach | 250 → 250 | 175 → 193 | 84 (83) → 58 (57) | 9 → 29 |

The extended walk-in missed VBI service in 13 and 57 fields. The first-bin approach
started at X 48 in both windows at play+405 and play+442. The moving windows differed
in guest progress, and their remaining changed pictures were more likely to emit a
full Copper list. `buildCopper` averaged 128,565 and 113,631
inclusive cycles per recoloured build in the two extended captures. The field and
pass budgets and full-frame gate still need closing. [Alley plan](open-work.md)

#### Retaining DLI records

MEASURED in deterministic PAL A500 FS-UAE against the picture-reuse build. Warm `$76E3`
replays are paired by DLI index and step count. `a500_profile.py compare` prices from the
load of the first step index before the cache call through completion of the descriptor.

| Capture | Paired replays | Cycles per replay, parent → current | Guest passes, parent → current |
|---|---:|---:|---:|
| Play+60, stick right | 466 | 725.3 → 630.5 | 44 → 49 |
| Keys to pause | 4,522 | 728.4 → 632.4 | 291 → 266 |
| Extended walk-in | 8,439 | 725.7 → 633.7 | 400 → 369 |
| Extended first-bin approach | 5,031 | 725.5 → 633.6 | 193 → 225 |

The walk-in and first-bin windows missed VBI service in 57 → 29 and 45 → 10 fields.
`placeDlis` averaged 19,839 → 16,417 cycles per recoloured build in the walk-in and
17,994 → 14,081 in the first-bin window. Unchanged placements averaged about 8,550 → 9,170.
The windows published 67 → 91 and 58 → 75 lists, with 67 → 91 and 57 → 74 late. Their
full emissions fell from 40 to 22 and from 29 to 6. These are mixes of different guest
progress and presenter work. The first-bin approach began at X 48 at play+442 and play+506.

The unprofiled automatic walk-in took 1,114 → 1,099 PAL fields (22.28 → 21.98 s) from the
first alley list to the sprite at centre. The guest completed the walk after 1,120 → 1,109
fields and ran 1,200 passes on both builds. [Alley plan](open-work.md)

#### Reusing collision rows

MEASURED on the deterministic PAL A500 with the same input scripts and capture anchors on
the DLI-reuse and collision-reuse builds. Each cycle figure is per call from
`a500_profile.py compare`. `collideFrame` includes the DLIs it evaluates. The VBI walk
and read walk columns price `walk` inside those callers.

| Capture (fields) | `collideFrame` | VBI walk | Read walk | HITCLR self cycles |
|---|---:|---:|---:|---:|
| Play+60, stick right (20) | 23,801 → 26,753 | 7,536 → 6,622 | 1,320 → 1,850 | 521 → 523 |
| Keys to pause (229 → 222) | 28,828 → 25,616 | 10,918 → 7,433 | 2,031 → 1,726 | 525 → 520 |
| Extended walk-in (400) | 36,191 → 35,700 | 14,902 → 15,576 | 2,781 → 2,487 | 521 → 522 |
| Extended first-bin approach (250) | 39,532 → 36,694 | 19,614 → 14,936 | 3,698 → 2,668 | 521 → 524 |

In the extended walk-in and first-bin profiles, `scanMarkedRows` ran 254 and 177 times,
at 2,214 and 2,186 cycles per page update. The common-row intersections were computed
39 and 34 times, across 1,060 and 548 walk calls. The timed overlap test uses the
objects' current bytes, positions and DMA. The full collision surface, including PM stores
and clock work charged to collision accesses, used 20,058 → 16,848 cycles per field on
the keys capture and 29,614 → 23,983 at the first bin.

The play+60, keys, extended walk-in and first-bin captures ran 49 → 35, 266 → 231,
369 → 523 and 225 → 215 guest passes. The first-bin capture began at X 48 at
play+506 and play+328. The extended walk-in handled 538 → 678 collision reads and
missed VBI service in 29 → 19 fields. The profile windows contain different amounts of
guest and presenter work as the simulation progresses at different rates.

The automatic walk-in with the stick centred took 1,099 → 998 fields (21.98 → 19.96 s)
from the first alley list to the sprite at centre. Guest completion took 1,109 → 1,003
fields, with 1,200 passes on each build. [Alley plan](open-work.md)

#### Making changed pictures cheaper

MEASURED in deterministic PAL A500 FS-UAE using `tools/a500_profile.sh title alley
alley-keys alley-walk-in alley-fence-long` and `a500_profile.py report` on the collision-reuse
build and the changed-picture build. The cycle costs include callees and exclude preempting
interrupts. Each window uses the same input and capture anchor on the two builds.

| Capture | `buildCopper` cycles per call | Copper patch cycles per call | Full emission cycles per call | Presenter deadlines missed |
|---|---:|---:|---:|---:|
| Play+60 (20 fields) | — | — | — | 2 → 0 |
| Keys to pause (222 → 218 fields) | 55,657 → 73,084 | 29,581 → 31,422 | 148,649 → 152,917 | 140 → 106 |
| Extended walk-in (400 fields) | 56,309 → 37,038 | 29,639 → 16,213 | 174,104 → 182,031 | 219 → 207 |
| First-bin approach (250 fields) | 60,192 → 52,626 | 29,902 → 27,666 | 175,834 → 187,578 | 198 → 207 |

In the extended walk-in and first-bin windows, the template match averaged 3,258 and
3,230 cycles. A palette pass averaged 33,255 and 33,261 cycles. The walk-in needed it
in 31 of 68 patches and the first-bin approach in 47 of 59. Sprite builds averaged
27,492 → 26,225 cycles on the walk-in and 27,139 → 28,552 at the first bin. The walk-in
changed 698 → 731 sprite rows and the first-bin window changed 582 on each build.
The windows ran 523 → 622 and 215 → 255 guest passes. The first-bin anchor was X 48 at
play+328 and play+297. The title ran 241 → 227 attract steps in 100 fields, with 97
publications and zero dropped presentations on both builds.

The longest VERTB-masked builds in the extended walk-in and first-bin windows went from
288,672 → 111,640 and 283,376 → 119,498 elapsed cycles. The keys startup still converted
272 slots and its longest conversion interval was about 2.98 million cycles including
preemption, roughly 21 PAL fields. The longest masked keys build fell from 992,876 to
821,012 cycles. The two rebuilt keys pictures still averaged roughly 341,000 cycles
each in DLI placement. The publication ledger counts source-field deadlines. The
alley gate still requires agreement with the expected full scanout in each field.

The unprofiled automatic walk-in took 998 → 1,075 fields (19.96 → 21.50 s) to reach
visible centre. Guest completion took 1,003 → 1,078 fields with 1,200 passes in each run.
[Alley plan](open-work.md) [Profile method](amiga-build.md#profiles)

#### Reducing the cost of guest passes

MEASURED in deterministic PAL A500 FS-UAE using `tools/a500_profile.sh title alley
alley-keys alley-walk-in alley-fence-long`. The keys window ran 218 fields on both builds.
`a500_profile.py compare` prices entry bodies from main code and excludes the shared
collision walk and DLI evaluation.

| Entry, keys to pause | Calls per completed pass, parent → current | Cycles per call, parent → current |
|---|---:|---:|
| Alley VCOUNT hook | 1.00 → 1.01 | 1,760 → 1,351 |
| Wait setup | 0.13 → 0.15 | 6,857 → 6,427 |
| Keeps | 1.98 → 1.88 | 976 → 902 |
| PM stores | 1.36 → 1.28 | 1,448 → 1,116 |
| RANDOM | 0.34 → 0.30 | 1,479 → 1,320 |
| HPOSP0 | 0.10 → 0.10 | 1,789 → 1,434 |
| HPOSP1 | 0.10 → 0.10 | 1,755 → 1,420 |
| P0PL | 0.66 → 0.60 | 2,018 → 1,719 |
| P1PL | 0.66 → 0.60 | 1,994 → 1,779 |
| HITCLR | 0.33 → 0.30 | 1,660 → 1,395 |

In the same capture, the matched 20-turn misses of VCOUNT `$41` cost 1,454.4 → 1,046.2
cycles in `rt_clock_alley`. At the first bin, both profiles reached `$66BA` twice at 262
cycles a call. The clock differential compares its calls and the clock at entry against
the translated loop. The generated cost rows agree byte for byte. The observed main code
used 3,548 → 3,432 cycles per completed pass on keys. Its paths and the mix of runtime
calls differ with progression. The reference-weighted static estimate is 3,177 cycles
per pass, led by the patched stores at `$6FA6` and `$6FAB` and the reads that feed them.
With the keys profiles, `make feasibility` prices a pass including runtime calls at
11,118 → 9,768 cycles and projects 236.3% → 217.6% of the A500's budget.

| Capture | Guest passes, parent → current | Presenter deadlines missed, parent → current |
|---|---:|---:|
| Play+60 (20 fields) | 58 → 32 | 0 → 5 |
| Keys to pause (218 fields) | 239 → 304 | 106 → 115 |
| Extended walk-in (400 fields) | 622 → 507 | 207 → 270 |
| First-bin approach (250 fields) | 255 → 360 | 207 → 203 |

The first-bin runs reached X 48 at play+297 and play+393. The title ran 227 → 243 attract
steps over 100 fields. The unprofiled automatic walk-in reached visible centre after
1,075 → 996 fields (21.50 → 19.92 s). Guest completion took 1,078 → 1,003 fields with
1,200 passes on both builds. [Alley plan](open-work.md) [Profile method](amiga-build.md#profiles)

#### Pricing the original alley workload

MEASURED in deterministic PAL A500 FS-UAE with `tools/a500_profile.sh` and
`tools/a500_walk_in.py`. The DLI evaluator now returns as soon as its next DLI
lies beyond the requested beam position. This avoids swapping in the kept bytes
and trying batched replay before a DLI can start. The automatic walk-in reached
visible centre in 996 → 839 fields (19.92 → 16.78 s), with 1,200 guest passes
to complete the walk on both builds. The original takes about 56 frames.

| Profile | Passes, parent → current | Missed presenter deadlines, parent → current |
|---|---:|---:|
| Alley, 20 fields | 32 → 31 | 5 → 10 |
| Extended walk-in, 400 fields | 507 → 660 | 270 → 265 |
| Keys to pause, 218 → 224 fields | 304 → 366 | 115 → 111 |
| First-bin approach, 250 fields | 360 → 322 | 203 → 210 |

The title ran 243 → 252 attract steps in 100 fields. The keys-based
`make feasibility` estimate fell from 9,768 to 8,985 cycles per pass on the
all-tape mix. Pacing, replay and publication vary across the live runs.

DERIVED by `tools/alley_scanout.py budget` using the original's centred walk
through play+70 and the A500's extended walk-in profile for steady prices.
The reference has 1,516 passes and 12 unchanged, 57 changed and one startup
field. The model prices a pass at 7,971 cycles and charges 65,864 shared cycles
per field before picture work. Completed presenter calls took a mean of 53,593
cycles for unchanged pictures and 151,449 for changed pictures, excluding
nested interrupts. Startup samples peaked at 174,154 cycles for one full Copper
emission and 2,619,512 for one conversion. The most occupied field during startup
left no measured main-code time. At the original's workload all 70 fields
exceed the A500 budget. With the keys and bin workload and their corresponding
A500 prices, 201 of 204 and all 170 fields exceed the budget.

The full scanout comparison gave zero complete, current pictures in 70
automatic walk-in fields, 204 keys fields and 170 fixed first-bin fields. All
three captures matched the play checkpoint and input schedule. Their per-field
checkpoints and pixels then differed from the NTSC reference. The Copper latches
agreed with the traced publications in every sampled field. The worst rolling
second had zero current pictures in each scene.

[Profile method](amiga-build.md#profiles) [Alley plan](open-work.md)
