# Checks: what to run, and when

`AGENTS.md`, "Validation scope", sets the rule: run the checks of what changed, and its consumers.
This doc maps each changed file to its checks and gives what each check costs, so that each commit
runs the fewest checks that cover it, and each check once.

## The selection

| Changed | Run |
|---|---|
| `src/runtime/present.cpp`, `runtime.h`, `palette.h` | `make test-present`, `make test-collide` (it builds `present.cpp`), `make test-amiga` |
| `src/runtime/present_text.s` | `make test-present` (its mode 6/7 row differential), `make test-amiga` |
| `src/runtime/collide.cpp` | `make test-collide`, `make test-amiga` |
| `src/runtime/entries.s` | `make test-present` (its 68000 tests of `dli_record`, `rt_dli_replay`, `rt_dli_run`, `rt_dli_table`, the colour entries, `rt_keep` and `rt_pm_store`), `make test-collide`, `make test-pace` (its rows, the clock's entries and the interrupt entries `rt_level3` and `rt_level12`), `make test-sound` (the AUDC entries), `make test-amiga` (the entries' and `rt_ind_r8`'s checks) |
| `src/runtime/keep.cpp`, `accesses.cpp` | `make test-present` (`tests/keep_diff.py`, `tests/access_log_diff.py`), `make test-amiga` |
| `src/runtime/dlieval.cpp`, `dlicode.cpp`, `dlicode.h` | `make test-present` (its 68000 tests hold `dlieval.cpp`'s layouts and build `dlicode.cpp`), `make test-amiga`; for the table records, the `DLI_TABLE_CHECK` build and its plant on the `a1200-030` setup ([runtime](runtime.md), "The tables") |
| `src/runtime/vbi.cpp` | `make test-os`, `make test-amiga`, `make test-input` (the keyboard and the attract colours) |
| `src/runtime/clock.cpp`, `translator/hle.py`'s pacing rows | `make test-pace`, `make test-amiga`, `make test-input` (the pacing) |
| `src/runtime/sound.cpp` | `make test-sound`, `make test-amiga` |
| `src/runtime/chips.cpp`, `os.cpp`, `atr.cpp`, `labels.cpp`, `src/platform/amiga/` | `make test-amiga`; `make test-input` for the input (`Input.cpp`, the chip reads of PORTA, TRIG0, CONSOL and the keyboard) |
| any of `src/runtime/`, `src/platform/amiga/`, or the program (`translator/`, `annotations/`) | also `make test-route`: it moves the game's course, which the steered route follows ([runtime](runtime.md), "Route") |
| `tools/a500_steer.py` | `make test-route` |
| `tools/a500_tape.py` | `make test-input`, `make test-route`, and `make test-amiga`'s tape runs (`amiga_play.sh`, `amiga_alley.sh`) |
| `tools/a500_profile.py`, `tools/a500_profile.sh`, `tools/feasibility.py`, `tools/alley_scanout.py` | `python3 tests/alley_profile_check.py` and the affected profile scenes or feasibility controls |
| `refrun --frames`'s alley checkpoint | Capture and check the three scanout references against live A500 profiles ([Amiga build](amiga-build.md#profiles)) |
| `tools/a500_walk_in.py` | the automatic walk-in on `a500` and `a1200-fast`, with the A500's optional trace if changed ([Amiga build](amiga-build.md#profiles)) |
| `src/platform/amiga/main.cpp`'s Workbench start or arguments | also `make test-release-installer` (its `icon` modes) |
| `whdload/`, `tools/whdload_patches.py` | `make test-whdload`, `make release-check` |
| `release/`, `tools/package_release.py`, `tools/check_release.py` | `make release-check` on a fresh archive; `make test-release-installer` for `release/Install` |
| `translator/dlitable.py`, `tests/dli_gen.py` | `make test-present` (`tests/dli_table_diff.py`, and the generated DLIs of `tests/present_diff.py` and `tests/dli_timing.py`), and the program's checks below |
| `translator/`, `annotations/`, when every file `make gen` writes to `build/gen/` comes out the same | `make gen-check`; `make test-m68k` for a lowering change (its corpora do not go through the program) |
| `translator/`, `annotations/`, when the program changes | `make gen-check`, `make test-m68k` (lowering changes), `make test-blocks`, `make test-host`, `make test-stress`, `make test-amiga`, `make test-input` |
| `tests/m68k_host.py`'s delivery, monitor or stress run | `make test-host`, `make test-stress` |
| a test or a check script alone | that check |
| docs alone | none: read the diff against the code and the reports it cites |

Whether the program changed: keep a copy of `build/gen/` from before the change and compare it
with `cmp` after `make gen`. The generated code is what the host, block and stress runs test;
the same program is the same result.

`make test-amiga` builds the Amiga executable itself (`make gen` and the build): it replaces
`make amiga`, which is for a build without the checks. `make profile` and `make feasibility`
measure; they verify nothing, and run only for a performance figure (below).

## Once a commit

- While developing, run the narrowest command that tests the change: one state of
  `tests/present_diff.py`, one tape, one plant (`--plant NAME --expect-fail`). A check script
  names its commands in its header.
- Run the selected checks once, on the tree as it will be committed. A check that passed stands
  while its inputs are unchanged: a reworded message, a docs edit, or a change to another
  file's checks does not rerun it. After a fix, rerun only the checks of what the fix changed.
- Independent checks run at the same time: each writes its own `tmp/` directory and
  `build/` library. `make test-input`'s four runs take gdb ports 400 above the FS-UAE helpers'
  default (`INPUT_PORT`), clear of the other checks' port, and `make test-route`'s run the
  next one, 404 above (`ROUTE_PORT`). `make test-amiga` and `make profile` share the A500 setup and the
  executable: run them one after the other.
- A new plant runs alone first, to show that it fails; then with its suite.

## Performance figures

A figure needs matched profiles (`AGENTS.md`, "Rules"): `make profile` (both scenes, 14 seconds)
once on the build before and once after, and the report's per-call figures. `make feasibility`
with `RUNTIME=...` (seconds) only for a load or pass-rate figure. A change that claims no figure
runs no profile.

## Costs

Wall time on the development machine (18 cores), with the reference runs already in `tmp/`.

| Check | Time | What takes it |
|---|---|---|
| `make test-present` | 5.5 min (two references built, `make test-collide` alongside) | the frames and DLI timing of 9 references in parallel, random-438's 152,444 DLIs the longest; 69 presenter and timing plants, 90 plants of the 68000 tests, the keeps on every run and their 13 plants, the access log's resolution and its 14, the table handlers' tables against their generated code and their 6, `rt_dli_table` and its 24, the bands' cache and its 18, the Copper template and its 15, as 14 jobs |
| `make test-collide` | 1.7 min | 7 tapes' collision reads in parallel; 16 plants |
| `make test-sound` | 7 min | the dividers, the volume-only streams, every tape's 11,066 POKEY states and the sweep's 40,128, in parallel chunks; 37 plants; the AUDC entries on the host 68000 core and their 9 plants |
| `make test-host` | 2 min | 7 tapes' lockstep, in parallel |
| `make test-stress` | 3 min | random-121's stress runs, seeds 1 and 2 (192,742 NMIs moved each) |
| `make test-pace` | 2.4 min | |
| `make test-os` | 36 s | |
| `make test-amiga` | 1.7 min | the build, the launch and quit runs, the title on the `a1200-060` setup (its control waits out a 40 s freeze), the boot to the title in warp, their controls, the joystick tape into the alley on the `a1200-030` setup, and the alley's frame against atari800's there |
| `make test-input` | 2.2 min | four tapes on the a1200-030 setup at once, in deterministic mode and warp (the keys tape's 1,624 vertical blanks the longest), and the reference's keys tape with the budget |
| `make test-route` | 4.5 min | one steered run on the a1200-030 setup, in FS-UAE's deterministic mode and warp, through game over and back to the title |
| `make test-whdload` | 35 s | three WHDLoad runs on the a1200-030 setup and one on the a1200-060 setup, in warp |
| `make test-release-installer` | 1.5 min | eight Installer runs and two Workbench starts (70 s), then four plants (19 s), one at a time, in warp |
| `make release-check` | 5 s | |
| `make profile` | 14 s | the title and alley scenes in warp |

A plant stops at the first check that finds it, and a random-case test at its first failing
case under a plant: a plant shows that its check can fail, once.
