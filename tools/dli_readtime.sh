#!/bin/bash
# The DLIs' read instant (docs/translator-design.md T17): every tape on the reference with
# refrun's --trace readtime, which compares each memory read a DLI makes with the memory at the
# VBI's RTI before it, plus the DLIs' own stores since. Prints, over all tapes, each DLI
# instruction's reads and the differing ones, and the stores that made them differ (the last
# writer of the byte read).
# usage: dli_readtime.sh OUTDIR [NAME...]   (runs tools/atari800/ref_tapes.sh into OUTDIR)
set -u

root="$(cd "$(dirname "$0")/.." && pwd)"
[ $# -ge 1 ] || { echo "usage: dli_readtime.sh OUTDIR [NAME...]" >&2; exit 3; }
out="$1"; shift
REFRUN_OPTS="--trace readtime" "$root/tools/atari800/ref_tapes.sh" "$out" "$@" || exit 1

found=0
for d in "$out"/*/; do
	[ -f "$d/dli-reads.txt" ] || continue
	found=1
	cat "$d/dli-reads.txt"
done | awk '
	$1 == "dlis" { dlis += $2; next }
	$1 == "pc" { reads[$2] += $4; differ[$2] += $6 }
	END {
		for (p in reads) { tr += reads[p]; td += differ[p] }
		printf "readtime: %d DLIs, %d memory reads, %d differ from the instant\n", dlis, tr, td
		n = 0
		for (p in reads) if (differ[p]) line[n++] = p
		for (i = 0; i < n; i++) for (j = i + 1; j < n; j++) if (line[j] < line[i]) { t = line[i]; line[i] = line[j]; line[j] = t }
		for (i = 0; i < n; i++)
			printf "readtime: DLI read at %s: %d of %d differ\n", line[i], differ[line[i]], reads[line[i]]
	}'
cat "$out"/*/dli-reads.log 2>/dev/null | sed -n 's/.*writer=\$0*\([0-9A-F]*\)$/\1/p' | sort | uniq -c |
	sort -rn | awk '{ printf "readtime: last writer $%s: %d differing reads\n", $2, $1 }'
for d in "$out"/*/; do
	[ -f "$d/dli-reads.log" ] || continue
	if [ "$(wc -l < "$d/dli-reads.log")" -ge 200000 ]; then
		echo "readtime: $d's log is cut at 200,000 reads: the writers count only those"
	fi
done
