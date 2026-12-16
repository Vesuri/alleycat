# Alley Cat: Atari 8-bit 6502 -> Amiga 500 68000 static translation.
ATR_NAME := Alley_Cat_1983_Synapse_Software_US_k_file.atr
ATR      := ref/$(ATR_NAME)
ATR_URL  := https://archive.org/download/a8b_Alley_Cat_1983_Synapse_Software_US_k_file/$(ATR_NAME)

REFRUN   := build/atari800/refrun
REF_BOOT_STATES := loading-screen,game-entry,title,play

.PHONY: all fetch inspect atari800 ref-boot ref-tapes test-ref test-image survey budget feasibility map \
        static-map-check oracle test-oracle test-6502 test-m68k-core \
        contracts gen gen-check test-m68k test-blocks test-host test-stress test-os test-pace test-present test-collide amiga \
        test-amiga test-input test-route test-sound profile whdload release release-check test-whdload test-release-installer

all: inspect

# Download the original once into ignored ref/; inspect verifies the pinned hash.
fetch: $(ATR)
$(ATR):
	mkdir -p ref
	curl -fsSL -o "$@.part" "$(ATR_URL)"
	mv "$@.part" "$@"

inspect: $(ATR)
	python3 tools/inspect_atr.py "$(ATR)"

