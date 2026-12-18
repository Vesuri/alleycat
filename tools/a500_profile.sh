#!/bin/bash
# make profile: the A500's cycles by surface in named scenes (tools/a500_profile.py,
# docs/open-work.md item 25), on the FS-UAE A500 setup, from the current build.
#   tools/a500_profile.sh [-o OUTDIR] [-n NAME] [SCENE...]   (default: title convert alley)
# Each scene runs amiga/diag_run.sh with tools/a500_profile.py as its driver, writes
# OUTDIR/NAME-SCENE.pkl.gz (the reduced profile) and OUTDIR/NAME-SCENE.txt (the run's records),
# and prints the report. NAME defaults to "base". Two runs of one build must report the same
# cycles at every PC: `tools/a500_profile.py same A B`.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
REPO=$(pwd)
OUTDIR="$REPO/tmp/profile"
NAME=base
while [ $# -gt 0 ]; do
	case "$1" in
	-o) OUTDIR="$2"; shift 2 ;;
	-n) NAME="$2"; shift 2 ;;
	*) break ;;
	esac
done
SCENES="${*:-title convert alley}"
mkdir -p "$OUTDIR"
OUTDIR="$(cd "$OUTDIR" && pwd)" || exit 1
[ -f amiga/out/AlleyCat.elf ] || { echo "profile: no amiga/out/AlleyCat.elf (make amiga)"; exit 1; }
rc=0
for s in $SCENES; do
	out="$OUTDIR/$NAME-$s.pkl.gz"
	rm -f "$out" "$OUTDIR/$NAME-$s.fields.csv"
	# diag_run.sh splits DRIVER into words: the output path (which may hold spaces) goes by
	# PROFILE_OUT
	( cd amiga && WARP=1 DETERMINISTIC="${DETERMINISTIC:-1}" JOY1_DEVICE=keyboard PROFILE_OUT="$out" \
		DRIVER="python3 -u ../tools/a500_profile.py drive $s" ./diag_run.sh 1800 \
		> "$OUTDIR/$NAME-$s.log" 2>&1 )
	if [ ! -f "$out" ]; then
		echo "profile: FAIL $s: no profile (see $OUTDIR/$NAME-$s.log, $OUTDIR/$NAME-$s.txt)"
		rc=1
		continue
	fi
	grep -E '^(start|profiled|stopped|missed|walk-centre|reached (pause|fence-approach))' "$OUTDIR/$NAME-$s.txt"
	python3 tools/a500_profile.py report "$out" || rc=1
done
exit $rc
