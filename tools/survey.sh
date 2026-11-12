#!/bin/bash
# make survey: the external-surface survey (docs/external-surface.md).
#  1. Every tape of reference/tapes.txt in NTSC, and the boot tape in PAL, with refrun --survey;
#     the merged report goes to OUTDIR/report.txt.
#  2. tools/survey.py --check reference/surface.tsv: every item seen has an owner, every row is
#     seen, and the survey's self-checks are clean.
#  3. Control: the boot tape with the operand decoder sabotaged (abs,X ignores X) fails the
#     self-checks.
#  4. Control: the owner table without its CH row fails the check.
#  5. The survey only observes: the boot tape's dumps and coverage with it on equal a run
#     without it.
# usage: survey.sh [OUTDIR]   (default tmp/survey)
set -u

root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/tmp/survey}"
fail=0
pass=0
ok() { pass=$((pass + 1)); echo "survey: ok   $1"; }
bad() { fail=$((fail + 1)); echo "survey: FAIL $1"; }

rm -rf "$out"
mkdir -p "$out"
if REFRUN_OPTS="--survey game-entry" "$root/tools/atari800/ref_tapes.sh" "$out/ntsc" > "$out/ntsc.log" 2>&1 \
	&& REF_VIDEO=pal REFRUN_OPTS="--survey game-entry" "$root/tools/atari800/ref_tapes.sh" "$out/pal" boot \
		> "$out/pal.log" 2>&1; then
	ok "every tape reaches its states with the survey on (NTSC, and PAL boot)"
else
	bad "a tape failed (see $out/ntsc.log, $out/pal.log)"
fi
python3 "$root/tools/survey.py" "$out" > "$out/report.txt" || bad "survey.py report failed"

if python3 "$root/tools/survey.py" "$out" --check "$root/reference/surface.tsv" > "$out/check.txt" 2>&1; then
	ok "$(tail -1 "$out/check.txt" | sed 's/^survey.py: //')"
else
	bad "the owner check (see $out/check.txt)"
fi

s="$out/sabotage"
mkdir -p "$s"
ALLEYCAT_SURVEY_SABOTAGE=1 REFRUN_OPTS="--survey game-entry" "$root/tools/atari800/ref_tapes.sh" "$s/ntsc" boot \
	> "$s/run.log" 2>&1
if python3 "$root/tools/survey.py" "$s" --check "$root/reference/surface.tsv" > "$s/check.txt" 2>&1; then
	bad "control: the sabotaged decoder passed the check"
elif grep -q 'self-check records' "$s/check.txt"; then
	ok "control: the sabotaged decoder fails the self-checks ($(grep -o '[0-9]* self-check records' "$s/check.txt"))"
else
	bad "control: the sabotaged run failed for another reason (see $s/check.txt)"
fi

grep -v '	CH	' "$root/reference/surface.tsv" > "$out/surface-no-ch.tsv"
if python3 "$root/tools/survey.py" "$out" --check "$out/surface-no-ch.tsv" > "$out/check-no-ch.txt" 2>&1; then
	bad "control: the owner table without CH passed"
elif grep -q 'no owner: os-ram \$02FC' "$out/check-no-ch.txt"; then
	ok "control: the owner table without CH fails on \$02FC"
else
	bad "control: the table without CH failed for another reason (see $out/check-no-ch.txt)"
fi

plain="$out/plain"
"$root/tools/atari800/ref_tapes.sh" "$plain" boot > "$plain.log" 2>&1
same=1
n=0
for f in $(cd "$plain/boot" && find . -type f \( -name '*.bin' -o -name '*.txt' -o -name '*.ppm' \) \
	! -name run.txt | sort); do
	n=$((n + 1))
	cmp -s "$plain/boot/$f" "$out/ntsc/boot/$f" || { same=0; echo "survey: differs: boot/$f"; }
done
if [ $same -eq 1 ] && [ $n -ge 25 ]; then
	ok "the survey only observes: $n boot files equal a run without it"
else
	bad "the survey changed the boot run ($n files compared)"
fi

echo "survey: $pass passed, $fail failed (report: $out/report.txt)"
[ $fail -eq 0 ]
