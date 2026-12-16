#!/bin/bash
# make test-input (docs/runtime.md, "Input"): the input tapes on AMIGA_SETUP (default a1200-030) through
# tools/a500_tape.py, each against the reference's milestones, with a control that drops the
# input the milestone needs:
#   keys      the keys tape (reference/input/keys.txt): play, pause, attract-colours and resume,
#             then the quit with return code 0;
#   nokeys    its control, without the space bar: play, and no pause within play+400 (the
#             reference pauses at play+204);
#   joystick  the joystick tape: play and cat-right within play+300, then the quit;
#   nostick   its control, without the stick: play, and no cat-right within play+300 (the
#             reference's cat passes $7F by itself at play+1140).
# The four run at once, each on its own gdb port (DEBUG_PORT), from INPUT_PORT up: by default 400
# above the FS-UAE helpers' default for amiga/ (2345 + its path's cksum mod 400), past every
# project's default. Deterministic FS-UAE timing keeps the pacing comparison repeatable.
# Then the pacing (T16 point 7): the keys tape's alley, play to pause, on the reference with the
# budget (refrun --budget, tools/atari800/ref_tapes.sh) against the keys run's `rate` line, by
# tools/amiga_input_check.py.
# usage: amiga_input.sh [OUTDIR]   (default tmp/amiga-input, inside the repository; the deadline is
# INPUT_SECONDS, 300)
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
t="${1:-$root/tmp/amiga-input}"
rm -rf "$t"
mkdir -p "$t"
t="$(cd "$t" && pwd)"
case "$t" in
"$root"/*) rel="../${t#$root/}" ;;
*) echo "amiga-input: OUTDIR must be inside the repository"; exit 3 ;;
esac
port="${INPUT_PORT:-$((2745 + $(cd "$root/amiga" && pwd -P | tr -d '\n' | cksum | cut -d' ' -f1) % 400))}"
setup="${AMIGA_SETUP:-a1200-030}"
echo "amiga-input: setup $setup"

tape() {   # name, port, a500_tape.py arguments after TAPE STOPS OUT
	local name="$1" p="$2" tp="$3" stops="$4"
	shift 4
	mkdir -p "$t/$name"
	( cd "$root/amiga" && DEBUG_PORT="$p" AMIGA_SETUP="$setup" FSUAE_RUN="$rel/$name/run" WARP=1 \
		DETERMINISTIC="${DETERMINISTIC:-1}" \
		JOY1_DEVICE=keyboard \
		DRIVER="python3 -u ../tools/a500_tape.py $tp $stops $rel/$name/tape.txt $*" \
		./diag_run.sh "${INPUT_SECONDS:-300}" ) > "$t/$name/diag.log" 2>&1
}

# the reference's keys tape with the budget, for the pacing
( cd "$root" && REFRUN_OPTS="--budget game-entry --budget-table reference/budget.tsv --budget-display annotations/display.csv" \
	tools/atari800/ref_tapes.sh "$t/ref" keys ) > "$t/ref.log" 2>&1 &
tape keys $((port)) keys.txt play,pause,attract-colours,resume &
tape nokeys $((port + 1)) keys.txt play,pause --without key --limit play+400 &
tape joystick $((port + 2)) joystick.txt play,cat-right --limit play+300 &
tape nostick $((port + 3)) joystick.txt play,cat-right --without joy0 --limit play+300 &
wait

fail=0
has() { [ -f "$t/$1/tape.txt" ] && grep -q "$2" "$t/$1/tape.txt"; }
quits() { has "$1" '^report AlleyCat: stop: quit: the left mouse button' && has "$1" '^end .*rc=0$'; }
verdict() {   # name, condition result, text
	if [ "$2" = 0 ]; then
		echo "amiga-input: ok   $3"
	else
		echo "amiga-input: FAIL $3 (see $t/$1)"
		fail=1
	fi
}
for n in keys nokeys joystick nostick; do
	[ -f "$t/$n/tape.txt" ] && sed "s/^/amiga-input:      $n: /" "$t/$n/tape.txt" | grep -E ': (reached|missed|stopped)'
done
has keys '^reached play ' && has keys '^reached pause ' && has keys '^reached attract-colours ' &&
	has keys '^reached resume ' && quits keys
verdict keys $? "the keys tape reaches play, pause, attract-colours and resume, and quits"
has nokeys '^reached play ' && has nokeys '^missed pause' && quits nokeys
verdict nokeys $? "control: without the space bar, no pause within play+400"
has joystick '^reached play ' && has joystick '^reached cat-right ' && quits joystick
verdict joystick $? "the joystick tape reaches play and cat-right within play+300, and quits"
has nostick '^reached play ' && has nostick '^missed cat-right' && quits nostick
verdict nostick $? "control: without the stick, no cat-right within play+300"
python3 "$root/tools/amiga_input_check.py" "$t/ref/keys/budget.txt" "$t/keys/tape.txt" |
	sed 's/^/amiga-input: /'
[ "${PIPESTATUS[0]}" = 0 ] || fail=1
exit $fail
