#!/bin/bash
# Run the Amiga build in FS-UAE on the A500 setup (stage.sh), windowed with sound.
#   ./run.sh
# The program's return code lands in .run/dh1/quit.txt. ALLEYCAT_EXE runs another executable;
# AMIGA_SETUP another machine; EXTRA_ARGS adds FS-UAE options (they win over the script's own);
# WINDOW=none and WARP=1 run it headless (tools/amiga_quit.sh). JOY1_DEVICE is FS-UAE's device in
# joystick port 1 (default keyboard: the cursor keys and right Ctrl or Alt; a controller's name).
set -euo pipefail
cd "$(dirname "$0")"
. ./env.sh
. "$FSUAE_COMMON"
. ./stage.sh
echo "running $EXE on $AMIGA_SETUP"
fsuae_prepare
fsuae_options
fsuae_exec \
	--hard_drive_0="$DH0" --hard_drive_1="$DH1" \
	--joystick_port_0=none --joystick_port_1="${JOY1_DEVICE:-keyboard}" \
	--state_dir="$RUN/state"
