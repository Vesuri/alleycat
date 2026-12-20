#!/bin/bash
# make test-amiga's launch checks: amiga/run.sh boots an executable on the A500 setup, headless and
# in warp (WINDOW=none WARP=1), and the startup-sequence writes its return code to dh1/quit.txt
# and its output to dh1/out.txt (docs/amiga-build.md, docs/runtime.md).
#  1. The build refuses a disk that is not the pinned ATR before it takes the machine (O8): with
#     no AlleyCat.atr, and with the ATR one byte changed, it must say so and return 20.
#  2. The return code reaches DOS: a plant program whose main returns 5 must write "rc 5".
#  3. The stop path: a plant that takes the machine and runs guest code calling an entry that is
#     not built (gtia_w_grafp0, with A = $42) must get that stop with A in its record, give the
#     machine back and return 10.
#  4. The executable cut in half must fail to load (not rc 0, and not a timeout).
#  5. The quit: the build with QUITAFTER=100 quits from the VBI, during the boot, with "quit:" in
#     its output and return code 0.
#  6. The caches over the code the runtime writes (Takeover.cpp's codeWritten): on the a1200-060
#     setup, whose 68060 caches instructions and copies data back, the build with QUITAFTER=2400
#     quits from the title with the DLIs' cache replaying; the control, the build with
#     codeWritten's flush taken out, freezes there (a timeout within QUIT_CONTROL_SECONDS, 40).
# tools/amiga_boot.sh checks the run with the right disk. Each run has its own FSUAE_RUN under
# OUTDIR, and only the emulator a run recorded is stopped.
# usage: amiga_quit.sh [OUTDIR]   (default tmp/amiga-quit; the deadline is QUIT_SECONDS, 90)
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
amiga="$root/amiga"
out="${1:-$root/tmp/amiga-quit}"
deadline="${QUIT_SECONDS:-90}"
cd "$amiga" || exit 3
. ./env.sh
. "$FSUAE_COMMON"
rm -rf "$out"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
case "$out" in
"$root"/*) rel="../${out#$root/}" ;;
*) echo "amiga-quit: OUTDIR must be inside the repository"; exit 3 ;;
esac
exe="$amiga/out/AlleyCat"
[ -f "$exe" ] || { echo "amiga-quit: FAIL no $exe (make amiga first)"; exit 1; }

# The controls' executables, linked from the build's own runtime objects.
mkdir -p "$out/plants"
printf 'int main()\n{\n    return 5;\n}\n' > "$out/plants/rc5.cpp"
m68k-amiga-elf-gcc -m68000 -msoft-float -O2 -nostdlib -ffunction-sections -c \
	-o "$out/plants/rc5.o" "$out/plants/rc5.cpp" &&
m68k-amiga-elf-gcc -m68000 -msoft-float -nostdlib -Wl,--emit-relocs,--gc-sections,-Ttext=0 \
	obj/GCCRuntime.o "$out/plants/rc5.o" obj/gcc8_c_support.o obj/gcc8_a_support.o -o "$out/plants/rc5.elf" &&
elf2hunk "$out/plants/rc5.elf" "$out/plants/rc5" -s > /dev/null ||
	{ echo "amiga-quit: FAIL building the rc 5 plant"; exit 1; }
cat > "$out/plants/stop_entry.s" <<'S'
	xref	gtia_w_grafp0
	xdef	plant_entry
	section	.text,code
plant_entry:
	moveq	#$42,d0
	move.b	d0,d7
	jsr	gtia_w_grafp0
	rts
S
cat > "$out/plants/stop.cpp" <<'C'
#include <proto/dos.h>
#include <proto/exec.h>
#include <exec/memory.h>
#include "runtime.h"
#include "Takeover.h"
struct DosLibrary* DOSBase = 0;
extern "C" void plant_entry();
int main()
{
    DOSBase = (struct DosLibrary*)OpenLibrary((CONST_STRPTR) "dos.library", 0);
    rt_guest = (uint8_t*)AllocMem(0x10000, MEMF_ANY | MEMF_CLEAR);
    if (!DOSBase || !rt_guest || !takeover())
        return 20;
    uint16_t kind = rt_run((const void*)plant_entry);
    handBack();
    const char* n = rt_stop.name ? rt_stop.name : "";
    const char* want = "gtia_w_grafp0";
    int i = 0;
    while (want[i] && n[i] == want[i])
        i++;
    bool named = !want[i] && !n[i];
    bool ok = kind == kStopEntry && named && (rt_stop.regs[0] & 0xFF) == 0x42 && rt_stop.nativePc;
    Write(Output(), (APTR)(ok ? "stop gtia_w_grafp0 A=$42\n" : "stop record wrong\n"), ok ? 24 : 18);
    return ok ? 10 : 5;
}
C
inc="-include ../src/platform/amiga/framework/SASCCompat.h -I../src/platform/amiga/framework -I../src/platform/amiga/framework/compat-include -I../src/platform/amiga -I../src/runtime"
vasmm68k_mot -m68000 -Felf -quiet -no-opt -o "$out/plants/stop_entry.o" "$out/plants/stop_entry.s" &&
m68k-amiga-elf-gcc -m68000 -msoft-float -O2 -nostdlib -ffunction-sections -fno-rtti -fno-exceptions \
	-std=gnu++17 -fpermissive -Wno-write-strings $inc -c -o "$out/plants/stop.o" "$out/plants/stop.cpp" &&
m68k-amiga-elf-gcc -m68000 -msoft-float -nostdlib -Wl,--emit-relocs,--gc-sections,-Ttext=0 \
	obj/GCCRuntime.o "$out/plants/stop.o" "$out/plants/stop_entry.o" obj/Takeover.o obj/entries.o \
	obj/os.o obj/vbi.o obj/chips.o obj/clock.o obj/RealTime.o obj/labels.o obj/VbiDelivery.o obj/Display.o obj/Audio.o obj/Input.o obj/sound.o obj/present.o obj/collide.o obj/dlicode.o obj/dlieval.o obj/keep.o obj/accesses.o obj/font.o obj/atr.o obj/sha256.o obj/AmigaHardware.o obj/CopperList.o obj/AmigaHardwareAssembler.o \
	obj/CopperListAssembler.o obj/Util.o obj/UtilAssembler.o obj/gcc8_c_support.o obj/gcc8_a_support.o obj/present_text.o \
	../build/gen/program.o -o "$out/plants/stop.elf" &&
elf2hunk "$out/plants/stop.elf" "$out/plants/stop" -s > /dev/null ||
	{ echo "amiga-quit: FAIL building the stop plant"; exit 1; }
# The cache control: the build with Takeover.cpp's flush taken out.
python3 - ../src/platform/amiga/Takeover.cpp "$out/plants/Takeover.cpp" <<'PY' ||
import sys
s = open(sys.argv[1]).read()
old = "CacheClearE(p, n, CACRF_ClearI | CACRF_ClearD);"
if s.count(old) != 1:
    sys.exit("the cache control's text is not in Takeover.cpp once")
open(sys.argv[2], "w").write(s.replace(old, "(void)p; (void)n;"))
PY
	{ echo "amiga-quit: FAIL writing the cache control"; exit 1; }
m68k-amiga-elf-gcc -m68000 -msoft-float -O2 -fomit-frame-pointer -nostdlib -fno-tree-loop-distribution \
	-ffunction-sections -fdata-sections -fno-rtti -fno-exceptions -fno-use-cxa-atexit -std=gnu++17 \
	-fpermissive -Wno-write-strings -Wno-pointer-arith $inc -c -o "$out/plants/Takeover.o" \
	"$out/plants/Takeover.cpp" &&
m68k-amiga-elf-gcc -m68000 -msoft-float -nostdlib -Wl,--emit-relocs,--gc-sections,-Ttext=0 \
	obj/GCCRuntime.o obj/main.o obj/Audio.o obj/Input.o obj/Display.o obj/RealTime.o "$out/plants/Takeover.o" \
	obj/VbiDelivery.o obj/atr.o obj/chips.o obj/clock.o obj/collide.o obj/dlicode.o obj/dlieval.o obj/keep.o obj/accesses.o obj/labels.o \
	obj/os.o obj/present.o obj/sha256.o obj/sound.o obj/vbi.o obj/font.o obj/AmigaHardware.o obj/Bitmap.o \
	obj/CopperList.o obj/Palette.o obj/Palette24Bit.o obj/Sprite.o obj/Util.o obj/gcc8_c_support.o \
	obj/gcc8_a_support.o obj/AmigaHardwareAssembler.o obj/BitmapAssembler.o obj/CopperListAssembler.o \
	obj/UtilAssembler.o obj/entries.o obj/present_text.o ../build/gen/program.o -o "$out/plants/nocache.elf" &&
elf2hunk "$out/plants/nocache.elf" "$out/plants/nocache" -s > /dev/null ||
	{ echo "amiga-quit: FAIL building the cache control"; exit 1; }
size=$(wc -c < "$exe" | tr -d ' ')
head -c $((size / 2)) "$exe" > "$out/plants/half"
# The pinned ATR with one byte changed: the last byte of the boot record's first sector.
atr="$root/ref/$(awk '{print $2}' "$root/manifest/originals.sha256")"
[ -f "$atr" ] || { echo "amiga-quit: FAIL no $atr (make fetch)"; exit 1; }
python3 - "$atr" "$out/plants/changed.atr" <<'PY' || { echo "amiga-quit: FAIL writing the changed ATR"; exit 1; }
import sys
d = bytearray(open(sys.argv[1], "rb").read())
d[16 + 127] ^= 0x01
open(sys.argv[2], "wb").write(d)
PY

# run NAME EXE [ATR]: boot EXE through run.sh (with ATR as its disk, "none" for none, and $ARGS
# as its arguments, on the setup $SETUP, else run.sh's); prints what quit.txt says, or "timeout".
ARGS=""
SETUP=""
run() {
	local name="$1" bin="$2" disk="${3:-}" dir="$out/$1" pid i
	mkdir -p "$dir"
	# FSUAE_RUN is relative to amiga/, where the launcher puts FS-UAE's base directory.
	( export FSUAE_RUN="$rel/$1" ALLEYCAT_EXE="$bin" WINDOW=none WARP=1 SOUND=0 ALLEYCAT_ARGS="$ARGS"
	  [ -n "$SETUP" ] && export AMIGA_SETUP="$SETUP"
	  [ -n "$disk" ] && export ALLEYCAT_ATR="$disk"
	  exec ./run.sh ) > "$dir/run.log" 2>&1 &
	pid=$!
	for i in $(seq 1 "$deadline"); do
		[ -s "$dir/dh1/quit.txt" ] && break
		kill -0 "$pid" 2>/dev/null || break
		sleep 1
	done
	# run.sh execs FS-UAE, so its pid is the emulator's (recorded in the run's pidfile).
	fsuae_kill_recorded "$dir/fsuae.pid" fs-uae > /dev/null
	wait "$pid" 2>/dev/null
	if [ -s "$dir/dh1/quit.txt" ]; then
		tr -d '\r' < "$dir/dh1/quit.txt" | head -1
	else
		echo timeout
	fi
}

fail=0
# check NAME EXE WANT [ATR [SAYS]]: WANT is quit.txt's line ("!x": anything but x and timeout);
# SAYS, if given, must be in the program's output.
check() {
	local name="$1" bin="$2" want="$3" disk="${4:-}" says="${5:-}" got said=""
	got="$(run "$name" "$bin" "$disk")"
	[ -f "$out/$name/dh1/out.txt" ] && said="$(tr -d '\r' < "$out/$name/dh1/out.txt" | head -1)"
	case "$want" in
	!*)	[ "$got" != "${want#!}" ] && [ "$got" != timeout ] ;;
	*)	[ "$got" = "$want" ] ;;
	esac
	local ok=$?
	if [ $ok -eq 0 ] && [ -n "$says" ]; then
		case "$said" in *"$says"*) ;; *) ok=1 ;; esac
	fi
	if [ $ok -eq 0 ]; then
		echo "amiga-quit: ok   $name: $got${said:+ ($said)}"
	else
		echo "amiga-quit: FAIL $name: $got${said:+ ($said)} (want $want${says:+, saying $says}; see $out/$name/run.log)"
		fail=1
	fi
}
check nodisk "$exe" "rc 20" none "AlleyCat.atr cannot be opened"
check changed "$exe" "rc 20" "$out/plants/changed.atr" "its SHA-256 differs"
check rc5 "$out/plants/rc5" "rc 5"
check stop "$out/plants/stop" "rc 10" "" "stop gtia_w_grafp0 A=\$42"
check half "$out/plants/half" "!rc 0"
ARGS="QUITAFTER=100"
check quit "$exe" "rc 0" "" "quit: QUITAFTER"
SETUP=a1200-060 ARGS="QUITAFTER=2400"
check cpu060 "$exe" "rc 0" "" "quit: QUITAFTER"
if [ -f "$out/cpu060/dh1/out.txt" ] && grep -q 'replayed=' "$out/cpu060/dh1/out.txt" &&
	! grep -q 'replayed=\$000000 ' "$out/cpu060/dh1/out.txt"; then
	echo "amiga-quit: ok   cpu060: the DLIs' cache replayed ($(grep -o 'replayed=[$0-9A-F]*' "$out/cpu060/dh1/out.txt"))"
else
	echo "amiga-quit: FAIL cpu060: no replays of the DLIs' cache in its report"; fail=1
fi
# the control's freeze, within 4 times the 10 s the build takes to quit (MEASURED)
deadline="${QUIT_CONTROL_SECONDS:-40}"
check cpu060-nocache "$out/plants/nocache" timeout
exit $fail
