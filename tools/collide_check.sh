#!/bin/bash
# make test-collide: the collision model's host build against atari800's collision reads on every
# tape (tests/collide_diff.py, docs/runtime.md "Collisions").
#  1. src/runtime/collide.cpp and present.cpp built for the host with tests/present_shim.cpp and
#     tests/collide_shim.cpp: build/collide/libcollide.dylib.
#  2. The reference: every tape of reference/tapes.txt to its last state with the io, irq and
#     dli traces, and the ram trace from a second run (OUTDIR/ref/TAPE).
#  3. tests/collide_diff.py on each tape: every collision read must match.
#  4. The control: HPOSP0 one colour clock right must make some read differ.
#  5. The plants: collide.cpp and present.cpp with one deliberate error each; each must fail on
#     some tape.
#  6. tests/pm_store_diff.py: rt_pm_store (entries.s) on the host 68000 core against collideKeep's
#     rule, and its plants, each of which must fail.
# Step 3's tapes run in parallel; the control and each plant run the tapes in order until one
# differs, and the plants and step 6 run as jobs (tools/jobs.sh), their lines printed in order.
# usage: collide_check.sh [OUTDIR]   (default tmp/collide)
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/tmp/collide}"
cd "$root" || exit 3
mkdir -p "$out/ref" build/collide
fail=0
ok() { echo "collide: ok   $1"; }
bad() { fail=1; echo "collide: FAIL $1"; }

build() { # build OUT COLLIDE PRESENT
	clang++ -std=c++17 -O1 -Wall -Wextra -Werror -shared -fPIC -include stdint.h \
		-Isrc/runtime "$2" "$3" tests/present_shim.cpp tests/collide_shim.cpp -o "$1"
}
build build/collide/libcollide.dylib src/runtime/collide.cpp src/runtime/present.cpp ||
	{ echo "collide: FAIL building the host library"; exit 1; }

# the reference, unless OUTDIR/ref/TAPE holds its traces and last state already
tapes=""
while read -r name input stops frames; do
	case "$name" in ''|'#'*) continue ;; esac
	tapes="$tapes $name"
	dir="$out/ref/$name"
	last="${stops##*,}"
	if [ -f "$dir/$last/ram.bin" ] && [ -f "$dir/ram.trace" ] && [ -f "$dir/io.log" ] &&
		[ -f "$dir/trace-dli.bin" ]; then continue; fi
	in="-"
	[ "$input" = "-" ] || in="$root/reference/input/$input"
	# refrun takes the ram and dli traces in separate runs (both use its RAM write hook); the
	# runs are deterministic (make test-ref), so the ram run's trace is the same run's
	REF_VIDEO=ntsc "$root/tools/atari800/ref_run.sh" "$dir" "$stops" "$in" --max-frames "$frames" \
		--trace io,irq,dli > "$dir.log" 2>&1 || { echo "collide: FAIL the reference of $name (see $dir.log)"; exit 1; }
	rm -rf "$dir-ram"
	REF_VIDEO=ntsc "$root/tools/atari800/ref_run.sh" "$dir-ram" "$stops" "$in" --max-frames "$frames" \
		--trace ram > "$dir-ram.log" 2>&1 || { echo "collide: FAIL the reference of $name (see $dir-ram.log)"; exit 1; }
	mv "$dir-ram/ram.trace" "$dir/ram.trace" && rm -rf "$dir-ram" "$dir-ram.log"
done < reference/tapes.txt

# diff_run NAME LIB [options]: every tape into OUTDIR/NAME.log; 0 when every tape ends ok, the
# tapes in parallel (with --expect-fail: when some tape differs, the tapes in order until one does)
diff_run() {
	local name="$1" lib="$2" log="$out/$1.log" t pids="" failed=0
	shift 2
	: > "$log"
	case " $* " in *" --expect-fail "*)
		for t in $tapes; do
			if python3 tests/collide_diff.py "$lib" "$out/ref/$t" "$@" >> "$log" 2>&1; then return 0; fi
		done
		return 1 ;;
	esac
	for t in $tapes; do
		python3 tests/collide_diff.py "$lib" "$out/ref/$t" "$@" > "$log.$t" 2>&1 &
		pids="$pids $!"
	done
	for t in $pids; do wait "$t" || failed=1; done
	for t in $tapes; do cat "$log.$t" >> "$log"; rm -f "$log.$t"; done
	[ $failed -eq 0 ]
}
if diff_run diff build/collide/libcollide.dylib; then
	grep '^collide: [a-z0-9-]*: [0-9]' "$out/diff.log"
	ok "every collision read on $(echo $tapes | wc -w | tr -d ' ') tapes matches atari800's"
