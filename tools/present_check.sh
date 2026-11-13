#!/bin/bash
# make test-present: the presenter's host model against atari800's frames (tests/present_diff.py,
# docs/runtime.md "The presenter").
#  1. src/runtime/present.cpp built for the host with tests/present_shim.cpp:
#     build/present/libpresent.dylib.
#  2. The reference: refrun to the frame states present-loading and present-title, with the io
#     and irq traces the presenter's inputs are rebuilt from: OUTDIR/ref.
#  3. tests/present_diff.py on both states: each frame, the marks and the colours alone; must
#     end "ok".
#  4. The plants: present.cpp with one deliberate error each; each must fail.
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

ref="$out/ref"
if [ ! -f "$ref/present-title/frame.bin" ] || [ ! -f "$ref/irq.log" ]; then
	REF_VIDEO=ntsc "$root/tools/atari800/ref_run.sh" "$ref" "present-loading,present-title" - \
		--trace io,irq > "$out/ref.log" 2>&1 || { echo "present: FAIL the reference (see $out/ref.log)"; exit 1; }
fi

diff_run() { # NAME LIB [ARGS]
	name="$1"; lib="$2"; shift 2
	python3 tests/present_diff.py "$lib" "$ref" present-loading present-title "$@" > "$out/$name.log" 2>&1
}
if diff_run diff build/present/libpresent.dylib; then
	grep '^present: present-' "$out/diff.log"
	ok "the loading screen and the title ($(tail -1 "$out/diff.log" | sed 's/.*(//; s/)//'))"
else
	tail -8 "$out/diff.log"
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
		ok "plant $1 fails ($(tail -1 "$out/plant-$1.log" | sed 's/.*: //; s/)$//'))"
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
exit $fail
