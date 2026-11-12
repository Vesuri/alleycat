#!/bin/bash
# make test-image: prove the runtime image (docs/runtime-image.md).
#  1. NTSC: the model built from the ATR equals the reference at $0400 and at $932D outside the
#     named OS ranges, and the loader's execution counts equal the reference's coverage.
#  2. PAL: the same, with other VBI timing.
#  3. Controls: each sabotage of the model fails the check.
set -u

root="$(cd "$(dirname "$0")/.." && pwd)"
atr="$root/ref/Alley_Cat_1983_Synapse_Software_US_k_file.atr"
t="$root/tmp/test-image"
stops="boot-loader,mover,game-entry"
fail=0
pass=0

ok() { pass=$((pass + 1)); echo "test-image: ok   $1"; }
bad() { fail=$((fail + 1)); echo "test-image: FAIL $1"; }

rm -rf "$t"
mkdir -p "$t"

for video in ntsc pal; do
	if ! REF_VIDEO=$video "$root/tools/atari800/ref_run.sh" "$t/$video" "$stops" - > "$t/$video-ref.log" 2>&1; then
		bad "$video reference run failed (see $t/$video-ref.log)"
	elif python3 "$root/tools/runtime_image.py" "$atr" "$t/$video" > "$t/$video.log" 2>&1; then
		ok "$video: the model equals the reference outside the named OS ranges"
	else
		bad "$video: the model differs from the reference (see $t/$video.log)"
	fi
done

for s in count+1 sector-off-by-one no-move no-push; do
	python3 "$root/tools/runtime_image.py" "$atr" "$t/ntsc" --sabotage "$s" > "$t/sabotage-$s.log" 2>&1; rc=$?
	if [ $rc -eq 1 ]; then
		ok "control: sabotage $s fails"
	else
		bad "control: sabotage $s exit $rc, expected 1 (see $t/sabotage-$s.log)"
	fi
done

echo "test-image: $pass passed, $fail failed"
[ $fail -eq 0 ] && [ $pass -eq 6 ]
