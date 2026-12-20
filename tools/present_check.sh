#!/bin/bash
# make test-present: the presenter's host model against atari800's frames (tests/present_diff.py,
# docs/runtime.md "The presenter").
#  1. src/runtime/present.cpp built for the host with tests/present_shim.cpp:
#     build/present/libpresent.dylib.
#  2. The reference: refrun to the frame states present-loading and present-title (OUTDIR/ref), and
#     to the players' and missiles' states on their tapes (OUTDIR/ref-TAPE, TAPES below), with the
#     io, irq and dli traces the presenter's inputs are rebuilt from.
#  3. tests/present_diff.py: present-loading, present-title and each tape's states in full (each
#     frame, the marks and the colours alone); tests/dli_timing.py: every DLI of each run placed
#     by the timing model as atari800 places it, and the A500's share; each must end "ok".
#  4. tests/dli_record_diff.py: entries.s's dli_record, the DLIs' timed entries that append their
#     steps, on the host 68000 core against the library's rt_present_dli_w, and its plants;
#     tests/dli_replay_diff.py: entries.s's rt_dli_replay, the DLIs' cache, against its contract
#     (T17 point 5), and its plants; tests/dli_run_diff.py: entries.s's rt_dli_run, the DLIs that
#     replay in a run, against dliEvalTo's path, and its plants; tests/dli_table_diff.py: the table
#     handlers' tables (T17 point 1) against their generated code, and tests/dli_table_run_diff.py:
#     entries.s's rt_dli_table, the table DLIs, against their contract, each with its plants;
#     tests/col_entry_diff.py: entries.s's
#     colour entries (COLLATCH), main code's colour writes, against their contract, and its
#     plants; tests/access_entry_diff.py: entries.s's rt_keep and rt_pm_store, which append to
#     the access log, against its rule, and tests/access_log_diff.py: accesses.cpp's resolution
#     against each store's call made at once, each with its plants; tests/copper_template_diff.py and tests/place_cache_diff.py:
#     placeDlis' cache of the DLIs' bands against present.cpp built without it (PLACE_CACHE_OFF),
#     and its plants.
#  5. The plants: present.cpp with one deliberate error each; each must fail somewhere. A plant's
#     checks run in order until one finds it, and the tests of step 4 stop at the first failing
#     case. Step 3's checks run in parallel, steps 4 and 5 as jobs (tools/jobs.sh, CHECK_JOBS at
#     a time, 12 by default), their lines printed in order at the end.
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
		-Isrc/runtime "$2" tests/present_shim.cpp -o "$1" "${@:3}"
}
build build/present/libpresent.dylib src/runtime/present.cpp ||
	{ echo "present: FAIL building the host library"; exit 1; }

# the players' and missiles' states, the love screen's and the Oops! and Alas! messages' (main code's
# colour writes): tape, input script, states
# (reference/states.txt)
TAPES="attract:attract.txt:pm-attract keys:keys.txt:pm-keys random-106:random-106.txt:pm-106
random-121:random-121.txt:pm-121-wide,pm-121-miss,oops-121,pm-121-all,love-121-v0,love-121-v1,love-121-v3,love-121-v7,alas-121
random-275:random-275.txt:pm-275 random-347:random-347.txt:pm-347,pm-347-overlap,pm-347-weeds
random-438:random-438.txt:pm-438-dish,pm-438-mouse random-204:random-204.txt:pm-204-front"
# the presenter's own tapes, not in reference/tapes.txt (the every-tape suites do not run them),
# and their frame limits
OWN_TAPES="random-438:9500 random-204:5800"

