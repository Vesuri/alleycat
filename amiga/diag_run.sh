#!/bin/bash
# A headless probe run on the A500 setup, after Rescue on Fractalus's diag_run.sh: FS-UAE with the
# gdb stub, gdb running GDBSCRIPT (default boot.gdb) in the background, then stopped after the
# deadline. DRIVER names a command to run in gdb's place, with DEBUG_PORT, ALLEYCAT_RUN (the run
# directory), ALLEYCAT_ELF and GDB in its environment (tools/a500_tape.py). JOY1_DEVICE is the
# FS-UAE device in joystick port 1 (default none; "keyboard" for the harness's JOY2_ input).
#   ./diag_run.sh [SECONDS]      (default 30; a ceiling, not a success)
# gdb's output is in .run/gdb-out.log; the tail is printed (GDBTAIL lines, default 40). A
# verdict comes from the probe's own records, never from reaching the deadline.
set -uo pipefail
cd "$(dirname "$0")"
. ./env.sh
. "$FSUAE_COMMON"
. ./stage.sh
GDB="${GDB:-m68k-amiga-elf-gdb}"
GDBSCRIPT="${GDBSCRIPT:-boot.gdb}"
DELAY="${1:-30}"
GDBHOME="$RUN/gdbhome"
mkdir -p "$GDBHOME"
[ -f "$EXE.elf" ] || { echo "not found: $EXE.elf (build first: make)"; exit 1; }
[ -n "${DRIVER:-}" ] || [ -f "$GDBSCRIPT" ] || { echo "not found: $GDBSCRIPT"; exit 1; }

fsuae_claim_port || exit 1
trap fsuae_stop EXIT
DEBUG=1
fsuae_options
FSUAE_LOG="$RUN/fsuae-dbg.log" fsuae_launch \
	--hard_drive_0="$DH0" --hard_drive_1="$DH1" \
	--joystick_port_0=none --joystick_port_1="${JOY1_DEVICE:-none}" \
	--remote_debugger_trigger=AlleyCat --state_dir="$RUN/state" || exit 1
echo "waiting for the stub..."
for i in $(seq 1 60); do
	kill -0 "$FSUAE_PID" 2>/dev/null || { echo "FS-UAE exited early; see $RUN/fsuae-dbg.log"; exit 1; }
	lsof -nP -iTCP:"$DEBUG_PORT" -sTCP:LISTEN >/dev/null 2>&1 && break
	sleep 1
done

printf 'set pagination off\nset confirm off\nset remotetimeout 90\ntarget remote 127.0.0.1:%s\n' \
	"$DEBUG_PORT" > "$RUN/connect.gdb"
if [ -n "${DRIVER:-}" ]; then
	# shellcheck disable=SC2086
	env DEBUG_PORT="$DEBUG_PORT" ALLEYCAT_RUN="$RUN" ALLEYCAT_ELF="$EXE.elf" GDB="$GDB" \
		$DRIVER > "$RUN/gdb-out.log" 2>&1 &
else
	env HOME="$GDBHOME" XDG_CACHE_HOME="$GDBHOME" \
		"$GDB" -q -l 10 -x "$RUN/connect.gdb" -x "$GDBSCRIPT" "$EXE.elf" > "$RUN/gdb-out.log" 2>&1 &
fi
GDB_PID=$!
echo "gdb pid $GDB_PID; running for up to ${DELAY}s"
for i in $(seq 1 "$DELAY"); do
	kill -0 "$GDB_PID" 2>/dev/null || break
	sleep 1
done
# Break gdb's continue, let it print and detach, then make sure it is gone.
kill -INT "$GDB_PID" 2>/dev/null || true
for i in $(seq 1 20); do kill -0 "$GDB_PID" 2>/dev/null || break; sleep 1; done
kill -INT "$GDB_PID" 2>/dev/null || true
sleep 1
kill -9 "$GDB_PID" 2>/dev/null || true
wait "$GDB_PID" 2>/dev/null
fsuae_stop
echo "=== gdb output ==="
grep -v "Internal error: pc" "$RUN/gdb-out.log" | grep -vE "^warning:" | tail -"${GDBTAIL:-40}"
