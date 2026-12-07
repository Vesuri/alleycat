#!/bin/bash
# make test-route (docs/runtime.md, "Route"): the game's route on the a1200-030 setup, from the
# ATR's boot through the title into play, the rooms, a life lost, Oops!, game over and the title
# again, on seeded random tapes found on the target by tools/amiga_tape_search.sh (O18: the target
# plays its own course, so the reference's random tapes do not reach their rooms there). The table
# is tools/amiga_route_check.py's: each seed's tape is tools/atari800/random_tape.py SEED 3000,
# run by tools/a500_tape.py through amiga/diag_run.sh in FS-UAE's deterministic mode with the
# search's states armed, until its last state + 30 vertical blanks, then the quit. Then the
# verdicts, the speed and the pacing per tape, by tools/amiga_route_check.py. The tapes run at
# once, each on its own gdb port, from ROUTE_PORT up (by default 404 above the FS-UAE helpers'
# default for amiga/, past make test-input's four).
# usage: amiga_route.sh [OUTDIR]   (default tmp/amiga-route, inside the repository; the deadline is
# ROUTE_SECONDS, 600)
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
t="${1:-$root/tmp/amiga-route}"
rm -rf "$t"
mkdir -p "$t"
t="$(cd "$t" && pwd)"
case "$t" in
"$root"/*) rel="${t#$root/}" ;;
*) echo "amiga-route: OUTDIR must be inside the repository"; exit 3 ;;
esac
port="${ROUTE_PORT:-$((2749 + $(cd "$root/amiga" && pwd -P | tr -d '\n' | cksum | cut -d' ' -f1) % 400))}"
UNTIL=3000
# armed on every tape: tools/amiga_tape_search.sh's, so that the run stops where the search's did
STOPS="play,room-0,room-1,room-3,room-4,room-5,room-6,room-won,love-screen,oops,life-lost,game-over,title-again"
route="$(python3 "$root/tools/amiga_route_check.py" --list)" || exit 1
[ -n "$route" ] || { echo "amiga-route: FAIL the route table is empty"; exit 1; }

tape() {   # name, port, seed, last state
	local name="$1" p="$2" seed="$3" last="$4"
	mkdir -p "$t/$name"
	python3 "$root/tools/atari800/random_tape.py" "$seed" "$UNTIL" > "$t/$name/input.txt"
	# the tape's path is relative to reference/input/, the record's to amiga/
	( cd "$root/amiga" && DEBUG_PORT="$p" AMIGA_SETUP=a1200-030 FSUAE_RUN="../$rel/$name/run" \
		WARP=1 DETERMINISTIC=1 JOY1_DEVICE=keyboard \
		DRIVER="python3 -u ../tools/a500_tape.py ../../$rel/$name/input.txt $STOPS ../$rel/$name/tape.txt --limit $last+30 --max-vbi $((UNTIL + 450))" \
		./diag_run.sh "${ROUTE_SECONDS:-600}" ) > "$t/$name/diag.log" 2>&1
}

j=0
while read -r name seed last states; do
	tape "$name" $((port + j)) "$seed" "$last" &
	j=$((j + 1))
done <<EOF
$route
EOF
wait

python3 "$root/tools/amiga_route_check.py" "$t" | sed 's/^/amiga-route: /'
exit "${PIPESTATUS[0]}"
