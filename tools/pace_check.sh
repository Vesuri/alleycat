#!/bin/bash
# make test-pace: the pacing rows and the guest clock (tests/pace_diff.py, docs/runtime.md
# "Pacing", docs/translator-design.md T15 and T16).
#  1. src/runtime/clock.cpp built for the host with tests/pace_shim.cpp: build/pace/libpace.dylib.
#  2. The boot tape to its play state: OUTDIR/ref/play/ram.bin, the alley's RAM.
#  3. tests/pace_diff.py: the rows against the translated loops they replace, on the host 68000
#     core, and the clock's functions against their definitions; must end "ok".
#  4. The plants: the runtime's pacing entries, the rows and clock.cpp with one deliberate error
#     each; each must fail.
#  5. tests/clock_entry_diff.py: entries.s's clock entries (CLOCK) on the host 68000 core, the VBI
#     masked around the C call in main code and INTENA untouched in a handler, and its plants.
#  6. tests/irq_entry_diff.py: rt_level12 with a VBI owed at each instruction boundary, and
#     rt_level3's head with INTENAR's master enable clear or set, and its plants.
# On the map's image captures (tmp/map/image), which translate.sh makes if they are missing.
# usage: pace_check.sh [OUTDIR]   (default tmp/pace)
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/tmp/pace}"
cd "$root" || exit 3
mkdir -p "$out" build/pace
fail=0
ok() { echo "pace: ok   $1"; }
bad() { fail=1; echo "pace: FAIL $1"; }

build() { # build OUT SOURCE
	clang++ -std=c++17 -O1 -Wall -Wextra -Werror -shared -fPIC -include stdint.h \
		-Isrc/runtime "$2" tests/pace_shim.cpp -o "$1"
}
build build/pace/libpace.dylib src/runtime/clock.cpp || { echo "pace: FAIL building the host library"; exit 1; }

img="$root/tmp/map/image"
if [ ! -f "$img/game-entry/ram.bin" ]; then
	bash tools/translate.sh gen > "$out/gen.log" 2>&1 || { echo "pace: FAIL the map (see $out/gen.log)"; exit 1; }
fi
ram="$out/ref/play/ram.bin"
if [ ! -f "$ram" ]; then
	"$root/tools/atari800/ref_run.sh" "$out/ref" play "$root/reference/input/boot.txt" \
		--max-frames 6000 > "$out/ref.log" 2>&1 || { echo "pace: FAIL the reference (see $out/ref.log)"; exit 1; }
fi

# diff NAME LIB [ARGS]: pace_diff.py, its last line
diff_run() {
	local name="$1" lib="$2"
	shift 2
	python3 tests/pace_diff.py "$img" "$lib" "$ram" --tmp "$out" "$@" > "$out/$name.log" 2>&1
}
if diff_run diff build/pace/libpace.dylib; then
	grep -v '^pace: ok' "$out/diff.log" | tail -4
	ok "the rows and the clock ($(tail -1 "$out/diff.log" | sed 's/.*(//; s/)//'))"
else
	cat "$out/diff.log" | tail -25
	bad "the rows and the clock (see $out/diff.log)"
fi

if python3 tests/clock_entry_diff.py --tmp "$out" > "$out/clock-entry.log" 2>&1; then
	ok "the clock's entries ($(tail -1 "$out/clock-entry.log" | sed 's/.*(//; s/)//'))"
else
	tail -12 "$out/clock-entry.log"
	bad "the clock's entries (see $out/clock-entry.log)"
fi
for p in handler unmask mask flag result; do
	if python3 tests/clock_entry_diff.py --tmp "$out" --plant "$p" --expect-fail > "$out/clock-entry-$p.log" 2>&1; then
		ok "clock entry plant $p fails ($(tail -1 "$out/clock-entry-$p.log" | sed 's/.*(//; s/)//'))"
	else
		bad "clock entry plant $p (see $out/clock-entry-$p.log)"
	fi
done

if python3 tests/irq_entry_diff.py --tmp "$out" > "$out/irq-entry.log" 2>&1; then
	ok "the interrupt entries ($(tail -1 "$out/irq-entry.log" | sed 's/.*(//; s/)//'))"
else
	tail -12 "$out/irq-entry.log"
	bad "the interrupt entries (see $out/irq-entry.log)"
fi
for p in order master; do
	if python3 tests/irq_entry_diff.py --tmp "$out" --plant "$p" --expect-fail > "$out/irq-entry-$p.log" 2>&1; then
		ok "interrupt entry plant $p fails ($(tail -1 "$out/irq-entry-$p.log" | sed 's/.*(//; s/)//'))"
	else
		bad "interrupt entry plant $p (see $out/irq-entry-$p.log)"
	fi
done

for p in room-bound alley-x wait-carry spin-window alley-turn room-pass fishbowl-256 \
	fishbowl-pass skip-counter skip-real skip-x skip-edge skip-cycles; do
	if diff_run "plant-$p" build/pace/libpace.dylib --cases 40 --plant "$p" --expect-fail; then
		ok "plant $p fails ($(tail -1 "$out/plant-$p.log" | sed 's/.*(//; s/)//'))"
	else
		bad "plant $p (see $out/plant-$p.log)"
	fi
done

