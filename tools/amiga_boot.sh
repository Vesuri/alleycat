#!/bin/bash
# make test-amiga's boot and presenter checks (docs/runtime.md): on the A500 setup, the translated
# boot runs from the boot record's entry to the game's, and the guest memory equals the
# reference's there; the presenter shows the loading screen and the title as atari800 does.
#  1. The reference: refrun to the states boot-loader, game-entry, present-loading and
#     present-title, NTSC, with the io and irq traces and frames 1313-1360.
#  2. The Amiga: amiga/diag_run.sh with amiga/boot.gdb, which dumps the guest memory and records
#     the registers at both states (the first execution of $0706 and of $932D), and dumps the
#     presenter's copper list, planes and sprite blocks on the loading screen and the title, with
#     a one-field FS-UAE profile after the title's (its screenshot: the real video).
#  3. tools/amiga_boot_check.py: both states recorded, RAM equal outside the named OS ranges,
#     A, X, Y, S, D and I equal; from game-entry to the next stop, RTCLOK advanced once per
#     vertical blank; the report (dh1/out.txt) shows RANDOM read on the guest clock.
#  4. tools/amiga_present_check.py: the two frames, decoded from the copper list, the bitplanes
#     and the sprites, against atari800's, and the title's against the real video.
#  5. Controls: each sabotage of the Amiga side fails its check.
# usage: amiga_boot.sh [OUTDIR]   (default tmp/amiga-boot, inside the repository; the probe's
# deadline is BOOT_SECONDS, 120)
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
t="${1:-$root/tmp/amiga-boot}"
rm -rf "$t"
mkdir -p "$t/amiga"
t="$(cd "$t" && pwd)"
case "$t" in
"$root"/*) rel="../${t#$root/}" ;;
*) echo "amiga-boot: OUTDIR must be inside the repository"; exit 3 ;;
esac
pass=0
fail=0
ok() { pass=$((pass + 1)); echo "amiga-boot: ok   $1"; }
bad() { fail=$((fail + 1)); echo "amiga-boot: FAIL $1"; }

if ! REF_VIDEO=ntsc "$root/tools/atari800/ref_run.sh" "$t/ref" \
	"boot-loader,game-entry,present-loading,present-title" - --trace io,irq --frames 1313:1360 \
	> "$t/ref.log" 2>&1; then
	bad "the reference run failed (see $t/ref.log)"
	echo "amiga-boot: $pass passed, $fail failed"
	exit 1
fi

# gdb runs in amiga/: the dump directory is relative to it, and has no space in it.
printf 'set $dumpdir = "%s/amiga"\nsource boot.gdb\n' "$rel" > "$t/probe.gdb"
( cd "$root/amiga" && FSUAE_RUN="$rel/run" GDBSCRIPT="$rel/probe.gdb" WARP=1 \
	ALLEYCAT_ARGS="QUITAFTER=${BOOT_QUITAFTER:-600}" \
	./diag_run.sh "${BOOT_SECONDS:-120}" ) > "$t/diag.log" 2>&1
log="$t/run/gdb-out.log"
if python3 "$root/tools/amiga_boot_check.py" "$t/ref" "$t/amiga" "$log" "$t/run/dh1/out.txt" > "$t/check.log" 2>&1; then
	ok "the translated boot reaches \$932D and equals the reference at boot-loader and game-entry"
else
	bad "the boot differs from the reference (see $t/check.log, $log)"
fi
grep -E "^((boot-loader|game-entry): (equal|[0-9]+ differences)|run: |clock: )" "$t/check.log" | sed 's/^/amiga-boot:      /'

for s in tabmap sector coldst x vbi random lag; do
	python3 "$root/tools/amiga_boot_check.py" "$t/ref" "$t/amiga" "$log" "$t/run/dh1/out.txt" --sabotage "$s" \
		> "$t/sabotage-$s.log" 2>&1; rc=$?
	if [ $rc -eq 1 ]; then
		ok "control: sabotage $s fails"
	else
		bad "control: sabotage $s exit $rc, expected 1 (see $t/sabotage-$s.log)"
	fi
done

if python3 "$root/tools/amiga_present_check.py" "$t/ref" "$t/amiga" "$log" > "$t/present.log" 2>&1; then
	ok "the loading screen and the title from the bitplanes equal atari800's"
else
	bad "the presented frames differ from atari800's (see $t/present.log)"
fi
grep -E "^(loading|title|video): " "$t/present.log" | sed 's/^/amiga-boot:      /'
for s in shift colour dli sprite; do
	python3 "$root/tools/amiga_present_check.py" "$t/ref" "$t/amiga" "$log" --sabotage "$s" \
		> "$t/present-sabotage-$s.log" 2>&1; rc=$?
	if [ $rc -eq 1 ]; then
		ok "control: present sabotage $s fails"
	else
		bad "control: present sabotage $s exit $rc, expected 1 (see $t/present-sabotage-$s.log)"
	fi
done

echo "amiga-boot: $pass passed, $fail failed"
[ $fail -eq 0 ] && [ $pass -eq 13 ]
