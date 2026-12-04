#!/bin/bash
# The translator's gates (docs/translator-design.md, "Tests"). Each mode reads the map's runs:
# the image captures and the survey runs of tools/map.sh, which it makes first if they are
# missing or incomplete.
#  gen          translator/gen.py: build/gen/*.s, cycles.csv, irq-footprint.csv; prints the HLE
#               table, the audit and the coverage (G1, G3, G6, T13).
#  gen-check    translator/check.py gen --regen and lint (G1, G2), then the generation and
#               guardrail plants of tests/m68k_sabotage.py.
#  test-m68k    tests/m68k_diff.py: the forms, boundary, bcd and blocks corpora, then the
#               lowering plants.
#  test-blocks  tests/m68k_blocks.py: the generated program block by block, then the program
#               plants; tests/dli_bound_check.py: the DLI cache's rule for RANDOM on small
#               handlers, and its plants.
# usage: translate.sh MODE [MAPDIR [OUTDIR]]   (defaults tmp/map, tmp/translate)
set -u

root="$(cd "$(dirname "$0")/.." && pwd)"
mode="${1:-}"
map="${2:-$root/tmp/map}"
out="${3:-$root/tmp/translate}"
case "$mode" in gen|gen-check|test-m68k|test-blocks) ;;
	*) echo "usage: translate.sh gen|gen-check|test-m68k|test-blocks [MAPDIR [OUTDIR]]" >&2; exit 2 ;;
esac
cd "$root" || exit 3
mkdir -p "$out"
fail=0
pass=0
ok() { pass=$((pass + 1)); echo "$mode: ok   $1"; }
bad() { fail=$((fail + 1)); echo "$mode: FAIL $1"; }

n=$(ls "$map"/survey/*/*/survey.txt 2>/dev/null | wc -l | tr -d ' ')
if [ "$n" -ne 14 ] || [ ! -f "$map/image/game-entry/ram.bin" ]; then
	echo "$mode: the map's runs are missing ($n of 14 surveys): running tools/map.sh check"
	if ! "$root/tools/map.sh" check "$map" > "$out/map.log" 2>&1; then
		echo "$mode: FAIL the map check (see $out/map.log)"
		exit 1
	fi
fi
img="$map/image"
sur="$map/survey"

# run NAME LOG COMMAND...: the command's output to LOG and the screen, ok when it exits 0
run() {
	name="$1"; log="$2"; shift 2
	"$@" > "$log" 2>&1
	rc=$?
	cat "$log"
	if [ $rc -eq 0 ]; then ok "$name"; else bad "$name (see $log)"; fi
}
sabotage() {
	python3 tests/m68k_sabotage.py "$img" "$sur" --only "$1" > "$out/sabotage-$1.txt" 2>&1
	rc=$?
	summary="$(grep 'plants caught' "$out/sabotage-$1.txt")"
	grep -e MISSED "$out/sabotage-$1.txt"
	if [ $rc -eq 0 ] && [ -n "$summary" ]; then
		ok "sabotage: ${summary#m68k-sabotage: }"
	else
		bad "sabotage (see $out/sabotage-$1.txt): ${summary:-no summary}"
	fi
}

case "$mode" in
gen)
	run "generation" "$out/gen.txt" python3 -m translator.gen "$img" "$sur"
	;;
gen-check)
	run "G1 headers and regeneration, G2 generated-text lint" "$out/check-gen.txt" \
		python3 -m translator.check gen "$img" --regen
	run "G2 hand-written code" "$out/check-lint.txt" python3 -m translator.check lint
	sabotage gen
	;;
test-m68k)
	run "differential" "$out/m68k-diff.txt" python3 tests/m68k_diff.py "$img" \
		--tmp "$root/tmp/m68k-diff"
	sabotage lowering
	;;
test-blocks)
	run "program blocks" "$out/m68k-blocks.txt" python3 tests/m68k_blocks.py "$img" "$sur" \
		--tmp "$root/tmp/m68k-blocks"
	run "the DLI cache's rule for RANDOM" "$out/dli-bound.txt" python3 tests/dli_bound_check.py
	for p in flags second-op operand store stored-byte paths; do
		run "the DLI cache's rule for RANDOM: plant $p fails" "$out/dli-bound-$p.txt" \
			python3 tests/dli_bound_check.py --plant "$p" --expect-fail
	done
	sabotage program
	;;
esac
echo "$mode: $pass passed, $fail failed"
[ $fail -eq 0 ]
