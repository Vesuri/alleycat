#!/bin/bash
# make test-present: the presenter's host model against atari800's frames (tests/present_diff.py,
# docs/runtime.md "The presenter").
#  1. src/runtime/present.cpp built for the host with tests/present_shim.cpp:
#     build/present/libpresent.dylib.
#  2. The reference: refrun to the frame states present-loading and present-title (OUTDIR/ref), and
#     to the players' and missiles' states on their tapes (OUTDIR/ref-TAPE, TAPES below), with the
#     io and irq traces the presenter's inputs are rebuilt from.
#  3. tests/present_diff.py: present-loading and present-title in full (each frame, the marks and
#     the colours alone), and each tape's pm states as sprites alone (--sprites); each must end
#     "ok".
#  4. The plants: present.cpp with one deliberate error each; each must fail somewhere.
# usage: present_check.sh [OUTDIR]   (default tmp/present)
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/tmp/present}"
cd "$root" || exit 3
mkdir -p "$out" build/present
fail=0
ok() { echo "present: ok   $1"; }
bad() { fail=1; echo "present: FAIL $1"; }

build() { # build OUT SOURCE
	clang++ -std=c++17 -O1 -Wall -Wextra -Werror -shared -fPIC -include stdint.h \
		-Isrc/runtime "$2" tests/present_shim.cpp -o "$1"
}
build build/present/libpresent.dylib src/runtime/present.cpp ||
	{ echo "present: FAIL building the host library"; exit 1; }

# the players' and missiles' states: tape, input script, states (reference/states.txt)
TAPES="attract:attract.txt:pm-attract keys:keys.txt:pm-keys random-106:random-106.txt:pm-106
random-121:random-121.txt:pm-121-wide,pm-121-miss,pm-121-all random-275:random-275.txt:pm-275
random-347:random-347.txt:pm-347"

reference() { # DIR STOPS INPUT [refrun options]: refrun with the traces, unless DIR holds its
	# last state already
	local dir="$1" stops="$2" input="$3" last="${2##*,}"
	shift 3
	if [ -f "$dir/$last/frame.bin" ] && [ -f "$dir/$last/pm.bin" ] && [ -f "$dir/irq.log" ]; then return 0; fi
	REF_VIDEO=ntsc "$root/tools/atari800/ref_run.sh" "$dir" "$stops" "$input" --trace io,irq "$@" \
		> "$dir.log" 2>&1 || { echo "present: FAIL the reference (see $dir.log)"; exit 1; }
}
ref="$out/ref"
reference "$ref" present-loading,present-title -
for t in $TAPES; do
	tape="${t%%:*}"; rest="${t#*:}"
	# the tape's frame limit (reference/tapes.txt)
	limit="$(awk -v t="$tape" '$1 == t { print $4 }' reference/tapes.txt)"
	[ -n "$limit" ] || { echo "present: FAIL tape $tape is not in reference/tapes.txt"; exit 1; }
	reference "$out/ref-$tape" "${rest#*:}" "reference/input/${rest%%:*}" --max-frames "$limit"
done

# diff_run NAME LIB [--expect-fail]: every check into OUTDIR/NAME.log; without --expect-fail each
# must pass, with it at least one must find the plant.
diff_run() {
	local name="$1" lib="$2" log="$out/$1.log" t tape rest found=1 failed=0
	shift 2
	python3 tests/present_diff.py "$lib" "$ref" present-loading present-title "$@" > "$log" 2>&1 &&
		found=0 || failed=1
	for t in $TAPES; do
		tape="${t%%:*}"; rest="${t#*:}"
		if python3 tests/present_diff.py "$lib" "$out/ref-$tape" --sprites "${rest#*:}" "$@" \
			>> "$log" 2>&1; then found=0; else failed=1; fi
	done
	if [ $# -gt 0 ]; then return $found; fi
	return $failed
}
if diff_run diff build/present/libpresent.dylib; then
	grep '^present: present-\|^present: pm-' "$out/diff.log"
	ok "the loading screen, the title and the players' and missiles' states ($(grep -c '^present: ok' "$out/diff.log") runs)"
else
	grep 'FAIL\|^present: [a-z-]*: ' "$out/diff.log" | head -12
	bad "the host model against atari800 (see $out/diff.log)"
fi

# plant NAME OLD NEW: present.cpp with OLD (which must occur once) replaced by NEW must fail.
plant() {
	local src="$out/plant-$1.cpp" lib="$out/plant-$1.dylib"
	if ! python3 - "$2" "$3" src/runtime/present.cpp "$src" <<'PY'
import sys
old, new, src, dst = sys.argv[1:]
s = open(src).read()
if s.count(old) != 1:
    sys.exit(f"the plant's text occurs {s.count(old)} times")
open(dst, "w").write(s.replace(old, new))
PY
	then bad "plant $1: its text is not in present.cpp once"; return; fi
	build "$lib" "$src" || { bad "plant $1 does not build"; return; }
	if diff_run "plant-$1" "$lib" --expect-fail; then
		ok "plant $1 fails ($(grep -h -m1 'the plant fails' "$out/plant-$1.log" | sed 's/.*: //; s/)$//'))"
	else
		bad "plant $1 (see $out/plant-$1.log)"
	fi
}
plant mode2-glyph 'p1[i] = (uint8_t)~g;' 'p1[i] = g;'
plant mode2-colour 'c[5] = (uint8_t)((c[3] & 0xF0) | (c[2] & 0x0F));' 'c[5] = (uint8_t)((c[2] & 0xF0) | (c[3] & 0x0F));'
plant dli-line 's_dliAt[nextDli] = (uint8_t)(line + h - 1);' 's_dliAt[nextDli] = (uint8_t)(line + h);'
plant glyph-marks '!(set && set->dirty && ' '!(set && false && '
plant recolour 'return d ? kRecolour : kSame;' 'return d ? kRebuild : kSame;'
plant convert-first 'for (uint8_t i = 0; i < n; i++)' 'for (uint8_t i = 1; i < n; i++)'
# players and missiles
plant pm-hstart '(uint16_t)(2 * s_seg[n][seg[n]].value + 32)' '(uint16_t)(2 * s_seg[n][seg[n]].value + 34)'
plant pm-colour 'uint8_t colour = (uint8_t)(1 + (n & 1));' 'uint8_t colour = (uint8_t)(2 - (n & 1));'
plant pm-fifth 'bool fifth = regs[kPrior] & 0x10;' 'bool fifth = false;'
plant pm-missile-bits '((d & 2) ? ones << (16 - px) : 0)' '((d & 1) ? ones << (16 - px) : 0)'
plant pm-double-half '(uint16_t)(h + 16), s_quad[g[n] & 15]' '(uint16_t)(h + 18), s_quad[g[n] & 15]'
plant pm-dli-line 's_dliAt[w.dli] + 1 + w.line' 's_dliAt[w.dli] + 2 + w.line'
plant pm-dli-wsync 's_dliAt[w.dli] + 1 + w.line' 's_dliAt[w.dli] + 1'
plant pm-main-cycle 'dli == kPresentMain && cycle >= kDrawCycle' 'dli == kPresentMain && cycle >= kDrawCycle + 100'
exit $fail
