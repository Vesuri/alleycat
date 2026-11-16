#!/bin/bash
# make test-present: the presenter's host model against atari800's frames (tests/present_diff.py,
# docs/runtime.md "The presenter").
#  1. src/runtime/present.cpp built for the host with tests/present_shim.cpp:
#     build/present/libpresent.dylib.
#  2. The reference: refrun to the frame states present-loading and present-title (OUTDIR/ref), and
#     to the players' and missiles' states on their tapes (OUTDIR/ref-TAPE, TAPES below), with the
#     io, irq and dli traces the presenter's inputs are rebuilt from.
#  3. tests/present_diff.py: present-loading, present-title and each tape's pm states in full (each
#     frame, the marks and the colours alone), the love screen's (VSCROL) as sprites alone
#     (--sprites); tests/dli_timing.py: every DLI of each run placed by the timing model as
#     atari800 places it, and the A500's share; each must end "ok".
#  4. tests/dli_record_diff.py: entries.s's dli_record, the DLIs' timed entries that append their
#     steps, on the host 68000 core against the library's rt_present_dli_w, and its plants;
#     tests/dli_replay_diff.py: entries.s's rt_dli_replay, the DLIs' cache, against its contract
#     (T17 point 5), and its plants; tests/dli_run_diff.py: entries.s's rt_dli_run, the DLIs that
#     replay in a run, against dliEvalTo's path, and its plants; tests/place_cache_diff.py:
#     placeDlis' cache of the DLIs' bands against present.cpp built without it (PLACE_CACHE_OFF),
#     and its plants.
#  5. The plants: present.cpp with one deliberate error each; each must fail somewhere.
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

# the players' and missiles' states: tape, input script, states in full, states as sprites alone
# (reference/states.txt)
TAPES="attract:attract.txt:pm-attract: keys:keys.txt:pm-keys: random-106:random-106.txt:pm-106:
random-121:random-121.txt:pm-121-wide,pm-121-miss:pm-121-all random-275:random-275.txt:pm-275:
random-347:random-347.txt:pm-347:"

reference() { # DIR STOPS INPUT [refrun options]: refrun with the traces, unless DIR holds its
	# last state already
	local dir="$1" stops="$2" input="$3" last="${2##*,}"
	shift 3
	if [ -f "$dir/$last/frame.bin" ] && [ -f "$dir/$last/pm.bin" ] && [ -f "$dir/irq.log" ] &&
		[ -f "$dir/trace-dli.bin" ]; then return 0; fi
	REF_VIDEO=ntsc "$root/tools/atari800/ref_run.sh" "$dir" "$stops" "$input" --trace io,irq,dli "$@" \
		> "$dir.log" 2>&1 || { echo "present: FAIL the reference (see $dir.log)"; exit 1; }
}
ref="$out/ref"
reference "$ref" present-loading,present-title -
for t in $TAPES; do
	tape="${t%%:*}"; rest="${t#*:}"
	# the tape's frame limit (reference/tapes.txt)
	limit="$(awk -v t="$tape" '$1 == t { print $4 }' reference/tapes.txt)"
	[ -n "$limit" ] || { echo "present: FAIL tape $tape is not in reference/tapes.txt"; exit 1; }
	states="${rest#*:}"; full="${states%%:*}"; spr="${states#*:}"
	reference "$out/ref-$tape" "$full${spr:+,$spr}" "reference/input/${rest%%:*}" --max-frames "$limit"
done

