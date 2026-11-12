#!/bin/bash
# make test-6502: the IR interpreter against the host 6502 core (docs/cpu-oracle.md, "The
# semantics differential").
#  1. The image captures the blocks corpus reads: the boot tape to the states mover and
#     game-entry (translator/image.py).
#  2. tests/m6502_diff.py: the forms, boundary, bcd and blocks corpora.
#  3. tests/m6502_sabotage.py: every plant must fail the corpus named with it.
# usage: test_6502.sh [OUTDIR]   (default tmp/6502)
set -u

root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/tmp/6502}"
fail=0
pass=0
ok() { pass=$((pass + 1)); echo "6502: ok   $1"; }
bad() { fail=$((fail + 1)); echo "6502: FAIL $1"; }
cd "$root" || exit 3
mkdir -p "$out"

if ! "$root/tools/atari800/ref_run.sh" "$out/image" mover,game-entry - > "$out/image.log" 2>&1; then
	echo "6502: FAIL the image captures (see $out/image.log)"
	exit 1
fi

if python3 tests/m6502_diff.py "$out/image" > "$out/diff.txt" 2>&1; then
	ok "differential clean"
else
	bad "differential (see $out/diff.txt)"
fi
grep '^6502: [a-z]' "$out/diff.txt" | grep -v -e '^6502: clean$' -e '^6502: FAIL$'

python3 tests/m6502_sabotage.py "$out/image" > "$out/sabotage.txt" 2>&1
rc=$?
summary="$(grep 'plants caught' "$out/sabotage.txt")"
if [ $rc -eq 0 ] && [ -n "$summary" ]; then
	ok "sabotage: ${summary#6502-sabotage: }"
else
	bad "sabotage (see $out/sabotage.txt): ${summary:-no summary}"
fi
echo "6502: $pass passed, $fail failed"
[ $fail -eq 0 ]
