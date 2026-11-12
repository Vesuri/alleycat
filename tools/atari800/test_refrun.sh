#!/bin/bash
# make test-ref: the reference loop's acceptance checks (docs/reference-loop.md).
#  1. Two boot runs give byte-identical dumps at every boot state.
#  2. Control: START pressed later changes the play dump, and not the loading-screen dump.
#  3. Control: without input the play state is never reached (exit 2).
#  4. An unknown state name fails (exit 3).
#  5. PAL reaches every boot state.
#  6. Control for 1: another RANDOM seed changes the play dump, so the fixed seed is what
#     makes the runs repeat.
#  7. Every other tape of reference/tapes.txt reaches its states, twice, with byte-identical
#     dumps.
set -u

root="$(cd "$(dirname "$0")/../.." && pwd)"
run="$root/tools/atari800/ref_run.sh"
t="$root/tmp/test-ref"
stops="loading-screen,game-entry,title,play"
files="ram.bin writer.bin cpu.txt chips.txt info.txt frame.ppm"
fail=0
pass=0

ok() { pass=$((pass + 1)); echo "test-ref: ok   $1"; }
bad() { fail=$((fail + 1)); echo "test-ref: FAIL $1"; }

rm -rf "$t"
mkdir -p "$t"

# 1. reproducibility
"$run" "$t/a" "$stops" "$root/reference/input/boot.txt" > "$t/a.log" 2>&1; rc_a=$?
"$run" "$t/b" "$stops" "$root/reference/input/boot.txt" > "$t/b.log" 2>&1; rc_b=$?
if [ $rc_a -ne 0 ] || [ $rc_b -ne 0 ]; then
	bad "boot runs exit $rc_a and $rc_b, expected 0 (see $t/a.log)"
else
	compared=0
	same=1
	for s in $(echo "$stops" | tr ',' ' '); do
		for f in $files; do
			if [ ! -s "$t/a/$s/$f" ] || [ ! -s "$t/b/$s/$f" ]; then
				same=0; echo "test-ref: missing $s/$f"
			elif cmp -s "$t/a/$s/$f" "$t/b/$s/$f"; then
				compared=$((compared + 1))
			else
				same=0; echo "test-ref: differs $s/$f"
			fi
		done
	done
	cmp -s "$t/a/coverage.bin" "$t/b/coverage.bin" && compared=$((compared + 1)) || { same=0; echo "test-ref: differs coverage.bin"; }
	if [ $same -eq 1 ] && [ $compared -eq 25 ]; then
		ok "two boot runs: $compared files byte-identical"
	else
		bad "two boot runs differ or are incomplete ($compared of 25 identical)"
	fi
fi

# 2. control: a changed input script changes the dumps after the change, not before it
printf 'title+150 start down\ntitle+154 start up\n' > "$t/late.txt"
"$run" "$t/c" "$stops" "$t/late.txt" > "$t/c.log" 2>&1; rc_c=$?
if [ $rc_c -ne 0 ]; then
	bad "late-START run exit $rc_c, expected 0"
elif cmp -s "$t/a/play/ram.bin" "$t/c/play/ram.bin" || cmp -s "$t/a/play/info.txt" "$t/c/play/info.txt"; then
	bad "late START left the play dump unchanged"
elif ! cmp -s "$t/a/loading-screen/ram.bin" "$t/c/loading-screen/ram.bin"; then
	bad "late START changed the loading-screen dump, which precedes it"
else
	ok "control: late START changes play, not loading-screen"
fi

# 3. control: no input, no play
"$run" "$t/d" play - --max-frames 3000 > "$t/d.log" 2>&1; rc_d=$?
if [ $rc_d -eq 2 ] && grep -q "state play not reached" "$t/d.log"; then
	ok "control: without input play is not reached (exit 2)"
else
	bad "no-input run exit $rc_d, expected 2 with play not reached"
fi

# 4. unknown state
"$run" "$t/e" no-such-state - > "$t/e.log" 2>&1; rc_e=$?
if [ $rc_e -eq 3 ] && grep -q "unknown state no-such-state" "$t/e.log"; then
	ok "unknown state name fails (exit 3)"
else
	bad "unknown state exit $rc_e, expected 3"
fi

# 5. PAL
REF_VIDEO=pal "$run" "$t/p" "$stops" "$root/reference/input/boot.txt" > "$t/p.log" 2>&1; rc_p=$?
if [ $rc_p -eq 0 ] && [ "$(grep -c '^refrun: stop ' "$t/p.log")" -eq 4 ]; then
	ok "PAL reaches the four boot states"
else
	bad "PAL run exit $rc_p (see $t/p.log)"
fi

# 6. control: the seed
"$run" "$t/s" "$stops" "$root/reference/input/boot.txt" --seed 1 > "$t/s.log" 2>&1; rc_s=$?
if [ $rc_s -ne 0 ]; then
	bad "seed-1 run exit $rc_s, expected 0"
elif cmp -s "$t/a/play/ram.bin" "$t/s/play/ram.bin"; then
	bad "another RANDOM seed left the play dump unchanged"
else
	ok "control: another RANDOM seed changes the play dump"
fi

# 7. the other tapes: reached, and reproduced
tapes="$(awk '$1 !~ /^#/ && NF && $1 != "boot" {print $1}' "$root/reference/tapes.txt")"
# shellcheck disable=SC2086
if ! "$root/tools/atari800/ref_tapes.sh" "$t/ta" $tapes > "$t/ta.log" 2>&1 || \
   ! "$root/tools/atari800/ref_tapes.sh" "$t/tb" $tapes > "$t/tb.log" 2>&1; then
	bad "a tape did not reach its states (see $t/ta.log, $t/tb.log)"
else
	compared=0
	same=1
	for d in "$t"/ta/*/*/; do
		rel="${d#$t/ta/}"
		for f in $files; do
			if cmp -s "$t/ta/$rel$f" "$t/tb/$rel$f"; then
				compared=$((compared + 1))
			else
				same=0; echo "test-ref: differs $rel$f"
			fi
		done
	done
	for x in $tapes; do
		cmp -s "$t/ta/$x/coverage.bin" "$t/tb/$x/coverage.bin" || { same=0; echo "test-ref: differs $x/coverage.bin"; }
	done
	states="$(grep -h -c '^refrun: stop ' "$t"/ta/*.log | awk '{s += $1} END {print s}')"
	if [ $same -eq 1 ] && [ $compared -eq $((states * 6)) ] && [ "$states" -gt 0 ]; then
		ok "$(echo $tapes | wc -w | tr -d ' ') more tapes: $states states reached twice, $compared files byte-identical"
	else
		bad "the tapes differ between two runs ($compared files for $states states)"
	fi
fi

echo "test-ref: $pass passed, $fail failed"
[ $fail -eq 0 ] && [ $pass -eq 7 ]
