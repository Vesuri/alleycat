#!/bin/bash
# One reference run: verify the pinned ATR, copy it into a fresh output directory, run refrun.
# usage: ref_run.sh OUTDIR STOPS INPUT [refrun options...]   (docs/reference-loop.md)
# REF_VIDEO=ntsc|pal (default ntsc). Exit status is refrun's.
set -u

root="$(cd "$(dirname "$0")/../.." && pwd)"
[ $# -ge 3 ] || { echo "usage: ref_run.sh OUTDIR STOPS INPUT [refrun options...]" >&2; exit 3; }
out="$1"; stops="$2"; input="$3"; shift 3

atr_name="$(awk '{print $2}' "$root/manifest/originals.sha256")"
want="$(awk '{print $1}' "$root/manifest/originals.sha256")"
atr="$root/ref/$atr_name"
[ -f "$atr" ] || { echo "ref_run.sh: $atr missing (make fetch)" >&2; exit 3; }
got="$(shasum -a 256 "$atr" | cut -d' ' -f1)"
[ "$got" = "$want" ] || { echo "ref_run.sh: $atr has SHA-256 $got, manifest says $want" >&2; exit 3; }

rm -rf "$out"
mkdir -p "$out"
cp "$atr" "$out/disk.atr"
inopt=""
[ "$input" = "-" ] || inopt="--input"
# shellcheck disable=SC2086
"$root/build/atari800/refrun" --atr "$out/disk.atr" --out "$out" \
	--states "$root/reference/states.txt" --stop "$stops" \
	--config "$root/build/atari800/refrun.cfg" --video "${REF_VIDEO:-ntsc}" \
	${inopt:+$inopt "$input"} "$@"