reference() { # DIR STOPS INPUT [refrun options]: refrun with the traces, unless DIR holds its
	# last state already
	local dir="$1" stops="$2" input="$3" last="${2##*,}"
	shift 3
	if [ -f "$dir/$last/frame.bin" ] && [ -f "$dir/$last/pm.bin" ] && [ -f "$dir/irq.log" ] &&
		[ -f "$dir/trace-dli.bin" ] && python3 tests/dli_trace.py --has-keeps "$dir"; then
		return 0
	fi
	REF_VIDEO=ntsc "$root/tools/atari800/ref_run.sh" "$dir" "$stops" "$input" --trace io,irq,dli "$@" \
		> "$dir.log" 2>&1 || { echo "present: FAIL the reference (see $dir.log)"; exit 1; }
}
# the generated program's DLI handlers (tests/dli_gen.py) and its keep set (tests/keep_diff.py):
# on the map's images (tools/map.sh check makes them if missing), the program written once into
# OUTDIR/gen
map="$root/tmp/map"
img="$map/image"
if [ ! -f "$img/game-entry/ram.bin" ]; then
	"$root/tools/map.sh" check "$map" > "$out/map.log" 2>&1 ||
		{ echo "present: FAIL the map check (see $out/map.log)"; exit 1; }
fi
python3 -m translator.gen "$img" "$map/survey" --out "$out/gen" > "$out/gen.log" 2>&1 ||
	{ echo "present: FAIL the generation (see $out/gen.log)"; exit 1; }
ref="$out/ref"
reference "$ref" present-loading,present-title -
for t in $TAPES; do
	tape="${t%%:*}"; rest="${t#*:}"
	# the tape's frame limit (reference/tapes.txt)
	limit="$(awk -v t="$tape" '$1 == t { print $4 }' reference/tapes.txt)"
	for o in $OWN_TAPES; do [ "${o%%:*}" = "$tape" ] && limit="${o#*:}"; done
	[ -n "$limit" ] || { echo "present: FAIL tape $tape is in neither reference/tapes.txt nor OWN_TAPES"; exit 1; }
	reference "$out/ref-$tape" "${rest#*:}" "reference/input/${rest%%:*}" --max-frames "$limit"
done

# the checks against atari800, in order: present-loading and present-title, then each tape's pm
# states, each present_diff.py followed by its run's dli_timing.py; then on the copy path (O19,
# the shim's PRESENT_COPY=1) present-loading and present-title, and the keys tape's pm-keys, whose
# alley has HSCROL lines
checks=$((4 + 2 * $(echo $TAPES | wc -w)))
run_check() { # K LIB [options]: check K of 0 .. checks - 1
	local k="$1" lib="$2" i=2 t tape rest
	shift 2
	case $k in
	0) python3 tests/present_diff.py "$lib" "$ref" present-loading present-title --gen="$img" "$@"; return ;;
	1) python3 tests/dli_timing.py "$lib" "$ref" --gen="$img" "$@"; return ;;
	$((checks - 2))) PRESENT_COPY=1 python3 tests/present_diff.py "$lib" "$ref" present-loading \
		present-title --gen="$img" "$@"; return ;;
	$((checks - 1))) PRESENT_COPY=1 python3 tests/present_diff.py "$lib" "$out/ref-keys" pm-keys \
		--gen="$img" "$@"; return ;;
	esac
	for t in $TAPES; do
		tape="${t%%:*}"; rest="${t#*:}"
		if [ "$k" -eq $i ]; then
			python3 tests/present_diff.py "$lib" "$out/ref-$tape" $(echo "${rest#*:}" | tr , ' ') \
				--gen="$img" "$@"
			return
		fi
		if [ "$k" -eq $((i + 1)) ]; then
			python3 tests/dli_timing.py "$lib" "$out/ref-$tape" --gen="$img" "$@"; return
		fi
		i=$((i + 2))
	done
	return 2
}