else
	grep 'FAIL\|differ\|model' "$out/diff.log" | head -12
	bad "the model against atari800 (see $out/diff.log)"
fi
# the control: a shifted player
if diff_run control build/collide/libcollide.dylib --shift --expect-fail; then
	ok "control: HPOSP0 one colour clock right differs ($(grep -h '^collide: [a-z0-9-]*: [0-9]' "$out/control.log" | sed 's/.*reads (.*), \([0-9]*\) differ.*/\1/' | paste -sd+ - | bc) reads)"
else
	bad "control: HPOSP0 one colour clock right changes no read (see $out/control.log)"
fi

# plant NAME FILE OLD NEW: FILE (collide.cpp or present.cpp) with OLD (once) replaced by NEW must
# make some tape differ.
plant_run() {
	local src="$out/plant-$1.cpp" lib="$out/plant-$1.dylib" c=src/runtime/collide.cpp p=src/runtime/present.cpp
	local fixture=""
	if ! python3 - "$3" "$4" "src/runtime/$2" "$src" <<'PY'
import sys
old, new, src, dst = sys.argv[1:]
s = open(src).read()
if s.count(old) != 1:
    sys.exit(f"the plant's text occurs {s.count(old)} times")
open(dst, "w").write(s.replace(old, new))
PY
	then bad "plant $1: its text is not in $2 once"; return; fi
	if [ "$2" = collide.cpp ]; then c="$src"; else p="$src"; fi
	build "$lib" "$c" "$p" || { bad "plant $1 does not build"; return; }
	case "$1" in
		compact-note|compact-overflow) fixture=--compact ;;
		top-generation) fixture=--top-change ;;
		row-scan|shared-rows|pending-store|drained-rows) fixture=--row-cache ;;
	esac
	if [ -n "$fixture" ]; then
		if python3 tests/collide_diff.py "$lib" "$fixture" --expect-fail > "$out/plant-$1.log" 2>&1; then
			ok "plant $1 fails ($(tail -1 "$out/plant-$1.log"))"
		else
			bad "plant $1 (see $out/plant-$1.log)"
		fi
		return
	fi
	if diff_run "plant-$1" "$lib" --expect-fail; then
		ok "plant $1 fails ($(grep -h '^collide: [a-z0-9-]*: [0-9]' "$out/plant-$1.log" | sed 's/.*reads (.*), \([0-9]*\) differ.*/\1/' | paste -sd+ - | bc) reads differ)"
	else
		bad "plant $1 (see $out/plant-$1.log)"
	fi
}
. "$root/tools/jobs.sh"
job_init "$out/jobs" '^collide: FAIL'
plant() { job "plant-$1" plant_run "$@"; }
if python3 tests/collide_diff.py build/collide/libcollide.dylib --compact; then
	ok "compact DLI positions with and past the collision notes"
else
	bad "compact DLI positions"
fi
if python3 tests/collide_diff.py build/collide/libcollide.dylib --title-wait; then
	ok "the title collision stop and the first line after HITCLR"
else
	bad "the title collision stop or the first line after HITCLR"
fi
if python3 tests/collide_diff.py build/collide/libcollide.dylib --top-change; then
	ok "top changes invalidate the scan without losing the HITCLR boundary"
else
	bad "top changes or HITCLR within one frame"
fi
if python3 tests/collide_diff.py build/collide/libcollide.dylib --row-cache; then
	ok "common rows reflect a store interrupted by the VBI"
else
	bad "common rows or the pending PM store"
