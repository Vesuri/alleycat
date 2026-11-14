#!/bin/bash
# make test-os: the runtime's OS interrupt services (src/runtime/vbi.cpp: the VBI, SETVBV and the
# keyboard IRQ) against AltirraOS's ROM on the host 6502 core (tests/os_diff.py, docs/runtime.md
# "The VBI", "Input").
#  1. vbi.cpp built for the host with tests/os_shim.cpp: build/os/libos.dylib.
#  2. Every tape of reference/tapes.txt run to its named states (and game-entry; boot-loader on
#     the boot tape): their ram.bin dumps in OUTDIR/ref/TAPE/STATE/ are the corpus.
#  3. tests/os_diff.py over every dump: must end "ok".
#  4. The plants: vbi.cpp with one deliberate error each, built the same way; each must fail.
# usage: os_check.sh [OUTDIR]   (default tmp/os)
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/tmp/os}"
cd "$root" || exit 3
mkdir -p "$out" build/os
fail=0
ok() { echo "os: ok   $1"; }
bad() { fail=1; echo "os: FAIL $1"; }

build() { # build OUT SOURCE
	clang++ -std=c++17 -O1 -Wall -Wextra -Werror -shared -fPIC -include stdint.h \
		-Isrc/runtime "$2" tests/os_shim.cpp -o "$1"
}
build build/os/libos.dylib src/runtime/vbi.cpp || { echo "os: FAIL building the host library"; exit 1; }

names=""
pids=""
while read -r name input stops frames; do
	case "$name" in ''|'#'*) continue ;; esac
	in="-"
	[ "$input" = "-" ] || in="$root/reference/input/$input"
	all="game-entry,$stops"
	[ "$name" = boot ] && all="boot-loader,$all"
	"$root/tools/atari800/ref_run.sh" "$out/ref/$name" "$all" "$in" --max-frames "$frames" \
		> "$out/ref-$name.log" 2>&1 &
	names="$names $name"
	pids="$pids $!"
done < "$root/reference/tapes.txt"
set -- $pids
for name in $names; do
	wait "$1" || bad "reference $name (see $out/ref-$name.log)"
	shift
done
[ $fail -eq 0 ] || exit 1
if python3 tests/os_diff.py build/os/libos.dylib "$out/ref"; then ok "the services"; else bad "the services"; fi

# plant NAME OLD NEW: vbi.cpp with OLD (which must occur once) replaced by NEW must fail.
plant() {
	local src="$out/plant-$1.cpp" lib="$out/plant-$1.dylib"
	if ! python3 - "$2" "$3" src/runtime/vbi.cpp "$src" <<'PY'
import sys
old, new, src, dst = sys.argv[1:]
s = open(src).read()
if s.count(old) != 1:
    sys.exit(f"the plant's text occurs {s.count(old)} times")
open(dst, "w").write(s.replace(old, new))
PY
	then bad "plant $1: its text is not in vbi.cpp once"; return; fi
	build "$lib" "$src" || { bad "plant $1 does not build"; return; }
	if python3 tests/os_diff.py "$lib" "$out/ref" --cases 16 --expect-fail > "$out/plant-$1.log"; then
		ok "plant $1 fails ($(tail -1 "$out/plant-$1.log" | sed 's/.*(//; s/)//'))"
	else
		bad "plant $1 (see $out/plant-$1.log)"
	fi
}
plant carry '(in.p & kD) | 0x20)' '(in.p & kD) | 0x21)'
plant colours 'for (int k = 8; k >= 0; k--)
        chipWrite' 'for (int k = 8; k >= 1; k--)
        chipWrite'
plant timers 'r == kExpired ? 0x00 : 0xFF' 'r == kExpired ? 0xFF : 0x00'
plant critic 'if (guestRead(CRITIC) || (in.p & kI))' 'if (guestRead(CRITIC))'
plant setvbv 'r.x = 0x7C;' 'r.x = 0x7D;'
plant kbd-debounce 'if (a == guestRead(CH1) && guestRead(KEYDEL))' 'if (a == guestRead(CH1))'
plant kbd-attract 'guestWrite(ATRACT, 0x00);' 'guestWrite(ATRACT, 0x01);'
plant kbd-ack 'chipWrite(IRQEN, 0xBF);' 'chipWrite(IRQEN, 0x3F);'
plant kbd-break '"the keyboard IRQ: the BREAK IRQ is pending"' '"the keyboard IRQ: no POKEY IRQ source is pending"'
exit $fail