# diff_run NAME LIB [--expect-fail]: the checks into OUTDIR/NAME.log. Without --expect-fail every
# check runs, in parallel, and each must pass. For a plant, try the matching frame or timing
# fixtures first, then the others if needed.
diff_run() {
	local name="$1" lib="$2" log="$out/$1.log" k=0 pids="" failed=0
	shift 2
	if [ $# -gt 0 ]; then
		: > "$log"
		case "$name" in
			plant-copy-all)
				for k in $((checks - 2)) $((checks - 1)); do
					if run_check "$k" "$lib" "$@" >> "$log" 2>&1; then return 0; fi
				done
				return 1 ;;
			plant-time-*) k=1 ;;
		esac
		local parity
		for parity in "$k" $((1 - k)); do
			for ((k = parity; k < checks - 2; k += 2)); do
				if run_check "$k" "$lib" "$@" >> "$log" 2>&1; then return 0; fi
			done
		done
		for k in $((checks - 2)) $((checks - 1)); do
			if run_check "$k" "$lib" "$@" >> "$log" 2>&1; then return 0; fi
		done
		return 1
	fi
	while [ $k -lt $checks ]; do
		run_check $k "$lib" > "$log.$k" 2>&1 &
		pids="$pids $!"
		k=$((k + 1))
	done
	for k in $pids; do wait "$k" || failed=1; done
	: > "$log"
	k=0
	while [ $k -lt $checks ]; do cat "$log.$k" >> "$log"; rm -f "$log.$k"; k=$((k + 1)); done
	return $failed
}
if diff_run diff build/present/libpresent.dylib; then
	grep '^present: present-\|^present: pm-\|^present: oops-\|^present: alas-\|^dli: [a-z0-9-]*: ' "$out/diff.log"
	ok "the loading screen, the title, the alley's, the rooms', the love screen's and the Oops! and Alas! frames, and every DLI ($(grep -c '^present: ok\|^dli: ok' "$out/diff.log") runs)"
else
	grep 'FAIL\|^present: [a-z-]*: ' "$out/diff.log" | head -12
	bad "the host model against atari800 (see $out/diff.log)"
fi

# The rest run as jobs (tools/jobs.sh), their lines printed in order at the end.
. "$root/tools/jobs.sh"
job_init "$out/jobs" '^present: FAIL'


# case_run NAME WHAT TEST [args]: a 68000 entry's test; case_plant NAME WHAT TEST --plant P: one
# of its plants, which must fail (the test stops at its first failing case)
case_run() {
	local name="$1" what="$2"
	shift 2
	if python3 "$@" > "$out/$name.log" 2>&1; then
		ok "$what ($(tail -1 "$out/$name.log" | sed 's/.*(//; s/)$//'))"
	else
		tail -4 "$out/$name.log"; bad "$what (see $out/$name.log)"
	fi
}
case_plant() {
	local name="$1" what="$2"
	shift 2
	if python3 "$@" --cases 1500 --expect-fail > "$out/$name.log" 2>&1; then
		ok "$what fails ($(tail -1 "$out/$name.log" | sed 's/.*(//; s/)$//'))"
	else
		bad "$what (see $out/$name.log)"
	fi
}
# the keeps (keep.cpp) against every DLI read of each run, and their plants on random-121's
keep_run() { # NAME REFDIR [--plant P --expect-fail]
	local name="$1" dir="$2"
	shift 2
	if python3 tests/keep_diff.py "$dir" --program "$out/gen/program.s" --tmp "$out" "$@" \
		> "$out/$name.log" 2>&1; then
		ok "keeps $name ($(tail -1 "$out/$name.log" | sed 's/^[^(]*(//; s/)$//; s/^keep: //'))"
	else
		tail -4 "$out/$name.log"; bad "keeps $name (see $out/$name.log)"
	fi
}
job keep-ref keep_run keep-ref "$ref"
for t in $TAPES; do
	job "keep-${t%%:*}" keep_run "keep-${t%%:*}" "$out/ref-${t%%:*}"
done
for p in $(python3 -c 'import sys; sys.path.insert(0, "tests"); import keep_diff as K; print(" ".join(K.PLANTS))'); do
	job "keep-plant-$p" keep_run "keep-plant-$p" "$out/ref-random-121" --plant "$p" --expect-fail
done
job access-entry case_run access-entry "rt_keep and rt_pm_store against the access log's rule" tests/access_entry_diff.py --tmp "$out"
for p in $(python3 -c 'import sys; sys.path.insert(0, "tests"); import access_entry_diff as A; print(" ".join(A.PLANTS))'); do
	job "access-entry-$p" case_plant "access-entry-$p" "access log entry plant $p" tests/access_entry_diff.py --tmp "$out" --plant "$p"
