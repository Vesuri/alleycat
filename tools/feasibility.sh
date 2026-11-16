#!/bin/bash
# make feasibility: the feasibility checkpoint (docs/design.md, "Feasibility").
#  1. The inputs: make budget's profiles and display granules (tools/budget.sh, run when
#     missing) and a current build/gen/cycles.csv (translator/check.py gen holds its headers;
#     make gen runs when they are stale or missing).
#  2. tools/feasibility.py weighs the profiles by the static cycles, and with --clock the guest
#     clock's cost (docs/translator-design.md T16) from the map's image captures; the report
#     goes to OUTDIR/report.txt. RUNTIME names A500 profiles (`make profile`) as SCREEN=FILE
#     words, e.g. RUNTIME="title=tmp/profile/base-title.pkl.gz", for the measured runtime
#     (--runtime).
#  3. Control: a cycles.csv without the row of the alley pass head ($55E3) fails on a
#     profiled address without a cycles row.
#  4. Control: a cycles.csv that names the title's branch at $5732 a NOP fails on taken
#     counts at a non-branch.
#  5. Control: a cycles.csv without its entries column fails.
# usage: feasibility.sh [OUTDIR [BUDGETDIR [MAPDIR]]]   (defaults tmp/feasibility, tmp/budget,
#        tmp/map)
set -u

root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/tmp/feasibility}"
bud="${2:-$root/tmp/budget}"
map="${3:-$root/tmp/map}"
cycles="$root/build/gen/cycles.csv"
fail=0
pass=0
ok() { pass=$((pass + 1)); echo "feasibility: ok   $1"; }
bad() { fail=$((fail + 1)); echo "feasibility: FAIL $1"; }
cd "$root" || exit 3
rm -rf "$out"
mkdir -p "$out"

if ! grep -q '^displaydef' "$bud/ntsc/boot/budget.txt" 2>/dev/null; then
	echo "feasibility: no profiles in $bud: running tools/budget.sh"
	"$root/tools/budget.sh" "$bud" > "$out/budget.log" 2>&1 || { bad "make budget (see $out/budget.log)"; exit 1; }
fi
if ! python3 -m translator.check gen "$map/image" > "$out/gen-check.txt" 2>&1 || [ ! -f "$cycles" ]; then
	echo "feasibility: build/gen is stale or missing: running make gen"
	"$root/tools/translate.sh" gen > "$out/gen.log" 2>&1 || { bad "make gen (see $out/gen.log)"; exit 1; }
fi

rtargs=""
for w in ${RUNTIME:-}; do
	rtargs="$rtargs --runtime $w"
done
# shellcheck disable=SC2086 # the words of RUNTIME (paths without spaces, relative to the root)
if python3 tools/feasibility.py "$bud" "$cycles" --clock "$map/image" $rtargs > "$out/report.txt" 2>&1; then
	cat "$out/report.txt"
	ok "the report ($out/report.txt)"
else
	cat "$out/report.txt"
	bad "the report"
fi

control() {   # name, expected text, CSV
	if python3 tools/feasibility.py "$bud" "$3" > "$out/control-$1.txt" 2>&1; then
		bad "control $1: the report passed"
	elif grep -q "$2" "$out/control-$1.txt"; then
		ok "control $1: $(grep 'FAIL' "$out/control-$1.txt" | cut -c1-120)"
	else
		bad "control $1: failed for another reason (see $out/control-$1.txt)"
	fi
}
grep -v '^game,\$55E3,' "$cycles" > "$out/no-row.csv"
control no-row "without a cycles row" "$out/no-row.csv"
sed 's/^game,\$5732,BNE /game,$5732,NOP /' "$cycles" > "$out/not-branch.csv"
control not-branch "taken" "$out/not-branch.csv"
python3 -c 'import csv, sys
r = csv.reader(open(sys.argv[1]))
w = csv.writer(sys.stdout, lineterminator="\n")
for row in r:
    w.writerow(row[:-1])' "$cycles" > "$out/no-entries.csv"
control no-entries "no entries column" "$out/no-entries.csv"

echo "feasibility: $pass passed, $fail failed (report: $out/report.txt)"
[ $fail -eq 0 ]