# plant NAME OLD NEW: clock.cpp with OLD (which must occur once) replaced by NEW must fail.
plant() {
	local src="$out/plant-$1.cpp" lib="$out/plant-$1.dylib"
	local name="$1"
	if ! python3 - "$2" "$3" src/runtime/clock.cpp "$src" <<'PY'
import sys
old, new, src, dst = sys.argv[1:]
s = open(src).read()
if s.count(old) != 1:
    sys.exit(f"the plant's text occurs {s.count(old)} times")
open(dst, "w").write(s.replace(old, new))
PY
	then bad "plant $name: its text is not in clock.cpp once"; return; fi
	shift 3
	build "$lib" "$src" || { bad "plant $name does not build"; return; }
	if diff_run "plant-$name" "$lib" --cases 40 --expect-fail "$@"; then
		ok "plant $name fails ($(tail -1 "$out/plant-$name.log" | sed 's/.*(//; s/)//'))"
	else
		bad "plant $name (see $out/plant-$name.log)"
	fi
}
plant scale-high 'if (uh) {            // most' 'if (uh > 1) {            // most'
plant vcount41 'kAlleyVcount = 0x41' 'kAlleyVcount = 0x42'
plant alley-ceil 'if (alleyOffset<Regular>(t, step, j) < distance)' \
	'if (alleyOffset<Regular>(t, step, j) <= distance)' --alley-clock-only
plant alley-wrap 'distance = toWrap + kAlleyHit;' 'distance = kAlleyHit;' --alley-clock-only
plant vcount-half 'lineOfPhase(framePhase(t.cyc)) >> 1);' 'lineOfPhase(framePhase(t.cyc)) >> 2);'
plant phase-wrap 'phase < kFrame && cycles >= s_frameStart' 'phase < kFrame'
plant random-index 'sample >> (i & 7)' 'sample >> ((i + 1) & 7)'
plant random-wrap 't.cyc < s_polyEpoch || i >= kPoly17' 'i >= kPoly17'
plant random-reset 'return 0xFF;' 'return 0x00;'
plant pm-line 'presentPmWrite(line, f - line * kLine' 'presentPmWrite(line + 1, f - line * kLine'
plant col-line 'presentColWrite(line, f - line * kLine' 'presentColWrite(line + 1, f - line * kLine'
plant pm-vbi 'presentPmVbi(reg, value);
        return;' 'presentPmWrite(0, 0, reg, value);
        return;'
plant pm-dli 'if (g_inDli)
        return;
    if (g_inVbi) {' 'if (g_inVbi) {'
plant random-dli 'if (g_inVbi || g_inDli)
        return randomHandler();' 'if (g_inVbi)
        return randomHandler();'
plant lag-bound 'if (lag > (int32_t)kFrame) {' 'if (lag > (int32_t)(2 * kFrame)) {'
plant wait-k 'g_k16 = k16;
    g_pace.waits' 'g_pace.waits'
plant unpaced 'const uint16_t kPaced = 4;' 'const uint16_t kPaced = 5;'
plant wsync-line '+ kLine, 0};' '+ 2 * kLine, 0};'
plant vbi-wsync '    if (g_inVbi)
        return;
' ''
plant vbi-vcount 'rt_stop_service("VCOUNT read in the deferred VBI");' '(void)0;'
plant spin 'g_spinning = 1;' '(void)0;'
plant scale-sign 'cycles -= k16 << 16;' '(void)0;'
# the sound's record (O16): a handler's AUDC write, the channel, and the frame's end
plant sound-vbi 'if (g_inVbi || g_inDli)
        return;
    soundWrite' 'if (g_inDli)
        return;
    soundWrite'
plant sound-channel '((regval >> 8) - 0x21) >> 1)' '((regval >> 8) - 0x21) >> 2)'
plant fold-real '    g_vbiFold = g_guest.cyc;
    rt_coll_next = 0;
    g_realAtDelivery = realNow();
    if (s_vbisSinceWait < kPaced)
        s_vbisSinceWait++;
    else {
        g_guest = g_realAtDelivery;
        g_pace.unpaced++;
    }' '    rt_coll_next = 0;
    g_realAtDelivery = realNow();
    if (s_vbisSinceWait < kPaced)
        s_vbisSinceWait++;
    else {
        g_guest = g_realAtDelivery;
        g_pace.unpaced++;
    }
    g_vbiFold = g_guest.cyc;'
# the rates (T16 point 7)
plant pass-alley 'rt_passes[0]++;' 'rt_passes[0] += 2;'
plant rate-guest 's_rateGuest = g_guest;' 's_rateGuest = real;'
plant rate-stretch 'if (s_rateRow == (int16_t)row && s_vbisSinceWait < kPaced) {' 'if (s_vbisSinceWait < kPaced) {'
# the collision model's entries
plant coll-start 'guestAt(a5 - (uint16_t)(d6 + 4), g_k16), line, cycle);
    const char* why;' 'guestAt(a5 - (uint16_t)(d6 + 3), g_k16), line, cycle);
    const char* why;'
plant coll-next 'div16(n + k - 1, k);' 'div16(n, k);'
plant coll-fold 'g_vbiFold = g_guest.cyc;
    rt_coll_next = 0;' 'g_vbiFold = g_guest.cyc;'
plant coll-handler 'rt_stop_service("a store into PM memory in an interrupt handler (the collision model)");' '(void)0;'
exit $fail