done
job access-log case_run access-log "the access log's resolution against each store's call at once" tests/access_log_diff.py --tmp "$out"
for p in $(python3 -c 'import sys; sys.path.insert(0, "tests"); import access_log_diff as A; print(" ".join(A.PLANTS))'); do
	job "access-log-$p" case_plant "access-log-$p" "access log resolution plant $p" tests/access_log_diff.py --tmp "$out" --plant "$p"
done
L=build/present/libpresent.dylib
job text-row case_run text-row "the mode 6/7 row writer on the 68000" tests/present_text_diff.py "$L" --tmp "$out"
for p in plane glyph; do
	job text-row-$p case_run "text-row-$p" "mode 6/7 row writer plant $p fails" \
		tests/present_text_diff.py "$L" --tmp "$out" --plant "$p" --expect-fail
done
job dli-record case_run dli-record "dli_record against rt_present_dli_w" tests/dli_record_diff.py $L
for p in run-max at-clamp count wsync-kind regs room dlis keep-d2 note-dma note-index note-full slow-count; do
	job dli-record-$p case_plant dli-record-$p "dli_record plant $p" tests/dli_record_diff.py $L --plant $p
done
job col-entry case_run col-entry "the colour entries (COLLATCH) against their contract" tests/col_entry_diff.py --tmp "$out"
for p in $(python3 -c 'import sys; sys.path.insert(0, "tests"); import col_entry_diff as K; print(" ".join(K.PLANTS))'); do
	job "col-entry-$p" case_plant "col-entry-$p" "COLLATCH plant $p" tests/col_entry_diff.py --tmp "$out" --plant "$p"
done
job dli-replay case_run dli-replay "rt_dli_replay against the cache's contract" tests/dli_replay_diff.py
for p in miss reads far-miss short-reach room nsteps copy latch regs at stores later-reads \
		later-hit later-keep later-lea noted-full noted-base noted-part noted-count keep-d2 random-kind \
		random-op random-keep random-at notes-limit notes-index; do
	job dli-replay-$p case_plant dli-replay-$p "rt_dli_replay plant $p" tests/dli_replay_diff.py --plant $p
done
job dli-run case_run dli-run "rt_dli_run against dliEvalTo's replay path" tests/dli_run_diff.py
for p in due line-clamp nmien handler handler-order top bound full stale-dli jump first count \
		entry dlis shown counted timing record retain-count retain-first retain-noted retain-record retain-copy; do
	job dli-run-$p case_plant dli-run-$p "rt_dli_run plant $p" tests/dli_run_diff.py --plant $p
done
job dli-table-run case_run dli-table-run "rt_dli_table against the table DLIs' contract" \
	tests/dli_table_run_diff.py
for p in $(python3 -c 'import sys; sys.path.insert(0, "tests"); import dli_table_run_diff as T; print(" ".join(T.PLANTS))'); do
	job dli-table-run-$p case_plant dli-table-run-$p "rt_dli_table plant $p" tests/dli_table_run_diff.py --plant $p
done
job dli-table case_run dli-table "the table handlers' tables against their generated code" \
	tests/dli_table_diff.py --gen="$img" --program "$out/gen/program.s"
for p in $(python3 -c 'import sys; sys.path.insert(0, "tests"); import dli_table_diff as T; print(" ".join(T.PLANTS))'); do
	job dli-table-$p case_plant dli-table-$p "table plant $p" tests/dli_table_diff.py --gen="$img" \
		--program "$out/gen/program.s" --plant $p
done

place_cache() {
	if python3 tests/place_cache_diff.py --tmp "$out" > "$out/place-cache.log" 2>&1; then
		ok "placeDlis' cache against the presenter without it ($(tail -1 "$out/place-cache.log" | sed 's/^[^(]*(//; s/)$//'))"
	else
		tail -4 "$out/place-cache.log"; bad "placeDlis' cache (see $out/place-cache.log)"
	fi
}
place_plant() {
	if python3 tests/place_cache_diff.py --tmp "$out" --plant "$1" --expect-fail \
		> "$out/place-cache-$1.log" 2>&1; then
		ok "placeDlis' cache plant $1 fails ($(tail -1 "$out/place-cache-$1.log" | sed 's/.*fails (//; s/;.*//'))"
	else
		bad "placeDlis' cache plant $1 (see $out/place-cache-$1.log)"
	fi
}
job place-cache place_cache
for p in walk first steps x0 entry overlap out-state merge frame-walk frame-ndli frame-entry \
		frame-first-n frame-first frame-x0 frame-order frame-steps frame-span refresh-range; do
	job place-cache-$p place_plant $p
