#!/bin/bash
# make test-sound: POKEY on Paula (docs/runtime.md, "The sound").
#  1. The oracle, atari800 7.2.1's mzpokeysnd.c (tests/pokey_oracle.c), and src/runtime/sound.cpp
#     with tests/sound_shim.cpp, built for the host: build/sound/liboracle.dylib, libsound.dylib.
#  2. tests/sound_divider.c: every AUDCTL, AUDF pair and channel's divider against the engine's,
#     and every window's Paula period the nearest.
#  3. tests/sound_diff.py sweep: every AUDF of each distortion on each channel and clock, and the
#     filtered channels; the model's stops counted.
#  4. The POKEY streams of every tape (reference/tapes.txt; refrun --trace pokey, atari800's
#     -pokeyrec, a record a frame) into OUTDIR/tapes, unless there already; tests/sound_diff.py
#     streams over all of them: every state the game makes, a stop a failure.
#  5. tests/sound_stream_diff.py: volume-only streams (O16), the eel shock's writes and random
#     frames, against the engine.
#  6. The plants: sound.cpp with one deliberate error each; each must fail the divider test, the
#     volume-only streams, the tapes' streams or the sweep, and stops at the first that finds it.
#  7. tests/audc_entry_diff.py: entries.s's AUDC entries (AUDCLATCH) on the host 68000 core, and
#     its plants.
# tests/sound_diff.py checks a run's states in parallel (--jobs, 12 by default).
# usage: sound_check.sh [OUTDIR]   (default tmp/sound)
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/tmp/sound}"
cd "$root" || exit 3
mkdir -p "$out" build/sound
fail=0
ok() { echo "sound: ok   $1"; }
bad() { fail=1; echo "sound: FAIL $1"; }

A=build/atari800/atari800-7.2.1/src
[ -f "$A/mzpokeysnd.c" ] || { echo "sound: FAIL $A/mzpokeysnd.c missing (make atari800)"; exit 1; }
clang -shared -fPIC -O2 -w -I"$A" -I"$A/.." tests/pokey_oracle.c -o build/sound/liboracle.dylib ||
	{ echo "sound: FAIL building the oracle"; exit 1; }
clang -O2 -w -I"$A" -I"$A/.." -c tests/pokey_oracle.c -o build/sound/oracle.o ||
	{ echo "sound: FAIL building the oracle"; exit 1; }
clang -O2 -Wall -Wextra -Werror -c tests/sound_divider.c -o build/sound/divider.o ||
	{ echo "sound: FAIL building the divider test"; exit 1; }

build() { # build DIR SOURCE: DIR/libsound.dylib and DIR/divider
	clang++ -std=c++17 -O2 -Wall -Wextra -Werror -shared -fPIC -include stdint.h -Isrc/runtime \
		"$2" tests/sound_shim.cpp -o "$1/libsound.dylib" &&
	clang++ -std=c++17 -O2 -Wall -Wextra -Werror -include stdint.h -Isrc/runtime -c "$2" \
		-o "$1/sound.o" &&
	clang++ -std=c++17 -O2 -Wall -Wextra -Werror -include stdint.h -Isrc/runtime -c \
		tests/sound_shim.cpp -o "$1/shim.o" &&
	clang++ build/sound/divider.o build/sound/oracle.o "$1/sound.o" "$1/shim.o" -o "$1/divider"
}
build build/sound src/runtime/sound.cpp || { echo "sound: FAIL building the model"; exit 1; }

