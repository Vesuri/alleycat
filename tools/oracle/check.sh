#!/bin/bash
# make test-oracle: the 6502 oracle's one-time cross-check (docs/cpu-oracle.md), kept as a gate.
#  1. Klaus Dormann's functional test on atari800's core.
#  2. Klaus Dormann's decimal test for the NMOS 6502 on atari800's core.
#  3. The differential against perfect6502 over the decoder's opcode table
#     (python3 -m translator.decode --table), CASES cases per opcode.
#  4-7. Controls: each sabotage (one wrong flag in the core's result) fails the differential and
#     the Klaus test that covers it.
# usage: check.sh [OUTDIR] [CASES]   (default tmp/oracle, 400)
set -u

root="$(cd "$(dirname "$0")/../.." && pwd)"
out="${1:-$root/tmp/oracle}"
cases="${2:-400}"
bin="$root/build/oracle"
dl="$bin/dl"
fail=0
pass=0
ok() { pass=$((pass + 1)); echo "oracle: ok   $1"; }
bad() { fail=$((fail + 1)); echo "oracle: FAIL $1"; }
mkdir -p "$out"
(cd "$root" && python3 -m translator.decode --table) > "$out/table.txt" || { echo "oracle: no opcode table" >&2; exit 1; }

klaus() {   # name, file, load, start, [sabotage]
	if [ -n "${5:-}" ]; then
		"$bin/klaus" --sabotage "$5" "$dl/$2" "$3" "$4" > "$out/klaus-$1.txt" 2>&1
	else
		"$bin/klaus" "$dl/$2" "$3" "$4" > "$out/klaus-$1.txt" 2>&1
	fi
}

if klaus functional 6502.bin 0 400 && grep -q ': pass$' "$out/klaus-functional.txt"; then
	ok "$(cat "$out/klaus-functional.txt")"
else
	bad "Klaus functional test: $(cat "$out/klaus-functional.txt")"
fi
if klaus decimal d0.bin 200 200 && grep -q ': pass$' "$out/klaus-decimal.txt"; then
	ok "$(cat "$out/klaus-decimal.txt")"
else
	bad "Klaus decimal test: $(cat "$out/klaus-decimal.txt")"
fi

"$bin/cross" --cases "$cases" < "$out/table.txt" > "$out/cross.txt" 2>&1
rc=$?
summary="$(grep '^cross: ' "$out/cross.txt")"
if [ $rc -eq 0 ] && [ -n "$summary" ]; then
	ok "$summary"
else
	bad "differential (see $out/cross.txt): ${summary:-no summary}"
fi

control() {   # sabotage, Klaus test it must fail
	"$bin/cross" --cases "$cases" --sabotage "$1" < "$out/table.txt" > "$out/control-$1.txt" 2>&1
	rc=$?
	n="$(sed -n 's/.* \([0-9][0-9]*\) unexplained$/\1/p' "$out/control-$1.txt")"
	if [ $rc -ne 0 ] && [ "${n:-0}" -gt 0 ]; then
		ok "control $1: the differential fails ($n unexplained mismatches)"
	else
		bad "control $1: the differential did not fail (see $out/control-$1.txt)"
	fi
	case "$2" in
	functional) f=6502.bin; l=0; s=400 ;;
	decimal) f=d0.bin; l=200; s=200 ;;
	esac
	if klaus "$2-$1" "$f" "$l" "$s" "$1"; then
		bad "control $1: the Klaus $2 test passed"
	elif grep -q 'FAIL' "$out/klaus-$2-$1.txt"; then
		ok "control $1: the Klaus $2 test fails ($(cat "$out/klaus-$2-$1.txt"))"
	else
		bad "control $1: the Klaus $2 test failed for another reason (see $out/klaus-$2-$1.txt)"
	fi
}
control cmp-c functional
control bcd-v decimal

echo "oracle: $pass passed, $fail failed"
[ $fail -eq 0 ]