done

job copper-template case_run copper-template "the Copper template against full emission" \
	tests/copper_template_diff.py --tmp "$out"
for p in offset mixed source compact-timing col-split col-layout split-gen position delay dlist-mark timing-key record-key copied-dlis copied-planes palette-current; do
	job copper-template-$p case_run "copper-template-$p" "Copper template plant $p fails" \
		tests/copper_template_diff.py --tmp "$out" --plant "$p" --expect-fail
done

# plant NAME OLD NEW [DEFINES [SITES]]: replace OLD at SITES occurrences in present.cpp.
plant_run() {
	local src="$out/plant-$1.cpp" lib="$out/plant-$1.dylib"
	if ! python3 - "$2" "$3" src/runtime/present.cpp "$src" "${5:-1}" <<'PY'
import sys
old, new, src, dst, sites = sys.argv[1:]
s = open(src).read()
if s.count(old) != int(sites):
    sys.exit(f"the plant's text occurs {s.count(old)} times")
open(dst, "w").write(s.replace(old, new))
PY
	then bad "plant $1: expected ${5:-1} site(s) in present.cpp"; return; fi
	build "$lib" "$src" ${4:+"$4"} || { bad "plant $1 does not build"; return; }
	if diff_run "plant-$1" "$lib" --expect-fail; then
		ok "plant $1 fails ($(grep -h -m1 'the plant fails' "$out/plant-$1.log" | sed 's/.*: //; s/)$//'))"
	else
		bad "plant $1 (see $out/plant-$1.log)"
	fi
}
plant() { job "plant-$1" plant_run "$@"; }
plant own-planes 's_own[in.line + r - kPresentFirst] = ++s_nown;' '(void)++s_nown;'
plant own-switch '            s_switchAt[s_nswitch++] = (uint8_t)(s + kPresentFirst);' '            s_switchAt[s_nswitch++] = (uint8_t)(s + kPresentFirst + 1);'
plant own-gen '        s_ownGen++;' '        (void)0;'
plant list-planes '        stale[k] = 0;' '        s_planesStale[0][k] = s_planesStale[1][k] = s_planesStale[2][k] = 0;'
plant copy-all '            s_own[s] = ++s_nown;' '            (void)0;'
plant pm-snap 's_pmBase = s_pmSnap;' 's_pmBase = rt_guest + 0xA000;'
plant pm-snap-marks 'marks[k >> 3] = 0xFF;' '(void)marks;'
plant pm-live-marks 's_pmBase = rt_guest + 0xA000;' 's_pmBase = s_pmSnapped ? s_pmSnap : rt_guest + 0xA000;'
plant pm-live-display 'display[byte] = 0xFF;' '(void)display;'
plant pm-pending-row 'pmMark(rt_pm_rows[page], (uint8_t)rt_pm_pending);' '(void)page;'
plant pm-list-rows 'for (auto& list : s_pmListRows)
                list[byte] |= bits;' 's_pmListRows[0][byte] |= bits;'
plant snap-unused 'if (snap.in == s_in && snap.frame == s_in->frame' 'if (false && snap.in == s_in && snap.frame == s_in->frame'
plant snap-remark 'rt_dirty[msAdd(key.ms, i) >> 3] = 0xFF;' '(void)0;'
plant screen-fetch 'if (keepPos(s, kDrawCycle) > pos) {' 'if (keepPos(s, kDrawCycle) > pos + 65536) {'
plant screen-shown 'if (!(r.in == &c && r.frame == c.frame))
            return true;' 'if (false && !(r.in == &c && r.frame == c.frame))
            return true;'
