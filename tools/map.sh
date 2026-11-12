#!/bin/bash
# make map / make static-map-check: the static and live map (docs/static-map.md).
#  The runs: the boot tape to the states boot-loader, mover and game-entry (the image captures,
#  translator/image.py), and every tape of reference/tapes.txt in NTSC and in PAL with refrun
#  --survey. The NTSC tapes must reach their states. The PAL runs replay the NTSC-timed input
#  scripts, so they count over the frames they run; they reach code the NTSC runs do not.
#  write: translator/map.py --write rewrites annotations/indirect.csv and
#         annotations/self-modifying.csv.
#  check: 1. translator/map.py --check (static-map-check).
#         2-7. Controls: each --sabotage of the map fails the check on its own problem.
# usage: map.sh write|check [OUTDIR]   (default tmp/map)
set -u

root="$(cd "$(dirname "$0")/.." && pwd)"
mode="${1:-}"
out="${2:-$root/tmp/map}"
case "$mode" in write|check) ;; *) echo "usage: map.sh write|check [OUTDIR]" >&2; exit 2 ;; esac
fail=0
pass=0
ok() { pass=$((pass + 1)); echo "map: ok   $1"; }
bad() { fail=$((fail + 1)); echo "map: FAIL $1"; }
cd "$root" || exit 3

rm -rf "$out"
mkdir -p "$out/survey"
if ! "$root/tools/atari800/ref_run.sh" "$out/image" boot-loader,mover,game-entry - > "$out/image.log" 2>&1; then
	echo "map: FAIL the image captures (see $out/image.log)"
	exit 1
fi
if ! REFRUN_OPTS="--survey game-entry" "$root/tools/atari800/ref_tapes.sh" "$out/survey/ntsc" \
	> "$out/ntsc.log" 2>&1; then
	echo "map: FAIL an NTSC tape (see $out/ntsc.log)"
	exit 1
fi
REF_VIDEO=pal REFRUN_OPTS="--survey game-entry" "$root/tools/atari800/ref_tapes.sh" "$out/survey/pal" \
	> "$out/pal.log" 2>&1
n=$(ls "$out"/survey/*/*/survey.txt 2>/dev/null | wc -l | tr -d ' ')
[ "$n" -eq 14 ] || { echo "map: FAIL $n survey runs, expected 14"; exit 1; }

map() { PYTHONPATH="$root" python3 -m translator.map "$out/image" "$out/survey" "$@"; }

if [ "$mode" = write ]; then
	map --write
	exit $?
fi

if map --check > "$out/check.txt" 2>&1; then
	ok "static-map-check: $(grep -c 'static instructions' "$out/check.txt") images, every executed byte classified, every edge and code write explained"
else
	bad "static-map-check (see $out/check.txt)"
fi
control() {   # sabotage, expected problem
	if map --check --sabotage "$1" > "$out/control-$1.txt" 2>&1; then
		bad "control $1: the check passed"
	elif grep -q "$2" "$out/control-$1.txt"; then
		ok "control $1: fails on \"$2\" ($(grep -c "$2" "$out/control-$1.txt") problems)"
	else
		bad "control $1: failed for another reason (see $out/control-$1.txt)"
	fi
}
control no-dli 'is not a static instruction start'
control first-run 'unclassified write before its first execution'
control decoder 'decoder: .AF LAX'
control no-stops 'is not decoded (T14)'
control no-vector-seeds 'is not a seed'
control zp-wrap 'zp-pointer-wrap deviation'
grep '^static-map-check: [a-z]*:.*static instructions\|stack idioms\|indirect sites\|self-modified\|traced edges' "$out/check.txt" \
	| sed 's/^static-map-check: /map: /'
echo "map: $pass passed, $fail failed"
[ $fail -eq 0 ]
