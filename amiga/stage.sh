#!/bin/bash
# Sourced by run.sh, debug.sh and diag_run.sh after env.sh and $FSUAE_COMMON: the machine and the
# boot volumes (docs/amiga-build.md).
#
# The machine is AmigaXDev's a500 setup unless AMIGA_SETUP names another: an OCS A500 with a
# 7 MHz 68000, 512 KB Chip and 512 KB slow RAM (owner decision O5), on Kickstart 3.1 for the
# directory drives.
#
# dh0 boots: its startup-sequence enters dh1, runs the program and writes its return code to
# dh1/quit.txt. `cd dh1:` and the bare name stay on separate lines: the gdb stub's trigger
# matches the name the shell runs. FAILAT 21 lets the script reach the echo after a failure.
AMIGA_SETUP="${AMIGA_SETUP:-a500}"
EXE="${ALLEYCAT_EXE:-out/AlleyCat}"
RUN="$FSUAE_RUN"
DH0="$RUN/dh0"
DH1="$RUN/dh1"
[ -f "$EXE" ] || { echo "not found: $EXE (build first: make)"; exit 1; }
# The emulator and the Kickstart against their pins (manifest/amiga.tsv).
bash ../tools/amiga_pins.sh run || exit 1
mkdir -p "$DH0/s" "$DH1" "$RUN/state"
printf 'failat 21\ncd dh1:\nAlleyCat\necho >quit.txt "rc $RC"\n' > "$DH0/s/startup-sequence"
rm -f "$DH1/quit.txt"
cp -f "$EXE" "$DH1/AlleyCat"
# Always start from a clean state: a state saved while a debug run had the CPU halted makes any
# build look frozen.
rm -f "$RUN"/state/*.uss
