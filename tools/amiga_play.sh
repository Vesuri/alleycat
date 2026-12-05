#!/bin/bash
# make test-amiga's play check (docs/runtime.md, "The keeps"): on the a1200-030 setup, the joystick
# tape (reference/input/joystick.txt) through tools/a500_tape.py: the fire button on the title,
# then the stick right. The run must reach play and cat-right, run PLAY_RUN (600) vertical blanks
# more, and quit by the left mouse button with return code 0. A faster CPU than the A500's runs
# more of main code's stores into a frame: the title's fire button is where the keeps' list
# filled before a full list evaluated the DLIs due.
# usage: amiga_play.sh [OUTDIR]   (default tmp/amiga-play, inside the repository; the deadline is
# PLAY_SECONDS, 300)
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
t="${1:-$root/tmp/amiga-play}"
rm -rf "$t"
mkdir -p "$t"
t="$(cd "$t" && pwd)"
case "$t" in
"$root"/*) rel="../${t#$root/}" ;;
*) echo "amiga-play: OUTDIR must be inside the repository"; exit 3 ;;
esac
( cd "$root/amiga" && AMIGA_SETUP=a1200-030 FSUAE_RUN="$rel/run" WARP=1 JOY1_DEVICE=keyboard \
	DRIVER="python3 -u ../tools/a500_tape.py joystick.txt play,cat-right $rel/tape.txt --run ${PLAY_RUN:-600}" \
	./diag_run.sh "${PLAY_SECONDS:-300}" ) > "$t/diag.log" 2>&1
r="$t/tape.txt"
if [ ! -f "$r" ]; then
	echo "amiga-play: FAIL no record (see $t/diag.log)"
	exit 1
fi
sed 's/^/amiga-play:      /' "$r" | grep -E 'reached|missed|stopped|stop:|end '
if grep -q '^reached play ' "$r" && grep -q '^reached cat-right ' "$r" &&
	grep -q '^report AlleyCat: stop: quit: the left mouse button' "$r" && grep -q '^end .*rc=0$' "$r"; then
	echo "amiga-play: ok   the joystick tape on a1200-030 reaches play and cat-right and quits"
	exit 0
fi
echo "amiga-play: FAIL the joystick tape on a1200-030 (see $r, $t/diag.log)"
exit 1
