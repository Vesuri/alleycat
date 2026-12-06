# The WHDLoad slave, cross-assembled on the host with vasm (docs/release.md). After Secret
# Weapons of the Luftwaffe's whdload/Makefile at e664ec2 (docs/donor-changes.md).
#
#   make -C whdload             ../build/whdload/AlleyCat.slave, the release slave
#   make -C whdload test        QuitTest.slave: the game quits at its 1500th vertical blank
#   make -C whdload memfree     MemFree.slave: QuitTest's, and data/memfree after the return
WHDLOAD ?= $(HOME)/.local/share/amiga/WHDLoad
NDK ?= $(HOME)/.local/opt/m68k-amiga-elf/sys-include
VASM ?= $(HOME)/.local/vasmm68k_mot
OUT := ../build/whdload

.PHONY: all test memfree FORCE
all: $(OUT)/AlleyCat.slave
test: $(OUT)/QuitTest.slave
memfree: $(OUT)/MemFree.slave
$(OUT)/QuitTest.slave: VASMFLAGS += -DQUITAFTER=1
$(OUT)/MemFree.slave: VASMFLAGS += -DQUITAFTER=1 -DMEMFREE=\$$100

# The patch list's offsets come from the executable (tools/whdload_patches.py), so the slaves are
# built after it: make amiga first.
# Reassembled on every invocation: SDK includes and options must never leave a diagnostic
# slave in a release package.
$(OUT)/AlleyCat.slave $(OUT)/QuitTest.slave $(OUT)/MemFree.slave: AlleyCatSlave.s FORCE
	@mkdir -p $(OUT)/include/lvo
	@for lib in dos exec graphics expansion; do ln -sf "$(NDK)/lvo/$${lib}_lib.i" "$(OUT)/include/lvo/$$lib.i"; done
	python3 ../tools/whdload_patches.py ../amiga/out/AlleyCat $(OUT)/include/patches.i
	$(VASM) -m68020 -pic -x -devpac -Fhunkexe -nosym -quiet $(VASMFLAGS) -I$(OUT)/include \
		-I"$(WHDLOAD)/Include" -I"$(WHDLOAD)/Src/sources" -I"$(NDK)" -o $@ $<
