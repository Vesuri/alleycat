#!/bin/bash
# Search seeded random tapes on the a1200-030 setup for the screens they reach (item 24's route,
# docs/runtime.md "Input"): amiga_tape_search.sh OUTDIR FIRST LAST UNTIL [JOBS]
# Each seed's tape is tools/atari800/random_tape.py SEED UNTIL, run by tools/a500_tape.py through
# amiga/diag_run.sh with the room, message, life and title-again states until play+UNTIL+300
# vertical blanks. One line per seed: the vertical blank of each state reached after play, and
# "stopped" with the runtime stop's record if the program stopped (a finding, never a miss).
# JOBS runs at once (default 12), each on its own gdb port, from SEARCH_PORT (default 2950) up; a
# slot takes the next seed as soon as its run ends. Each run has SEARCH_DEADLINE seconds (default
# 900); a record without its "end" line is reported "no-end" (the harness or the run hung).
# The runs are FS-UAE's deterministic mode (DETERMINISTIC=1): without it, when the injected input
# lands depends on the host's timing, and two runs of one tape take different courses. With it
# they agree to the vertical blank, so a seed found here replays, with the same STOPS armed
# (tools/amiga_route.sh). OUTDIR must be inside the repository and have no space in its path
# below it.
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
[ $# -ge 4 ] || { echo "usage: amiga_tape_search.sh OUTDIR FIRST LAST UNTIL [JOBS]" >&2; exit 3; }
out="$1"; first="$2"; last="$3"; until="$4"; jobs="${5:-12}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
case "$out" in
"$root"/*) rel="${out#$root/}" ;;
*) echo "amiga-tape-search: OUTDIR must be inside the repository" >&2; exit 3 ;;
esac
port="${SEARCH_PORT:-2950}"
deadline="${SEARCH_DEADLINE:-900}"
stops="play,room-0,room-1,room-3,room-4,room-5,room-6,room-won,love-screen,oops,life-lost,game-over,title-again"

one() {   # seed, port
	local s="$1" p="$2" d="$out/s$1"
	rm -rf "$d"
	mkdir -p "$d"
	python3 "$root/tools/atari800/random_tape.py" "$s" "$until" > "$out/tape-$s.txt"
	# the tape's path is relative to reference/input/, the record's to amiga/
	( cd "$root/amiga" && DEBUG_PORT="$p" AMIGA_SETUP=a1200-030 FSUAE_RUN="../$rel/s$s/run" WARP=1 DETERMINISTIC=1 \
		JOY1_DEVICE=keyboard \
		DRIVER="python3 -u ../tools/a500_tape.py ../../$rel/tape-$s.txt $stops ../$rel/s$s/tape.txt --max-vbi $((until + 450))" \
		./diag_run.sh "$deadline" ) > "$d/diag.log" 2>&1
	printf 'seed %s' "$s"
	if [ -f "$d/tape.txt" ]; then
		sed -n 's/^reached \([^ ]*\) vblank=\([0-9]*\)/ \1@\2/p' "$d/tape.txt" |
			grep -v -E '^ (game-entry|title|play)@' | tr -d '\n'
		grep -q '^stopped' "$d/tape.txt" && printf ' %s' "$(grep '^stopped' "$d/tape.txt")"
		grep -q '^end ' "$d/tape.txt" || printf ' no-end'
	else
		printf ' no-record'
	fi
	echo
	rm -rf "$d/run"
}

# slots: the pid running on each port, or empty
slot=(); j=0; while [ $j -lt "$jobs" ]; do slot[$j]=""; j=$((j + 1)); done
s=$first
while [ "$s" -le "$last" ]; do
	j=0
	while [ $j -lt "$jobs" ] && [ "$s" -le "$last" ]; do
		if [ -z "${slot[$j]}" ] || ! kill -0 "${slot[$j]}" 2>/dev/null; then
			one "$s" $((port + j)) > "$out/result-$s.txt" &
			slot[$j]=$!
			s=$((s + 1))
		fi
		j=$((j + 1))
	done
	sleep 2
done
wait
s=$first
while [ "$s" -le "$last" ]; do cat "$out/result-$s.txt"; s=$((s + 1)); done