plant mode2-glyph 'p1[b] = (uint8_t)~g;' 'p1[b] = g;'
plant mode2-colour 'c[5] = (uint8_t)((c[3] & 0xF0) | (c[2] & 0x0F));' 'c[5] = (uint8_t)((c[2] & 0xF0) | (c[3] & 0x0F));' -DCOPPER_TEMPLATE_OFF
plant dli-line 's_dliAt[nextDli++] = (uint8_t)(line + h - 1);' 's_dliAt[nextDli++] = (uint8_t)(line + h);'
plant glyph-marks 'return set && set->dirty && (' 'return set && false && ('
plant recolour 'if (d || s_sigDliIrq != g_presentDliIrq || colDiffers(in))
        return kRecolour;' 'if (d || s_sigDliIrq != g_presentDliIrq || colDiffers(in))
        return kRebuild;'
plant band-colours 'int nb = cb < ce ? cb->line : kLast;' 'int nb = kLast;'
plant band-same 'if (regs[cb->reg] != value) {' 'if (regs[cb->reg] == value) {' -DCOPPER_TEMPLATE_OFF
plant split-repeat 'if (k < kColourRegs) {' 'if (k < kColourRegs && (col == s_colBand || (col - 1)->reg != r)) {'
plant colour-care 'for (uint16_t care = (uint16_t)(s_care & changed); care;' 'for (uint16_t care = (uint16_t)(s_care & changed & 0xFFFE); care;' -DCOPPER_TEMPLATE_OFF
plant reg-colours 'changed = (uint16_t)(changed | kRegColours.m[cb->reg - kColpm0]);' 'changed = (uint16_t)(changed | (kRegColours.m[cb->reg - kColpm0] & 0x003F));' -DCOPPER_TEMPLATE_OFF
plant reg-fifth 'for (int f = 0; f < 2; f++)' 'for (int f = 0; f < 1; f++)'
plant same-bands 'if (sameBands())
            s_keepGen = s_bandGen;' 'if (sameBands() || true)
            s_keepGen = s_bandGen;'
plant band-gen 's_bandGen++;' ';' '' 2
# Force a full placement so the fallback band comparison sees the last DLI's colour change.
plant same-bands-half 'for (uint16_t k = bandLongs(s_nband); k; k--)
        if (*a++ != *b++)' 'for (uint16_t k = bandLongs(s_nband) >> 1; k; k--)
        if (*a++ != *b++)' -DPLACE_CACHE_OFF
plant keep-bands-half 'for (uint16_t k = bandLongs(s_nband); k; k--)
        *to++ = *from++;' 'for (uint16_t k = bandLongs(s_nband) >> 1; k; k--)
        *to++ = *from++;'
plant convert-first 'for (uint8_t i = 0; i < n && !s_abort; i++)' 'for (uint8_t i = 1; i < n && !s_abort; i++)'
# players and missiles
plant pm-hstart 'const int kHstart = 40;' 'const int kHstart = 42;'
plant pm-colour 'kPlayerColour[4] = {1, 2, 1, 2};' 'kPlayerColour[4] = {2, 1, 2, 1};'
plant pm-fifth 'bool fifth = regs[kPrior] & 0x10;' 'bool fifth = false;' -DCOPPER_TEMPLATE_OFF
plant pm-missile-bits '((d & 2) ? ones << (16 - px) : 0)' '((d & 1) ? ones << (16 - px) : 0)'
plant pm-scan-missiles 'if (!(g0 | g1 | g2 | g3 | m)) {' 'if (!(g0 | g1 | g2 | g3)) {'
plant pm-double-half 'put(4, 3, (uint16_t)(c.ph[2] + 16), s_quad[g2 & 15]);' 'put(4, 3, (uint16_t)(c.ph[2] + 18), s_quad[g2 & 15]);'
plant pm-missile-drop 'put(t, (t & 1) ? 2 : 1, dh[n], dw[n]);' 'put(t, (t & 1) ? 2 : 1, dh[n], (uint16_t)(dw[n] & 0));'
plant pm-half-p3 'if ((halves & 0x10) && (used & 0x08)) {' 'if (false) {'
plant pm-half-missiles 'if (halves & 0x40) {' 'if (false) {'
plant pm-kept-moves 's_npos = keep.npos;' 's_npos = 0;'
plant pm-kept-dirty 'marked |= ((const Long*)dirty)[k];' 'marked &= ((const Long*)dirty)[k];'
plant pm-reuse-window 'if ((key & bit) && spriteInWindow(sp))' 'if (false && (key & bit) && spriteInWindow(sp))'
plant pm-main-cycle 'if (cycle >= kDrawCycle)
            line++;
        c.shown = 1;
    }' 'if (cycle >= kDrawCycle + 100)
            line++;
        c.shown = 1;
    }'
