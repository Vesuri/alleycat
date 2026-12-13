#!/bin/bash
# Source-level debugging of the Amiga build through FS-UAE's gdb stub, on the A500 setup.
#   ./debug.sh [script.gdb]
# `continue` at the gdb prompt runs the program; Ctrl-C breaks back in. With a script, gdb runs
# it after connecting (a fixture ends with `quit` or `quit 1`, and this script exits with gdb's
# status). JOY1_DEVICE is FS-UAE's device in joystick port 1 (default keyboard), as run.sh's.
set -uo pipefail
cd "$(dirname "$0")"
. ./env.sh
. "$FSUAE_COMMON"
. ./stage.sh
GDB="${GDB:-m68k-amiga-elf-gdb}"
GDBHOME="$RUN/gdbhome"
mkdir -p "$GDBHOME"
[ -f "$EXE.elf" ] || { echo "not found: $EXE.elf (build first: make)"; exit 1; }

fsuae_claim_port || exit 1
trap fsuae_stop EXIT
DEBUG=1
fsuae_options
FSUAE_LOG="$RUN/fsuae-dbg.log" fsuae_launch \
	--hard_drive_0="$DH0" --hard_drive_1="$DH1" \
	--joystick_port_0=none --joystick_port_1="${JOY1_DEVICE:-keyboard}" \
	--remote_debugger_trigger=AlleyCat --state_dir="$RUN/state" || exit 1
for i in $(seq 1 60); do
	kill -0 "$FSUAE_PID" 2>/dev/null || { echo "FS-UAE exited early; see $RUN/fsuae-dbg.log"; exit 1; }
	lsof -nP -iTCP:"$DEBUG_PORT" -sTCP:LISTEN >/dev/null 2>&1 && break
	sleep 1
done

printf 'set pagination off\nset confirm off\nset remotetimeout 90\ntarget remote 127.0.0.1:%s\n' \
	"$DEBUG_PORT" > "$RUN/connect.gdb"
script=()
[ -n "${1:-}" ] && script=(-x "$1")
env HOME="$GDBHOME" XDG_CACHE_HOME="$GDBHOME" \
	"$GDB" -q -l 10 -x "$RUN/connect.gdb" ${script[@]+"${script[@]}"} "$EXE.elf"
