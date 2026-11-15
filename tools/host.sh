#!/bin/bash
# make test-host: the generated program on the host 68000 core in lockstep with the reference
# (docs/translator-design.md, "Tests"; T13 "Sync points").
#  1. Every tape of reference/tapes.txt with refrun --trace host, stopping also at game-entry
#     (and, on the boot tape, at boot-loader and mover): host-sync.txt, host-io.bin and each
#     state's coverage.bin, in OUTDIR/ref/NAME/.
#  2. tests/m68k_host.py on every tape, in parallel: the boot tape from boot-loader (the boot
#     loader, SIOV and the mover), the others from game-entry. Each must end "host: clean":
#     every event compared, every chip access replayed, zero unclassified instructions, the
#     host's coverage equal to the reference's.
#     The host monitor checks every run (T13).
#  3. The host plants of tests/m68k_sabotage.py on the boot tape from game-entry: a one-flag
#     plant, the controls and the monitor's and the stress run's plants must diverge.
# With --stress (make test-stress), step 2 is the stress run instead (T13): every tape with
# seeds 1 and 2, each NMI in translated code moved to a drawn 68000 instruction boundary, and
# step 3 the control: the stress-temps plant fails the stress run on the boot tape from
# game-entry and passes its sync run.
# Reads the map's image captures (tools/map.sh), which it makes first if they are missing.
# usage: host.sh [--stress] [OUTDIR [MAPDIR]]   (defaults tmp/host or tmp/stress, tmp/map)
set -u

root="$(cd "$(dirname "$0")/.." && pwd)"
stress=0
if [ "${1:-}" = "--stress" ]; then
	stress=1
	shift
fi
def="$root/tmp/host"
[ $stress -eq 1 ] && def="$root/tmp/stress"
out="${1:-$def}"
map="${2:-$root/tmp/map}"
cd "$root" || exit 3
mkdir -p "$out"
fail=0
pass=0
ok() { pass=$((pass + 1)); echo "host: ok   $1"; }
bad() { fail=$((fail + 1)); echo "host: FAIL $1"; }

n=$(ls "$map"/survey/*/*/survey.txt 2>/dev/null | wc -l | tr -d ' ')
if [ "$n" -ne 14 ] || [ ! -f "$map/image/game-entry/ram.bin" ]; then
	echo "host: the map's runs are missing ($n of 14 surveys): running tools/map.sh check"
	if ! "$root/tools/map.sh" check "$map" > "$out/map.log" 2>&1; then
		echo "host: FAIL the map check (see $out/map.log)"
		exit 1
	fi
fi
img="$map/image"

# 1. the reference runs, in parallel
names=""
pids=""
while read -r name input stops frames; do
	case "$name" in ''|'#'*) continue ;; esac
	in="-"
	[ "$input" = "-" ] || in="$root/reference/input/$input"
	all="game-entry,$stops"
	[ "$name" = boot ] && all="boot-loader,mover,$all"
	"$root/tools/atari800/ref_run.sh" "$out/ref/$name" "$all" "$in" --max-frames "$frames" \
		--trace host > "$out/ref-$name.log" 2>&1 &
	names="$names $name"
	pids="$pids $!"
done < "$root/reference/tapes.txt"
set -- $pids
for name in $names; do
	if wait "$1"; then
		ok "reference $name ($(grep -c '^refrun: stop ' "$out/ref-$name.log") states, $(grep -c . "$out/ref/$name/host-sync.txt") events)"
	else
		bad "reference $name (see $out/ref-$name.log)"
	fi
	shift
done
[ $fail -eq 0 ] || { echo "host: $pass passed, $fail failed"; exit 1; }

# 2s. the stress runs, in parallel, and the control
if [ $stress -eq 1 ]; then
	runs=""
	pids=""
	for name in $names; do
		start=game-entry
		[ "$name" = boot ] && start=boot-loader
		for seed in 1 2; do
			python3 tests/m68k_host.py "$img" "$out/ref/$name" --start "$start" \
				--stress $seed --tmp "$out/work-$name-$seed" > "$out/$name-$seed.txt" 2>&1 &
			runs="$runs $name-$seed"
			pids="$pids $!"
		done
	done
	set -- $pids
	for run in $runs; do
		wait "$1"
		rc=$?
		shift
		grep -e FAIL -e 'stress (seed' "$out/$run.txt"
		if [ $rc -eq 0 ] && [ "$(tail -1 "$out/$run.txt")" = "host: clean" ]; then
			ok "$run: $(grep 'stress (seed' "$out/$run.txt" | sed 's/^host: //')"
		else
			bad "$run (see $out/$run.txt)"
		fi
	done
	python3 tests/m68k_host.py "$img" "$out/ref/boot" --start game-entry --stress 1 \
		--plant stress-temps --tmp "$out/work-plant" > "$out/plant-stress.txt" 2>&1
	if grep -q '^host: FAIL' "$out/plant-stress.txt"; then
		ok "control: stress-temps fails the stress run ($(grep -m1 '^host: FAIL' \
			"$out/plant-stress.txt" | sed 's/^host: FAIL //'))"
	else
		bad "control: stress-temps passes the stress run (see $out/plant-stress.txt)"
	fi
	python3 tests/m68k_host.py "$img" "$out/ref/boot" --start game-entry \
		--plant stress-temps --tmp "$out/work-plant" > "$out/plant-sync.txt" 2>&1
	if [ "$(tail -1 "$out/plant-sync.txt")" = "host: clean" ]; then
		ok "control: stress-temps passes the sync run"
	else
		bad "control: stress-temps fails the sync run (see $out/plant-sync.txt)"
	fi
	echo "host: $pass passed, $fail failed"
	[ $fail -eq 0 ]
	exit
fi

# 2. the host runs, in parallel
pids=""
for name in $names; do
	start=game-entry
	[ "$name" = boot ] && start=boot-loader
	python3 tests/m68k_host.py "$img" "$out/ref/$name" --start "$start" \
		--tmp "$out/work-$name" > "$out/$name.txt" 2>&1 &
	pids="$pids $!"
done
set -- $pids
for name in $names; do
	wait "$1"
	rc=$?
	shift
	cat "$out/$name.txt"
	if [ $rc -eq 0 ] && [ "$(tail -1 "$out/$name.txt")" = "host: clean" ]; then
		ok "$name: $(head -1 "$out/$name.txt" | sed 's/^host: //')"
	else
		bad "$name (see $out/$name.txt)"
	fi
done

# 3. the plants
python3 tests/m68k_sabotage.py "$img" "$map/survey" --only host --host-ref "$out/ref/boot" \
	> "$out/sabotage.txt" 2>&1
rc=$?
summary="$(grep 'plants caught' "$out/sabotage.txt")"
grep -e caught -e MISSED "$out/sabotage.txt" | grep -v 'plants caught'
if [ $rc -eq 0 ] && [ -n "$summary" ]; then
	ok "sabotage: ${summary#m68k-sabotage: }"
else
	bad "sabotage (see $out/sabotage.txt): ${summary:-no summary}"
fi
echo "host: $pass passed, $fail failed"
[ $fail -eq 0 ]
