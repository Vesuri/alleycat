#!/bin/bash
# make test-amiga's run: amiga/run.sh boots the executable on the A500 setup and the program
# quits cleanly, back to the boot shell with return code 0 (docs/amiga-build.md).
#  1. The build's executable through run.sh, headless and in warp (WINDOW=none WARP=1): the
#     startup-sequence must write "rc 0" to dh1/quit.txt within the deadline.
#  2. Controls, which must not: a plant program whose main returns 5 must write "rc 5" (the
#     code reaches DOS through _start), and the executable cut in half must fail to load.
# Each run has its own FSUAE_RUN under OUTDIR, and only the emulator a run recorded is stopped.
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
size=$(wc -c < "$exe" | tr -d ' ')
head -c $((size / 2)) "$exe" > "$out/plants/half"

# run NAME EXE: boot EXE through run.sh; prints what quit.txt says, or "timeout".
run() {
	local name="$1" bin="$2" dir="$out/$1" pid i
	mkdir -p "$dir"
	# FSUAE_RUN is relative to amiga/, where the launcher puts FS-UAE's base directory.
	( export FSUAE_RUN="$rel/$1" ALLEYCAT_EXE="$bin" WINDOW=none WARP=1 SOUND=0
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
check() {
	local name="$1" bin="$2" want="$3" got
	got="$(run "$name" "$bin")"
	case "$want" in
	!*)	[ "$got" != "${want#!}" ] && [ "$got" != timeout ] ;;
	*)	[ "$got" = "$want" ] ;;
	esac
	if [ $? -eq 0 ]; then
		echo "amiga-quit: ok   $name: $got"
	else
		echo "amiga-quit: FAIL $name: $got (want $want; see $out/$name/run.log)"
		fail=1
	fi
}
check build "$exe" "rc 0"
check rc5 "$out/plants/rc5" "rc 5"
check half "$out/plants/half" "!rc 0"
exit $fail
