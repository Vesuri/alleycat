#!/bin/bash
# make test-route (docs/runtime.md, "Route"): the route on AMIGA_SETUP (default a1200-030), from the
# ATR's boot through the title into play, a room, Oops!, a life lost, game over and the title
# again, steered closed loop by tools/a500_steer.py through amiga/diag_run.sh in FS-UAE's
# deterministic mode (O18: the driver reads the cat and the alley and reacts, so a runtime change,
# which moves RANDOM and with it the game's course, needs no new search). The goals are
# tools/amiga_route_check.py's table; then the verdicts, the speed and the pacing by
# tools/amiga_route_check.py. The gdb port is ROUTE_PORT (by default 404 above the FS-UAE
# helpers' default for amiga/, past make test-input's four).
# usage: amiga_route.sh [OUTDIR]   (default tmp/amiga-route, inside the repository; the deadline is
# ROUTE_SECONDS, 900)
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
setup="${AMIGA_SETUP:-a1200-030}"
echo "amiga-route: setup $setup"
route="$(python3 "$root/tools/amiga_route_check.py" --list)" || exit 1
[ -n "$route" ] || { echo "amiga-route: FAIL the route table is empty"; exit 1; }

while read -r name goals maxvbi; do
	mkdir -p "$t/$name"
	# the record's path is relative to amiga/
	( cd "$root/amiga" && DEBUG_PORT="$port" AMIGA_SETUP="$setup" FSUAE_RUN="../$rel/$name/run" \
		WARP=1 DETERMINISTIC=1 JOY1_DEVICE=keyboard \
		DRIVER="python3 -u ../tools/a500_steer.py $goals ../$rel/$name/tape.txt --max-vbi $maxvbi" \
		./diag_run.sh "${ROUTE_SECONDS:-900}" ) < /dev/null > "$t/$name/diag.log" 2>&1
done <<EOF
$route
EOF

python3 "$root/tools/amiga_route_check.py" "$t" | sed 's/^/amiga-route: /'
exit "${PIPESTATUS[0]}"
