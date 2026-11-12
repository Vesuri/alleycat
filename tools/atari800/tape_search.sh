#!/bin/bash
# Search seeded random tapes for the screens they reach: tape_search.sh OUTDIR FIRST LAST FRAMES
# Runs random_tape.py SEED FRAMES for each seed through refrun with the room, message, life and
# search states, and prints one line per seed with the frame of each state reached
# (docs/reference-loop.md). Parallel over 8 seeds.
set -u

root="$(cd "$(dirname "$0")/../.." && pwd)"
[ $# -eq 4 ] || { echo "usage: tape_search.sh OUTDIR FIRST LAST FRAMES" >&2; exit 3; }
out="$1"; first="$2"; last="$3"; frames="$4"
stops="room-0,room-1,room-3,room-4,room-5,room-6,room-7,room-8-up,room-won,love-screen,oops,life-lost,game-over"
mkdir -p "$out"

one() {
	seed="$1"
	python3 "$root/tools/atari800/random_tape.py" "$seed" "$frames" > "$out/tape-$seed.txt"
	"$root/tools/atari800/ref_run.sh" "$out/$seed" "$stops" "$out/tape-$seed.txt" \
		--max-frames $((frames + 1500)) > "$out/$seed.log" 2>&1
	rm -rf "$out/$seed"
	printf 'seed %s' "$seed"
	sed -n 's/^refrun: stop \([^ ]*\) .* frame=\([0-9]*\) .*/ \1@\2/p' "$out/$seed.log" | tr -d '\n'
	echo
}

seed=$first
while [ "$seed" -le "$last" ]; do
	jobs=0
	while [ $jobs -lt 8 ] && [ "$seed" -le "$last" ]; do
		one "$seed" > "$out/result-$seed.txt" &
		seed=$((seed + 1)); jobs=$((jobs + 1))
	done
	wait
done
s=$first
while [ "$s" -le "$last" ]; do cat "$out/result-$s.txt"; s=$((s + 1)); done