# the streams: every tape with refrun's pokey trace
tapes="$out/tapes"
recs=()
while read -r name input stops frames; do
	case "$name" in ''|'#'*) continue ;; esac
	if [ ! -s "$tapes/$name/pokeyrec.dat" ]; then
		REFRUN_OPTS="--trace pokey" bash tools/atari800/ref_tapes.sh "$tapes" "$name" > /dev/null ||
			{ echo "sound: FAIL the reference tape $name (see $tapes/$name.log)"; exit 1; }
	fi
	recs[${#recs[@]}]="$tapes/$name/pokeyrec.dat"
done < reference/tapes.txt

# run_all NAME DIR [--expect-fail]: the divider test, the sweep and the streams into
# OUTDIR/NAME.log; without --expect-fail each must pass, with it one must find the plant.
run_all() {
	local name="$1" dir="$2" log="$out/$1.log" found=1 failed=0
	shift 2
	if "$dir/divider" > "$log" 2>&1; then :; else failed=1; found=0; fi
	if [ $# -gt 0 ] && [ $found -eq 0 ]; then return 0; fi
	if python3 tests/sound_stream_diff.py "$dir/libsound.dylib" build/sound/liboracle.dylib "$@" \
		>> "$log" 2>&1; then
		[ $# -gt 0 ] && found=0
	else
		failed=1
	fi
	if [ $# -gt 0 ] && [ $found -eq 0 ]; then return 0; fi
	if python3 tests/sound_diff.py "$dir/libsound.dylib" build/sound/liboracle.dylib streams \
		"${recs[@]}" "$@" >> "$log" 2>&1; then
		[ $# -gt 0 ] && found=0
	else
		failed=1
	fi
	if [ $# -gt 0 ] && [ $found -eq 0 ]; then return 0; fi
	if python3 tests/sound_diff.py "$dir/libsound.dylib" build/sound/liboracle.dylib sweep "$@" \
		>> "$log" 2>&1; then
		[ $# -gt 0 ] && found=0
	else
		failed=1
	fi
	if [ $# -gt 0 ]; then return $found; fi
	return $failed
}
if run_all check build/sound; then
	grep '^divider: ok\|^sound-stream: ok\|^sound: sweep:\|^sound: streams:' "$out/check.log"
	ok "the dividers, the volume-only streams, the sweep and the streams of every tape"
else
	grep 'FAIL\|^sound: state\|^sound-stream: ' "$out/check.log" | head -12
	bad "the model against atari800 (see $out/check.log)"
fi

# plant NAME OLD NEW: sound.cpp with OLD (which must occur once) replaced by NEW must fail.
plant() {
	local dir="$out/plant-$1"
	mkdir -p "$dir"
	if ! python3 - "$2" "$3" src/runtime/sound.cpp "$dir/sound.cpp" <<'PY'
import sys
old, new, src, dst = sys.argv[1:]
s = open(src).read()
if s.count(old) != 1:
    sys.exit(f"the plant's text occurs {s.count(old)} times")
open(dst, "w").write(s.replace(old, new))
PY
	then bad "plant $1: its text is not in sound.cpp once"; return; fi
	build "$dir" "$dir/sound.cpp" || { bad "plant $1 does not build"; return; }
	if run_all "plant-$1" "$dir" --expect-fail; then
		ok "plant $1 fails ($(grep -h 'FAIL\|^sound: state\|^sound-stream: [a-z]' "$out/plant-$1.log" |
			grep -v 'nothing differs' | head -1 | cut -c1-110))"
	else
		bad "plant $1 (see $out/plant-$1.log)"
	fi
}
plant divider-fast 'return fast ? (uint32_t)audf + 4' 'return fast ? (uint32_t)audf + 3'
plant divider-joined 'return x + 7;' 'return x + 6;'
plant period 'mul16(t, 64340)' 'mul16(t, 64339)'
plant ntsc-period 'return (uint16_t)(t + t);' 'return (uint16_t)(t + t + 1);'
plant ntsc-max 'return g_soundNtsc ? 32767 : 33069;' 'return g_soundNtsc ? 33069 : 33069;'
plant ntsc-beat 'return (uint16_t)div32(2 * ticks + windows / 2, windows);' 'return (uint16_t)div32(2 * ticks, windows);'
plant beat-pal 'uint32_t f = mul16((uint16_t)q, 64340)' 'uint32_t f = mul16((uint16_t)q, 64339)'
plant poly4-sense 's_poly4[i] = (uint8_t)(~p & 1);' 's_poly4[i] = (uint8_t)(p & 1);'
plant poly5-taps '((p >> 2) ^ (p >> 4))' '((p >> 1) ^ (p >> 4))'
plant poly17-taps '((r >> 11) ^ (r >> 16))' '((r >> 10) ^ (r >> 16))'
plant gate-early '    uint8_t p5v = s_poly5[p5];
    switch' '    uint8_t p5v = s_poly5[p5];
    g.t1 = p5v;
    switch'
plant hp-latch-first '        if (!g.cdo) {
            genEvent(g);
            g.cdo = g.d;
        }
        if (!g.cdc) {
            g.t3 = g.t2;
            g.cdc = g.dc;
        }' '        if (!g.cdc) {
            g.t3 = g.t2;
            g.cdc = g.dc;
        }
        if (!g.cdo) {
            genEvent(g);
            g.cdo = g.d;
        }'
plant pure-phase 'pair[0] = (int8_t)(c >> 1 ? -amp : amp);' 'pair[0] = (int8_t)amp;'
plant volume 'const uint8_t kVolume[16] = {0, 4, 9, 13, 17, 21, 26, 30,' 'const uint8_t kVolume[16] = {0, 4, 9, 13, 17, 21, 26, 31,'
plant noise-scale '0,  256, 181, 148,' '0,  256, 256, 148,'
plant noise-table 'g_sound.noise[i] = poly17((uint32_t)i) ? 127 : -127;' 'g_sound.noise[i] = (i & 1) ? 127 : -127;'
plant gated-ungated '            if (t1)
                t2 = poly17(bit++);' '            (void) t1;
            t2 = poly17(bit++);'
plant gated-stride 'v.chip = g_sound.gatedChip + mul16(s, kSoundGated);' 'v.chip = g_sound.gatedChip + mul16(s ? s - 1 : 30, kSoundGated);'
# the high-pass pure tone's fast path and the beat loops (O13)
plant hp-clock-first '            if (!cdo) {
                x ^= 1;
                cdo = d;
            }
            if (!cdc) {
                x = 0;
                cdc = dc;
            }' '            if (!cdc) {
                x = 0;
                cdc = dc;
            }
            if (!cdo) {
                x ^= 1;
                cdo = d;
            }'
plant hp-start-parity 'uint8_t x = (uint8_t)((qo - div32(t0 - pc, d)) & 1);' 'uint8_t x = (uint8_t)(qo & 0);'
plant beat-slip 'uint32_t s = e < up ? e : up;
        if (s <= b.slip) {' 'uint32_t s = e + 0 * up;
        if (s <= b.slip) {'
plant beat-start 'uint32_t half = fast >> 1, best' 'uint32_t half = fast >> 2, best'
plant beat-period 'uint32_t f = mul16((uint16_t)q, 64340)' 'uint32_t f = mul16((uint16_t)q, 64000)'
plant beat-bound 'const uint16_t kBeat = 128;' 'const uint16_t kBeat = 96;'
# volume-only (O16): the streams' windows, their span, the record and the stop
plant stream-scale 'b[i] = sampleOf(sum, 15 * kMinWindow);' 'b[i] = sampleOf(sum, 16 * kMinWindow);'
plant stream-tick '            sum += mul16(streamLevel(audc), (uint16_t)(w.t - cur));
            cur = w.t;' '            sum += mul16(streamLevel(audc), (uint16_t)(w.t + 1 - cur));
            cur = w.t + 1;'
plant stream-cap 'const uint32_t kStreamTicks = 29868;' 'const uint32_t kStreamTicks = 29869;'
plant stream-short '        n = 2;' '        n = 4;'
plant stream-start 'uint8_t audc = s_startAudc[c];' 'uint8_t audc = 0x10;'
plant stream-drop '        s_from = old.t;
' ''
plant stream-ring 's_head = (uint16_t)((s_head + 1) & (kLog - 1));' 's_head = (uint16_t)(s_head & (kLog - 1));'
plant stream-latch '        s_startAudc[c] = pokey[c * 2 + 1];
' ''
plant stream-next '    s_from = g_guest.cyc;' '    s_from = g_vbiFold;'
plant stream-constant ' || s_constant[c] != streamLevel(last)' ''
plant stream-write '    s_count++;
    g_soundVo = 1;' '    s_count++;'
plant stream-fast '    g_soundVo = vo;' '    g_soundVo = (uint8_t)(vo & 0);'
plant stream-interrupt 'if ((audc & 0x10) && audc != last)' 'if ((audc & 0x10) && audc != last && false)'

# the AUDC entries on the host 68000 core
if python3 tests/audc_entry_diff.py --tmp "$out" > "$out/audc-entry.log" 2>&1; then
	ok "the AUDC entries ($(tail -1 "$out/audc-entry.log" | sed 's/.*(//; s/)//'))"
else
	tail -12 "$out/audc-entry.log"
	bad "the AUDC entries (see $out/audc-entry.log)"
fi
for p in new old handler order unmask index a5 d1 flag; do
	if python3 tests/audc_entry_diff.py --tmp "$out" --plant "$p" --expect-fail > "$out/audc-entry-$p.log" 2>&1; then
		ok "AUDC entry plant $p fails ($(tail -2 "$out/audc-entry-$p.log" | head -1 | cut -c1-90))"
	else
		bad "AUDC entry plant $p (see $out/audc-entry-$p.log)"
	fi
done
exit $fail
