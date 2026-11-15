#!/bin/bash
# Sourced by run.sh, debug.sh and diag_run.sh after env.sh and $FSUAE_COMMON: the machine and the
# boot volumes (docs/amiga-build.md).
#
# The machine is AmigaXDev's a500 setup unless AMIGA_SETUP names another: an OCS A500 with a
# 7 MHz 68000, 512 KB Chip and 512 KB slow RAM (owner decision O5), on Kickstart 3.1 for the
# directory drives.
#
# dh1 holds the program and the user's disk, AlleyCat.atr: the pinned ATR from ref/, checked
# against manifest/originals.sha256, unless ALLEYCAT_ATR names another file (the controls) or
# is "none" (no disk).
#
# dh0 boots: its startup-sequence enters dh1, runs the program with its output in dh1/out.txt
# and ALLEYCAT_ARGS as its arguments, and writes its return code to dh1/quit.txt; after a
# nonzero code it types the output in the shell's window, so that a stop or a refusal shows.
# `cd dh1:` and the bare name stay on separate lines: the gdb stub's trigger matches the name
# the shell runs. FAILAT 21 lets the script reach the echo after a failure.
AMIGA_SETUP="${AMIGA_SETUP:-a500}"
EXE="${ALLEYCAT_EXE:-out/AlleyCat}"
ATR_NAME="$(awk '{print $2}' ../manifest/originals.sha256)"
ATR="${ALLEYCAT_ATR:-../ref/$ATR_NAME}"
if [ -z "${ALLEYCAT_ATR:-}" ]; then
	[ -f "$ATR" ] || { echo "not found: $ATR (make fetch)"; exit 1; }
	[ "$(shasum -a 256 "$ATR" | cut -d' ' -f1)" = "$(awk '{print $1}' ../manifest/originals.sha256)" ] ||
		{ echo "$ATR does not match manifest/originals.sha256"; exit 1; }
fi
RUN="$FSUAE_RUN"
DH0="$RUN/dh0"
DH1="$RUN/dh1"
[ -f "$EXE" ] || { echo "not found: $EXE (build first: make)"; exit 1; }
# The emulator and the Kickstart against their pins (manifest/amiga.tsv).
bash ../tools/amiga_pins.sh run || exit 1
mkdir -p "$DH0/s" "$DH1" "$RUN/state"
printf 'failat 21\ncd dh1:\nAlleyCat >out.txt %s\nset code $RC\necho >quit.txt "rc $code"\nif $code gt 0 val\ntype out.txt\nendif\n' \
	"${ALLEYCAT_ARGS:-}" > "$DH0/s/startup-sequence"
rm -f "$DH1/quit.txt" "$DH1/out.txt" "$DH1/AlleyCat.atr"
cp -f "$EXE" "$DH1/AlleyCat"
[ "$ATR" = none ] || cp -f "$ATR" "$DH1/AlleyCat.atr"
# Always start from a clean state: a state saved while a debug run had the CPU halted makes any
# build look frozen.
rm -f "$RUN"/state/*.uss
