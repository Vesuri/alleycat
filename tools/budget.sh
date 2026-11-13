#!/bin/bash
# make budget: the CPU budget (docs/source-inventory.md, "CPU budget").
#  1. Every tape of reference/tapes.txt in NTSC and in PAL with refrun --budget; the report goes to
#     OUTDIR/report.txt. The NTSC runs must reach their states. The PAL runs replay the same input
#     scripts, which are timed for NTSC, so they are measured over the frames they run; the states
#     each reaches are in OUTDIR/pal.log.
#  2. tools/budget.py --check: no self-check record (every instruction's cycles equal the 6502
#     timing, every frame's classes add up to the CPU's cycles, idle code stores nothing), and
#     the frames without ANTIC DMA have exactly the refresh cycles as DMA.
#  3. Control: the boot tape with the page-crossing cycle dropped fails the check on cycle
#     mismatches.
#  4. Control: the boot tape with the NMI entries dropped fails it on frame mismatches.
#  5. Control: a table that marks the alley delay loop's call to $66BA as idle fails it on
#     idle stores.
#  6. Control: the boot tape with the DLI class dropped from the profile fails it on
#     prof-mismatch (the profile, and the display granules of annotations/display.csv, are what
#     tools/feasibility.py weighs).
#  7. The budget only observes: the boot tape's dumps with it on equal a run without it.
# usage: budget.sh [OUTDIR]   (default tmp/budget)
set -u

root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/tmp/budget}"
fail=0
pass=0
ok() { pass=$((pass + 1)); echo "budget: ok   $1"; }
bad() { fail=$((fail + 1)); echo "budget: FAIL $1"; }
# relative: REFRUN_OPTS is word-split, and the repository path may hold spaces
table="reference/budget.tsv"
display="annotations/display.csv"
cd "$root" || exit 3

rm -rf "$out"
mkdir -p "$out"
if REFRUN_OPTS="--budget game-entry --budget-table $table --budget-display $display" "$root/tools/atari800/ref_tapes.sh" \
	"$out/ntsc" > "$out/ntsc.log" 2>&1; then
	ok "every tape reaches its states with the budget on (NTSC)"
else
	bad "an NTSC tape failed (see $out/ntsc.log)"
fi
REF_VIDEO=pal REFRUN_OPTS="--budget game-entry --budget-table $table --budget-display $display" "$root/tools/atari800/ref_tapes.sh" \
	"$out/pal" > "$out/pal.log" 2>&1
python3 "$root/tools/budget.py" "$out" > "$out/report.txt" || bad "budget.py report failed"

if python3 "$root/tools/budget.py" "$out" --check > "$out/check.txt" 2>&1; then
	ok "$(tail -1 "$out/check.txt" | sed 's/^budget.py: //')"
else
	bad "the check (see $out/check.txt)"
fi

control() {   # name, expected record, env value or "", table
	local s="$out/control-$1"
	mkdir -p "$s"
	ALLEYCAT_BUDGET_SABOTAGE="$3" \
		REFRUN_OPTS="--budget game-entry --budget-table $4 --budget-display $display" \
		"$root/tools/atari800/ref_tapes.sh" "$s/ntsc" boot > "$s/run.log" 2>&1
	if python3 "$root/tools/budget.py" "$s" --check > "$s/check.txt" 2>&1; then
		bad "control $1: the check passed"
	elif grep -q "boot: $2 " "$s/check.txt"; then
		ok "control $1: the check fails on $2 ($(grep -c "boot: $2 " "$s/check.txt") records)"
	else
		bad "control $1: the check failed for another reason (see $s/check.txt)"
	fi
}
control page cycle-mismatch page "$table"
control nmi frame-mismatch nmi "$table"
control prof prof-mismatch prof "$table"
mkdir -p "$out/control-idle"
{ cat "$table"; printf 'wait\t$5605-$560B\tcontrol\t-\n'; } > "$out/control-idle/budget.tsv"
control idle idle-store "" "${out#$root/}/control-idle/budget.tsv"

plain="$out/plain"
"$root/tools/atari800/ref_tapes.sh" "$plain" boot > "$plain.log" 2>&1
same=1
n=0
for f in $(cd "$plain/boot" && find . -type f \( -name '*.bin' -o -name '*.txt' -o -name '*.ppm' \) \
	! -name run.txt | sort); do
	n=$((n + 1))
	cmp -s "$plain/boot/$f" "$out/ntsc/boot/$f" || { same=0; echo "budget: differs: boot/$f"; }
done
if [ $same -eq 1 ] && [ $n -ge 25 ]; then
	ok "the budget only observes: $n boot files equal a run without it"
else
	bad "the budget changed the boot run ($n files compared)"
fi

echo "budget: $pass passed, $fail failed (report: $out/report.txt)"
[ $fail -eq 0 ]