# diff_run NAME LIB [--expect-fail]: every check into OUTDIR/NAME.log; without --expect-fail each
# must pass, with it at least one must find the plant.
diff_run() {
	local name="$1" lib="$2" log="$out/$1.log" t tape rest found=1 failed=0
	shift 2
	python3 tests/present_diff.py "$lib" "$ref" present-loading present-title "$@" > "$log" 2>&1 &&
		found=0 || failed=1
	if python3 tests/dli_timing.py "$lib" "$ref" "$@" >> "$log" 2>&1; then found=0; else failed=1; fi
	for t in $TAPES; do
		tape="${t%%:*}"; rest="${t#*:}"; states="${rest#*:}"; full="${states%%:*}"; spr="${states#*:}"
		if python3 tests/present_diff.py "$lib" "$out/ref-$tape" $(echo "$full" | tr , ' ') \
			${spr:+--sprites "$spr"} "$@" >> "$log" 2>&1; then found=0; else failed=1; fi
		if python3 tests/dli_timing.py "$lib" "$out/ref-$tape" "$@" >> "$log" 2>&1; then
			found=0; else failed=1; fi
	done
	if [ $# -gt 0 ]; then return $found; fi
	return $failed
}
if diff_run diff build/present/libpresent.dylib; then
	grep '^present: present-\|^present: pm-\|^dli: [a-z0-9-]*: ' "$out/diff.log"
	ok "the loading screen, the title, the alley's and the rooms' frames, and every DLI ($(grep -c '^present: ok\|^dli: ok' "$out/diff.log") runs)"
else
	grep 'FAIL\|^present: [a-z-]*: ' "$out/diff.log" | head -12
	bad "the host model against atari800 (see $out/diff.log)"
fi

if python3 tests/dli_record_diff.py build/present/libpresent.dylib > "$out/dli-record.log" 2>&1; then
	ok "dli_record against rt_present_dli_w ($(tail -1 "$out/dli-record.log" | sed 's/.*(//; s/)$//'))"
else
	tail -4 "$out/dli-record.log"; bad "dli_record (see $out/dli-record.log)"
fi
for p in run-max at-clamp count wsync-kind regs room dlis keep-d2 note-dma note-index note-full slow-count; do
	if python3 tests/dli_record_diff.py build/present/libpresent.dylib --cases 1500 --plant "$p" \
		--expect-fail > "$out/dli-record-$p.log" 2>&1; then
		ok "dli_record plant $p fails ($(tail -1 "$out/dli-record-$p.log" | sed 's/.*(//; s/)$//'))"
	else
		bad "dli_record plant $p (see $out/dli-record-$p.log)"
	fi
done

if python3 tests/dli_replay_diff.py > "$out/dli-replay.log" 2>&1; then
	ok "rt_dli_replay against the cache's contract ($(tail -1 "$out/dli-replay.log" | sed 's/.*(//; s/)$//'))"
else
	tail -4 "$out/dli-replay.log"; bad "rt_dli_replay (see $out/dli-replay.log)"
fi
for p in reads room copy latch regs noted-full noted-base at stores keep-d2; do
	if python3 tests/dli_replay_diff.py --cases 1500 --plant "$p" --expect-fail \
		> "$out/dli-replay-$p.log" 2>&1; then
		ok "rt_dli_replay plant $p fails ($(tail -1 "$out/dli-replay-$p.log" | sed 's/.*(//; s/)$//'))"
	else
		bad "rt_dli_replay plant $p (see $out/dli-replay-$p.log)"
	fi
done

if python3 tests/dli_run_diff.py > "$out/dli-run.log" 2>&1; then
	ok "rt_dli_run against dliEvalTo's replay path ($(tail -1 "$out/dli-run.log" | sed 's/.*(//; s/)$//'))"
else
	tail -4 "$out/dli-run.log"; bad "rt_dli_run (see $out/dli-run.log)"
fi
for p in due nmien handler top bound full stale-dli jump first count entry; do
	if python3 tests/dli_run_diff.py --cases 1500 --plant "$p" --expect-fail \
		> "$out/dli-run-$p.log" 2>&1; then
		ok "rt_dli_run plant $p fails ($(tail -1 "$out/dli-run-$p.log" | sed 's/.*(//; s/)$//'))"
	else
		bad "rt_dli_run plant $p (see $out/dli-run-$p.log)"
	fi
done

if python3 tests/place_cache_diff.py --tmp "$out" > "$out/place-cache.log" 2>&1; then
	ok "placeDlis' cache against the presenter without it ($(tail -1 "$out/place-cache.log" | sed 's/^[^(]*(//; s/)$//'))"
else
	tail -4 "$out/place-cache.log"; bad "placeDlis' cache (see $out/place-cache.log)"
fi
for p in walk first steps x0 entry overlap out-state merge frame-walk frame-ndli frame-entry \
	frame-n frame-x0 frame-steps; do
	if python3 tests/place_cache_diff.py --tmp "$out" --plant "$p" --expect-fail \
		> "$out/place-cache-$p.log" 2>&1; then
		ok "placeDlis' cache plant $p fails ($(tail -1 "$out/place-cache-$p.log" | sed 's/.*fails (//; s/;.*//'))"
	else
		bad "placeDlis' cache plant $p (see $out/place-cache-$p.log)"
	fi
done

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
plant mode2-glyph 'p1[b] = (uint8_t)~g;' 'p1[b] = g;'
plant mode2-colour 'c[5] = (uint8_t)((c[3] & 0xF0) | (c[2] & 0x0F));' 'c[5] = (uint8_t)((c[2] & 0xF0) | (c[3] & 0x0F));'
plant dli-line 's_dliAt[nextDli++] = (uint8_t)(line + h - 1);' 's_dliAt[nextDli++] = (uint8_t)(line + h);'
plant glyph-marks 'return set && set->dirty && (' 'return set && false && ('
plant recolour 'return d ? kRecolour : kSame;' 'return d ? kRebuild : kSame;'
plant band-colours 'int nb = cu.next();' 'int nb = kLast;'
plant band-same 'regs[b->reg] == b->value))' 'regs[b->reg] != b->value))'
plant colour-care 'uint16_t care = all ? (uint16_t)0xFFFF : s_care;' 'uint16_t care = all ? (uint16_t)0xFFFF : (uint16_t)(s_care & 0xFFFE);'
plant same-bands 'if (!sameBands())' 'if (!sameBands() && false)'
plant same-bands-half 'for (uint16_t k = bandLongs(s_nband); k; k--)
        if (*a++ != *b++)' 'for (uint16_t k = bandLongs(s_nband) >> 1; k; k--)
        if (*a++ != *b++)'
plant keep-bands-half 'for (uint16_t k = bandLongs(s_nband); k; k--)
        *to++ = *from++;' 'for (uint16_t k = bandLongs(s_nband) >> 1; k; k--)
        *to++ = *from++;'
plant convert-first 'for (uint8_t i = 0; i < n && !s_abort; i++)' 'for (uint8_t i = 1; i < n && !s_abort; i++)'
# players and missiles
plant pm-hstart 'const int kHstart = 40;' 'const int kHstart = 42;'
plant pm-colour 'kPlayerColour[4] = {1, 2, 1, 2};' 'kPlayerColour[4] = {2, 1, 2, 1};'
plant pm-fifth 'bool fifth = regs[kPrior] & 0x10;' 'bool fifth = false;'
plant pm-missile-bits '((d & 2) ? ones << (16 - px) : 0)' '((d & 1) ? ones << (16 - px) : 0)'
plant pm-double-half 'put(4, 3, (uint16_t)(ph[2] + 16), s_quad[g2 & 15]);' 'put(4, 3, (uint16_t)(ph[2] + 18), s_quad[g2 & 15]);'
plant pm-kept-moves 's_npos = keep.npos;' 's_npos = 0;'
plant pm-kept-dirty 'if (keep.valid && !(keep.pm & 0xF8) && nsig == keep.nsig) {' 'if (keep.valid && nsig == keep.nsig) {'
plant pm-main-cycle 'if (cycle >= kDrawCycle)' 'if (cycle >= kDrawCycle + 100)'
# the DLIs' timing and placement
plant time-wsync 'kWsyncCycle = 106' 'kWsyncCycle = 105'
plant time-refresh 'kRefresh = 9' 'kRefresh = 8'
plant time-pm-dma 'if (dmactl & 0x08)
                x += 4;' 'if (dmactl & 0x08)
                x += 3;'
plant time-lms '((ir & 0x40) && mode != 0)' '((ir & 0x40) && mode == 0)'
plant time-before 'case 0: before = 8;' 'case 0: before = 9;'
plant time-scroll 'case 3: before = 16; load = 47 - (h >> 2);' 'case 3: before = 16; load = 47 - (h >> 1);'
plant time-halt 'if (halt && lim >= kWsyncCycle) {
                x = kWsyncCycle;' 'if (halt && lim >= kWsyncCycle) {
                x = kWsyncCycle + 1;'
plant place-draw 's_tLine[i] + (s_tCycle[i] >= kDrawCycle ? 1 : 0)' 's_tLine[i] + (s_tCycle[i] >= kDrawCycle ? 0 : 0)'
# HSCROL
plant scroll-chars 'off = 3 - (pt.hscrol >> 2);' 'off = 4 - (pt.hscrol >> 2);'
plant scroll-delay 'uint8_t d = (uint8_t)(2 * (hs & 3));' 'uint8_t d = (uint8_t)(hs & 3);'
plant delay-list 'if (d != above)' 'if (d != above && false)'
plant scroll-edge 'uint8_t m = (uint8_t)((1 << (2 * (pt.hscrol & 3))) - 1);' 'uint8_t m = 0xFF;'
exit $fail