# main code's colour writes (presentColWrite, splitBands)
plant col-drop 'if (c.colPast)
        return;' 'if (true)
        return;'
plant col-cycle 'if (cycle >= kDrawCycle)
            line++;
        c.shown = 1;
        if (line >= kLast) {' 'if (cycle >= kDrawCycle + 100)
            line++;
        c.shown = 1;
        if (line >= kLast) {'
plant col-replace 'if (at >= 0 && at < c.ncol && c.col[at].line == line) {' 'if (false) {'
plant col-past '            c.colPast = 1;
            return;
        }
        line = kPresentFirst;' '            return;
        }
        line = kPresentFirst;'
plant col-sig 'bool colDiffers(const PresentInput& in)
{' 'bool colDiffers(const PresentInput& in)
{
    return false;'
# PRIOR $18: the players under PF0 and PF1 (maskSprites); prior18 draws it as $11
plant prior18 'if (c.prior == kPrior18) {' 'if (false) {'
plant mask-x 'uint16_t f = pf01(line, k->h - 0x80 - delay);' 'uint16_t f = pf01(line, k->h - 0x81 - delay);'
plant mask-keep '!keep.masked || (keep.planeGen == s_planeGen && s_npend == 0)' 'true'
plant mask-gen 'keep.planeGen == s_planeGen && s_npend == 0' 's_npend == 0'
# the DLIs' timing and placement
plant time-wsync 'kWsyncCycle = 106' 'kWsyncCycle = 105'
plant time-refresh 'kRefresh = 9' 'kRefresh = 8'
plant time-pm-dma 'if (dmactl & 0x08)
                x += 4;' 'if (dmactl & 0x08)
                x += 3;'
plant time-lms '((ir & 0x40) && mode != 0)' '((ir & 0x40) && mode == 0)'
plant time-before '{{8, 40, 16, 40}' '{{9, 40, 16, 40}'
plant time-scroll 'before = 16; load = 47 - (h >> 2);' 'before = 16; load = 47 - (h >> 1);'
plant time-halt 'if (halt && lim >= kWsyncCycle) {
                x = kWsyncCycle;' 'if (halt && lim >= kWsyncCycle) {
                x = kWsyncCycle + 1;'
plant place-draw 's_tLine[i] + (s_tCycle[i] >= kDrawCycle ? 1 : 0)' 's_tLine[i] + (s_tCycle[i] >= kDrawCycle ? 0 : 0)'
# HSCROL
plant scroll-chars 'off = 3 - (pt.hscrol >> 2);' 'off = 4 - (pt.hscrol >> 2);'
plant scroll-delay 'uint8_t d = (uint8_t)(2 * (hs & 3));' 'uint8_t d = (uint8_t)(hs & 3);'
plant delay-list 'if (d != above)' 'if (d != above && false)'
plant scroll-edge 'uint8_t m = (uint8_t)((1 << (2 * (pt.hscrol & 3))) - 1);' 'uint8_t m = 0xFF;'
# VSCROL
plant vscrol-first 'h -= vscrol;' '(void)0;'
plant vscrol-end 'h = vscrol + 1;' 'h = vscrol;'
plant vscrol-sig 'out[7] = regs[kVscrol];' 'out[7] = 0;'
plant vscrol-band 'if (b[i].reg == kVscrol && ((b[i].value ^ top[kVscrol]) & 15))' 'if (false)'
job_wait || fail=1
exit $fail