fi
plant compact-note present.cpp 'if (noted(kStepWrite, reg)) {' 'if (false && noted(kStepWrite, reg)) {'
plant compact-overflow collide.cpp 'uint8_t reg = st.writeReg();' 'uint8_t reg = st.reg;'
plant top-generation present.cpp 'if (noted(kStepWrite, reg))
            g_presentCollisionGeneration++;' 'if (false)
            g_presentCollisionGeneration++;'
plant keep collide.cpp 'rt_coll_valid[i] = 1;' 'return;'
plant row-ahead collide.cpp '(int16_t)(addr & 0xFF) > rt_coll_row' '(int16_t)(addr & 0xFF) > rt_coll_row + 1'
plant clear-keeps collide.cpp '    s_pp = 0;
    s_mp = 0;' '    (void)0;'
plant missile-bits collide.cpp '((d & 2) ? ones : 0) | ((d & 1) ? ones << w : 0)' '((d & 1) ? ones : 0) | ((d & 2) ? ones << w : 0)'
plant pp-pair collide.cpp 'read[q][bits] |= (uint8_t)(1 << p);' '(void)0;'
plant clip-lo collide.cpp 'kClockLo = 0x22' 'kClockLo = 0x30'
plant row-kept collide.cpp '(r[w] & ~s_keptMask[page][w]) | s_keptRows[page][w]' 'r[w]'
plant shared-rows collide.cpp 's_sharedValid &= (uint16_t)~kPagePairs.mask[page];' '(void)kPagePairs;'
plant pending-store collide.cpp 'rt_coll_dirty |= (uint8_t)(8u << (rt_pm_pending >> 8));' '(void)0;'
plant drained-rows present.cpp 'collide[k] |= marked;' '(void)collide;'
plant row-scan collide.cpp 'if (!*(const uint32_t*)p)' 'if (!*p)'
plant dirty-skip collide.cpp 'rt_coll_dirty = (uint8_t)(rt_coll_dirty | (1 << ((addr >> 8) & 7)));' '(void)0;'
plant choice-extents collide.cpp 'c.ext[0] == e[0] && c.ext[1] == e[1] && c.ext[2] == e[2] &&' ''
plant extent-narrow collide.cpp 'sc.xmax[n] + sc.width[n]' 'sc.xmax[n] + sc.width[n] / 2'
plant span-narrow collide.cpp 'width = kPlayerWidth[o.size->value & 3];' 'width = kPlayerWidth[o.size->value & 3] / 2;'
plant scan-hpos collide.cpp 'if (v > sc.xmax[reg])' 'if (v > sc.xmax[reg] + 64)'
plant run-pos collide.cpp 'int next = o.pos + 1 < o.posEnd ? o.pos[1].from : kLast;' 'int next = kLast;'
plant pm-before-vbi present.cpp 'line = c.shown ? 255 : kPresentFirst;' 'line = kPresentFirst;'
plant dli-placed present.cpp 's_tLine[i] + (s_tCycle[i] >= kDrawCycle ? 1 : 0)' 's_tLine[i] + 2'

# rt_pm_store on the host 68000 core, and its plants (each stops at its first failing case)
pm_store() {
	if python3 tests/pm_store_diff.py --tmp "$out" > "$out/pm-store.log" 2>&1; then
		ok "rt_pm_store: $(tail -2 "$out/pm-store.log" | head -1 | sed 's/^pm-store: //')"
	else
		tail -6 "$out/pm-store.log"
		bad "rt_pm_store on the host 68000 core (see $out/pm-store.log)"
	fi
}
pm_plant() {
	if python3 tests/pm_store_diff.py --tmp "$out" --plant "$1" --expect-fail > "$out/pm-store-$1.log" 2>&1; then
		ok "rt_pm_store plant $1 fails ($(tail -1 "$out/pm-store-$1.log" | sed 's/.*(\(.*\))/\1/'))"
	else
		bad "rt_pm_store plant $1 (see $out/pm-store-$1.log)"
	fi
}
job pm-store pm_store
for p in $(python3 -c 'import sys; sys.path.insert(0, "tests"); import pm_store_diff as P; print(" ".join(P.PLANTS))'); do
	job pm-store-$p pm_plant $p
done
job_wait || fail=1
exit $fail
