#!/bin/bash
# Run the reference tapes of reference/tapes.txt: ref_tapes.sh OUTDIR [NAME...]
# Each tape's dumps go to OUTDIR/NAME/ (docs/reference-loop.md). Exit 0 only if every tape
# reaches every state it lists. REFRUN_OPTS adds refrun options to every run (word-split),
# REF_VIDEO selects the video system as in ref_run.sh.
set -u

root="$(cd "$(dirname "$0")/../.." && pwd)"
[ $# -ge 1 ] || { echo "usage: ref_tapes.sh OUTDIR [NAME...]" >&2; exit 3; }
out="$1"; shift
mkdir -p "$out"
want=" $* "
rc=0
found=0
while read -r name input stops frames; do
	case "$name" in ''|'#'*) continue ;; esac
	[ "$want" = "  " ] || case "$want" in *" $name "*) ;; *) continue ;; esac
	found=$((found + 1))
	in="-"
	[ "$input" = "-" ] || in="$root/reference/input/$input"
	# shellcheck disable=SC2086
	if "$root/tools/atari800/ref_run.sh" "$out/$name" "$stops" "$in" --max-frames "$frames" \
		${REFRUN_OPTS:-} > "$out/$name.log" 2>&1; then
		echo "ref_tapes: $name ok ($(grep -c '^refrun: stop ' "$out/$name.log") states)"
	else
		echo "ref_tapes: $name FAILED (see $out/$name.log)"
		rc=1
	fi
done < "$root/reference/tapes.txt"
[ $found -gt 0 ] || { echo "ref_tapes: no tape named $*" >&2; exit 3; }
exit $rc