# The patched atari800 (libatari800) and its driver, refrun (docs/reference-loop.md).
atari800: $(REFRUN)
$(REFRUN): tools/atari800/build.sh tools/atari800/refrun.c tools/atari800/survey.c tools/atari800/survey.h tools/atari800/budget.c tools/atari800/budget.h tools/atari800/patches/ORDER \
           $(wildcard tools/atari800/patches/*.patch) manifest/tools.tsv
	bash tools/atari800/build.sh

# Boot to the first playable screen; dumps in tmp/ref/boot/<state>/.
ref-boot: $(REFRUN) $(ATR)
	bash tools/atari800/ref_run.sh tmp/ref/boot $(REF_BOOT_STATES) reference/input/boot.txt

# Every reference tape of reference/tapes.txt; dumps in tmp/ref/tapes/<tape>/<state>/.
ref-tapes: $(REFRUN) $(ATR)
	bash tools/atari800/ref_tapes.sh tmp/ref/tapes

# The reference loop's acceptance checks: reproducibility, input control, unknown state, PAL,
# every tape.
test-ref: $(REFRUN) $(ATR)
	bash tools/atari800/test_refrun.sh

# Prove the runtime image: the loader and the $0400 mover applied to the ATR without atari800,
# against the reference dumps at $0400 and $932D (docs/runtime-image.md).
test-image: $(REFRUN) $(ATR)
	bash tools/test_image.sh

# The external-surface survey over every tape, its owner check against reference/surface.tsv,
# and its controls; the report in tmp/survey/report.txt (docs/external-surface.md).
survey: $(REFRUN) $(ATR)
	bash tools/survey.sh

# The CPU budget over every tape in NTSC and PAL, its self-checks and controls; the report in
# tmp/budget/report.txt (docs/source-inventory.md).
budget: $(REFRUN) $(ATR)
	bash tools/budget.sh

# The static and live map: recursive descent over the boot and game images from annotations/,
# against the survey of every tape in NTSC and PAL (docs/static-map.md). map rewrites the
# generated annotations; static-map-check checks them and runs its controls.
map: $(REFRUN) $(ATR)
	bash tools/map.sh write

static-map-check: $(REFRUN) $(ATR)
	bash tools/map.sh check

# The host 6502 oracle: atari800's cpu.c from the reference's tree as liba8cpu, with the
# perfect6502 differential and the Klaus Dormann runner (docs/cpu-oracle.md). test-oracle runs
# the cross-check and its controls; reports in tmp/oracle/.
ORACLE := build/oracle/cross
oracle: $(ORACLE)
$(ORACLE): $(REFRUN) tools/oracle/build.sh $(wildcard tools/oracle/*.c tools/oracle/*.h) \
           manifest/oracle.tsv
	bash tools/oracle/build.sh

test-oracle: $(ORACLE)
	bash tools/oracle/check.sh

# The 6502 semantics differential: translator/ir.py, sem.py and interp.py against the host 6502
# core, instruction by instruction and on short blocks of the images, with sabotage plants
# (docs/cpu-oracle.md); reports in tmp/6502/.
test-6502: $(ORACLE) $(ATR)
	bash tools/test_6502.sh

# The host 68000 core: Unicorn's M68000 model with the 68000's odd-address, instruction and
# exception checks, proved by its controls and plants (docs/m68k-core.md); work files in
# tmp/m68k-core/.
test-m68k-core:
	python3 tests/m68k_core_check.py --tmp tmp/m68k-core

# The measurements behind the translator contracts (docs/translator-design.md): stack depth,
# flag liveness, decimal mode, addressing, the handlers' footprint; on the map's runs, which it
# makes if they are missing. Report in tmp/contracts/.
contracts: $(REFRUN) $(ATR)
	bash tools/contracts.sh

# The feasibility checkpoint: make budget's profiles weighed by build/gen/cycles.csv, with the
# runtime estimate and the guest clock's cost (T16); the report in tmp/feasibility/report.txt
# (docs/design.md, "Feasibility").
feasibility: $(REFRUN) $(ATR)
	bash tools/feasibility.sh

# The translator (docs/translator-design.md): gen writes build/gen/ and prints the HLE table,
# the audit and the coverage; gen-check holds G1 and G2; test-m68k runs the lowering against the
# host 6502 core, test-blocks the generated program; each with its sabotage plants. On the
# map's runs, which they make if they are missing. Reports in tmp/translate/.
gen: $(REFRUN) $(ATR)
	bash tools/translate.sh gen

gen-check: $(REFRUN) $(ATR)
	bash tools/translate.sh gen-check

test-m68k: $(REFRUN) $(ATR) $(ORACLE)
	bash tools/translate.sh test-m68k

test-blocks: $(REFRUN) $(ATR) $(ORACLE)
	bash tools/translate.sh test-blocks

# The generated program on the host 68000 core in lockstep with the reference: every tape with
# refrun --trace host, then tests/m68k_host.py on each (the OS ROM on the host 6502 core as the
# runtime stub, the NMIs and IRQs at the reference's points, the chip reads replayed), then the
# host plants; on the map's runs, which it makes if they are missing. Work in tmp/host/.
test-host: $(REFRUN) $(ATR) $(ORACLE)
	bash tools/host.sh

# The stress run (docs/translator-design.md T13): every tape as test-host runs it, with each NMI
# in translated code moved to a drawn 68000 instruction boundary before the next cut, under the
# host monitor, seeds 1 and 2, and the stress-temps control. Work in tmp/stress/.
test-stress: $(REFRUN) $(ATR) $(ORACLE)
	bash tools/host.sh --stress

# The runtime's OS VBI services (src/runtime/vbi.cpp, built for the host) against AltirraOS's ROM
# on the host 6502 core, over cases derived from every tape's named states, with their plants
# (docs/runtime.md, "The VBI"). Work in tmp/os/.
test-os: $(REFRUN) $(ATR) $(ORACLE)
	bash tools/os_check.sh

# The pacing rows and the guest clock (docs/runtime.md, "Pacing"): src/runtime/clock.cpp built
# for the host; each row on the host 68000 core against the translated loop it replaces, from the
# boot tape's play state; the clock's functions against their definitions; with their plants.
# Work in tmp/pace/.
test-pace: $(REFRUN) $(ATR)
	bash tools/pace_check.sh

# The presenter's host model against atari800's frames (docs/runtime.md, "The presenter").
test-present: $(REFRUN) $(ATR)
	bash tools/present_check.sh

# The collision model's host build against atari800's collision reads (docs/runtime.md,
# "Collisions").
test-collide: $(REFRUN) $(ATR)
	bash tools/collide_check.sh

# The Amiga build (docs/amiga-build.md): amiga/out/AlleyCat, the runtime (docs/runtime.md)
# linked with make gen's program and the link audit. test-amiga checks the audit, the
# runtime's chip tables and rt_ind_r8 (tests/ind_read_diff.py) against their plants, builds,
# then on the A500 setup: the launch checks
# (a disk that is not the pinned ATR is refused with code 20; a plant returning 5, a truncated
# executable, the quit from the VBI) and the boot check (the translated boot reaches $932D with
# the reference's RAM, then RTCLOK advances once per vertical blank, with its controls). Work in tmp/link-audit/, tmp/amiga-quit/ and tmp/amiga-boot/.
amiga: $(REFRUN) $(ATR)
	bash tools/translate.sh gen
	cd amiga && . ./env.sh && $(MAKE)

# The A500's cycles by surface (main code, the DLIs, the collisions, the presenter, the OS VBI,
# ...) in named scenes, by FS-UAE instruction profiles of the current build (tools/a500_profile.sh,
# docs/amiga-build.md "Profiles"); reports and reductions in tmp/profile/.
profile: amiga
	bash tools/a500_profile.sh $(PROFILE_SCENES)

# POKEY on Paula: the dividers, the sweep and every tape's POKEY stream against atari800's own
# sound engine, and the plants (tools/sound_check.sh, docs/runtime.md "The sound").
test-sound: $(REFRUN) $(ATR)
	bash tools/sound_check.sh

test-amiga: $(REFRUN) $(ATR)
	bash tools/link_audit_check.sh
	python3 tools/runtime_entries_check.py
	! python3 tools/runtime_entries_check.py --plant > /dev/null
	! python3 tools/runtime_entries_check.py --plant-latch > /dev/null
	! python3 tools/runtime_entries_check.py --plant-timed > /dev/null
	! python3 tools/runtime_entries_check.py --plant-inline > /dev/null
	python3 tests/ind_read_diff.py --tmp tmp
	for p in font-top font-base unbiased no-chip no-stop; do \
		python3 tests/ind_read_diff.py --tmp tmp --plant $$p --expect-fail > /dev/null || exit 1; done
	bash tools/translate.sh gen
	cd amiga && . ./env.sh && $(MAKE)
	bash tools/amiga_quit.sh
	bash tools/amiga_boot.sh
	bash tools/amiga_play.sh
	bash tools/amiga_alley.sh

# The input tapes on the a1200-030 setup with their controls, and the alley's pacing against the
# reference's on the keys tape, with its plant (tools/amiga_input.sh, docs/runtime.md "Input").
test-input: $(REFRUN) $(ATR)
	bash tools/translate.sh gen
	cd amiga && . ./env.sh && $(MAKE)
	bash tools/amiga_input.sh
	! python3 tools/amiga_input_check.py tmp/amiga-input/ref/keys/budget.txt tmp/amiga-input/keys/tape.txt --plant > /dev/null

# The game's route on the a1200-030 setup: steered by tools/a500_steer.py into a room, Oops!, a
# life lost, game over and the title again, to the quit, with the speed and the pacing and their plants
# (tools/amiga_route.sh, tools/amiga_route_check.py, docs/runtime.md "Route").
test-route: $(ATR)
	bash tools/translate.sh gen
	cd amiga && . ./env.sh && $(MAKE)
	bash tools/amiga_route.sh
	! python3 tools/amiga_route_check.py tmp/amiga-route --plant state > /dev/null
	! python3 tools/amiga_route_check.py tmp/amiga-route --plant dropped > /dev/null

# The release (docs/release.md): the slaves into build/whdload/, the archive and its audit, the
# game under WHDLoad, and the installer under Installer 43 with the installed icon's start.
whdload:
	$(MAKE) -C whdload all test memfree

release-check:
	. amiga/env.sh && python3 tools/check_release.py
	. amiga/env.sh && python3 tools/check_release.py --plant

test-whdload: amiga whdload
	python3 tools/test_whdload.py quit mmu noatr badatr
	! python3 tools/test_whdload.py mmu --plant > /dev/null

test-release-installer: amiga whdload
	python3 tools/test_release_installer.py
	python3 tools/test_release_installer.py --sabotage

# From a clean tree only: a clean build, the slave, dist/AlleyCat-$(VERSION).lha and its audit.
release: $(REFRUN) $(ATR)
	@git diff --quiet HEAD && test -z "$$(git status --porcelain --untracked-files=no)" || \
		{ echo "release needs a clean tree: commit first"; exit 1; }
	bash tools/translate.sh gen
	cd amiga && . ./env.sh && $(MAKE) clean && $(MAKE)
	$(MAKE) whdload
	. amiga/env.sh && python3 tools/package_release.py
	$(MAKE) release-check
