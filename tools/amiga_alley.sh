#!/bin/bash
# make test-amiga's alley check (docs/runtime.md, "The keeps"): the alley's bands on the
# a1200-030 setup against atari800's.
#  1. The reference: refrun the joystick tape (reference/input/joystick.txt) to play and
#     present-alley, NTSC, with the io and irq traces and frames 1550-1580.
#  2. The Amiga: in deterministic mode, the same tape through tools/a500_tape.py to play and
#     cat-right. Start --present alley when the tape releases the stick: the guest memory and
#     the presenter's frame at an alley VBI whose presenter converted nothing, and one field's
#     FS-UAE profile (its screenshot).
#  3. tools/amiga_alley_check.py: the frame against atari800's, its DLIs on the reference's
#     lines, and the frame the profiled field shows against the real video.
#  4. Controls: each sabotage of the Amiga side fails the check.
# usage: amiga_alley.sh [OUTDIR]   (default tmp/amiga-alley, inside the repository; the deadline
# is ALLEY_SECONDS, 300)
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
t="${1:-$root/tmp/amiga-alley}"
rm -rf "$t"
mkdir -p "$t/amiga"
t="$(cd "$t" && pwd)"
case "$t" in
"$root"/*) rel="../${t#$root/}" ;;
*) echo "amiga-alley: OUTDIR must be inside the repository"; exit 3 ;;
esac
case "$rel" in
*" "*) echo "amiga-alley: OUTDIR must have no space in it (gdb's dump paths)"; exit 3 ;;
esac
pass=0
fail=0
ok() { pass=$((pass + 1)); echo "amiga-alley: ok   $1"; }
bad() { fail=$((fail + 1)); echo "amiga-alley: FAIL $1"; }

if ! REF_VIDEO=ntsc "$root/tools/atari800/ref_run.sh" "$t/ref" "play,present-alley" \
	"$root/reference/input/joystick.txt" --trace io,irq --frames 1550:1580 > "$t/ref.log" 2>&1; then
	bad "the reference run failed (see $t/ref.log)"
	echo "amiga-alley: $pass passed, $fail failed"
	exit 1
fi

# gdb runs in amiga/: the dump directory is relative to it
( cd "$root/amiga" && AMIGA_SETUP=a1200-030 FSUAE_RUN="$rel/run" WARP=1 DETERMINISTIC=1 JOY1_DEVICE=keyboard \
	DRIVER="python3 -u ../tools/a500_tape.py joystick.txt play,cat-right $rel/tape.txt --present alley:$rel/amiga" \
	./diag_run.sh "${ALLEY_SECONDS:-300}" ) > "$t/diag.log" 2>&1
r="$t/tape.txt"
if [ ! -f "$r" ]; then
	bad "no record (see $t/diag.log)"
	echo "amiga-alley: $pass passed, $fail failed"
	exit 1
fi
sed 's/^/amiga-alley:      /' "$r" | grep -E 'reached|missed|stopped|stop:|ALLEYCAT_(PRESENT|KEEPS)|end '

if python3 "$root/tools/amiga_alley_check.py" "$t/ref" "$t/amiga" "$r" > "$t/check.log" 2>&1; then
	ok "the alley's bands on a1200-030 equal atari800's, and its frame the real video"
else
	bad "the alley differs (see $t/check.log)"
fi
grep -E "^(alley|keeps|video): " "$t/check.log" | sed 's/^/amiga-alley:      /'
for s in shift band dli sprite; do
	python3 "$root/tools/amiga_alley_check.py" "$t/ref" "$t/amiga" "$r" --sabotage "$s" \
		> "$t/sabotage-$s.log" 2>&1; rc=$?
	if [ $rc -eq 1 ]; then
		ok "control: sabotage $s fails"
	else
		bad "control: sabotage $s exit $rc, expected 1 (see $t/sabotage-$s.log)"
	fi
done

echo "amiga-alley: $pass passed, $fail failed"
[ $fail -eq 0 ] && [ $pass -eq 5 ]
