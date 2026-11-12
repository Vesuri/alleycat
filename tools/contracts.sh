#!/bin/bash
# make contracts: the measurements behind the contracts of docs/translator-design.md
# (tools/contracts.py). It reads the map's runs: the image captures and the survey state dumps
# of tools/map.sh. If they are missing or incomplete, it runs the map check first. Controls:
# each --sabotage clears one list of expected exceptions and must fail.
# usage: contracts.sh [MAPDIR [OUTDIR]]   (defaults tmp/map, tmp/contracts)
set -u

root="$(cd "$(dirname "$0")/.." && pwd)"
map="${1:-$root/tmp/map}"
out="${2:-$root/tmp/contracts}"
cd "$root" || exit 3
mkdir -p "$out"

n=$(ls "$map"/survey/*/*/survey.txt 2>/dev/null | wc -l | tr -d ' ')
if [ "$n" -ne 14 ] || [ ! -f "$map/image/game-entry/ram.bin" ]; then
	echo "contracts: the map's runs are missing ($n of 14 surveys): running tools/map.sh check"
	if ! "$root/tools/map.sh" check "$map" > "$out/map.log" 2>&1; then
		echo "contracts: FAIL the map check (see $out/map.log)"
		exit 1
	fi
fi
python3 tools/contracts.py "$map/image" "$map/survey" > "$out/report.txt" 2>&1
rc=$?
cat "$out/report.txt"
if [ $rc -eq 0 ]; then
	echo "contracts: ok ($(wc -l < "$out/report.txt" | tr -d ' ') lines in $out/report.txt)"
else
	echo "contracts: FAIL (see $out/report.txt)"
fi
for c in conflicts cycles page1; do
	if python3 tools/contracts.py "$map/image" "$map/survey" --sabotage "$c" > "$out/control-$c.txt" 2>&1; then
		echo "contracts: FAIL control $c: the check passed"
		rc=1
	else
		echo "contracts: ok   control $c: fails on $(grep -c FAIL "$out/control-$c.txt") unexpected items"
	fi
done
exit $rc
