#!/usr/bin/env python3
"""Run the game under WHDLoad in FS-UAE and judge WHDLoad's own report (docs/release.md).

    python3 tools/test_whdload.py [mode ...] [--setup a1200-030] [--exe amiga/out/AlleyCat] [--plant]

After Secret Weapons of the Luftwaffe's tools/test_whdload.py at e664ec2, with Revs's cache
check (docs/donor-changes.md). The machine is a shared AMIGA_SETUP
(default a1200-030) booting Kickstart 3.1 from a directory drive with the Workbench floppy's
commands; WHDLoad starts the slave, which boots Kickstart 3.1 (kick40068.A1200 and its .RTB)
inside WHDLoad's memory and runs the executable from data/. ROMs, the Workbench disk, WHDLoad
and the ATR are local inputs, never shipped; the ATR is checked against
manifest/originals.sha256 before use. Each emulator is stopped by its own PID.

  quit     QuitTest.slave, which passes QUITAFTER=1500 and sends the game's output to
           data/report: PASS = the game's report says it quit by QUITAFTER at vertical blank 1500
           (main.cpp), the slave returned normally ("Return OK" in WHDLoad's report), and the
           caches hold the slave's contract (Revs's cache_policy).
  mmu      as quit, on the a1200-060 setup whatever --setup says, where WHDLoad runs its MMU and
           write-protects its own vector table: PASS = as quit, and WHDLoad's report shows the MMU
           on (TC). The game must take the base memory's autovectors there (the slave's getVBR
           patch, docs/release.md), not those at WHDLoad's VBR. With --plant the slave's
           replacement is the movec itself, and the run must fail (an access fault at the
           VBR's $6C).
  noatr    the release slave, no data/AlleyCat.atr: PASS = WHDLoad reports the slave's
           "could not start" message, not a crash and not a normal return.
  badatr   the release slave, the ATR with one byte changed: as noatr (the SHA-256 refuses it).
  memfree  MemFree.slave: as quit, and prints kick31.s's free-memory low-water marks (the
           largest free Chip and Fast chunks seen), the margins of CHIPMEMSIZE and FASTMEMSIZE.
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.environ.get("AMIGA_PYLIB", os.path.expanduser("~/.local/share/amiga/pylib")))
from amigaxdev.env import path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
MODES = ("quit", "mmu", "noatr", "badatr", "memfree")
MMU_SETUP = "a1200-060"
SLAVES = {"quit": "QuitTest.slave", "mmu": "QuitTest.slave", "noatr": "AlleyCat.slave", "badatr": "AlleyCat.slave",
          "memfree": "MemFree.slave"}


def atr():
    digest, name = (ROOT / "manifest/originals.sha256").read_text().split()[:2]
    data = (ROOT / "ref" / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise SystemExit(f"FAIL: ref/{name} is not the pinned ATR")
    return data


def setup_args(name):
    """FS-UAE options of a shared AMIGA_SETUP preset, straight from fsuae_common.sh."""
    out = subprocess.run(["bash", "-c", '. "$1" && AMIGA_SETUP="$2" fsuae_setup && '
                          'printf "%s\\n" "${FSUAE_SETUP_ARGS[@]}"', "setup", path("FSUAE_COMMON"), name],
                         check=True, capture_output=True, text=True)
    return out.stdout.splitlines()


def registers(report):
    return dict(kv.split("=", 1) for line in report.splitlines() for kv in line.split() if "=" in kv)


def mmu_on(report):
    regs = registers(report)
    tc = int(regs.get("TC", "0"), 16)
    return bool(tc & 0x8000 if "URP" in regs else tc & 0x80000000)


def cache_policy(report):
    """The slave's cache contract on a 68020 or better (Revs's): the instruction cache always,
    the data cache too where WHDLoad runs the MMU. None when it holds, else the reason."""
    regs = registers(report)
    if "CACR" not in regs:
        return None
    cacr, tc = int(regs["CACR"], 16), int(regs.get("TC", "0"), 16)
    is040 = "URP" in regs
    ic, dc = (cacr & 0x8000, cacr & 0x80000000) if is040 else (cacr & 1, cacr & 0x100)
    mmu = tc & 0x8000 if is040 else tc & 0x80000000
    if not ic:
        return f'instruction cache off (CACR={regs["CACR"]})'
    if mmu and not dc:
        return f'WHDLoad uses the MMU but the data cache is off (CACR={regs["CACR"]} TC={regs["TC"]})'
    return None


def run(mode, args, image):
    base = Path(tempfile.mkdtemp(prefix=f"whdload-{mode}-", dir=ROOT / "tmp"))
    print(f"{mode}: fixture {base}", flush=True)
    boot, game = base / "boot", base / "game"
    for d in (boot / "s", boot / "devs/Kickstarts", game / "data", base / "state"):
        d.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path("WHDLOAD_BINARY"), game / "WHDLoad")
    slave = (ROOT / "build/whdload" / SLAVES[mode]).read_bytes()
    if args.plant:
        # The slave's getVBR patch writes the movec back: the game takes WHDLoad's VBR.
        assert slave.count(b"\x70\x00\x4e\x71") == 1
        slave = slave.replace(b"\x70\x00\x4e\x71", b"\x4e\x7a\x08\x01")
    (game / "AlleyCat.slave").write_bytes(slave)
    kick = Path(path("KICKSTART_A1200"))
    shutil.copyfile(kick, boot / "devs/Kickstarts" / kick.name)
    shutil.copyfile(kick.with_name(kick.name + ".RTB"), boot / "devs/Kickstarts" / (kick.name + ".RTB"))
    shutil.copyfile(args.exe, game / "data/AlleyCat")
    if mode != "noatr":
        data = bytearray(image)
        if mode == "badatr":
            data[len(data) // 2] ^= 1
        (game / "data/AlleyCat.atr").write_bytes(data)
    (boot / "s/WHDLoad.prefs").write_text("Expert\nReadDelay=0\n")
    (boot / "s/startup-sequence").write_text(
        "DF0:C/Assign C: DF0:C\nDF0:C/Assign LIBS: DF0:Libs\nDF0:C/Assign DEVS: DH0:devs\n"
        "Stack 16384\nFailAt 999\n"
        "CD DH1:\nWHDLoad AlleyCat.slave PRELOAD SPLASHDELAY=0 NOREQ COREDUMP >DH0:result\n"
        "Echo done >DH0:finished\n")
    machine = setup_args(MMU_SETUP if mode == "mmu" else args.setup)
    fsuae = os.environ.get("FSUAE") or path("FSUAE_ARM")
    with (base / "emulator.log").open("w") as log:
        emu = subprocess.Popen([fsuae] + machine + [
            "--hard_drive_0=" + str(boot), "--hard_drive_0_priority=10", "--hard_drive_1=" + str(game),
            "--floppy_drive_0=" + str(path("WORKBENCH_ADF")), "--audio_driver=dummy",
            "--joystick_port_0=nothing", "--joystick_port_1=nothing", "--warp_mode=1", "--fullscreen=0",
            "--automatic_input_grab=0", "--state_dir=" + str(base / "state")],
            stdout=log, stderr=log, env=dict(os.environ, SDL_AUDIODRIVER="dummy"))
        try:
            deadline = time.monotonic() + args.seconds
            while time.monotonic() < deadline and not (boot / "finished").exists():
                if emu.poll() is not None:
                    raise SystemExit(f"FAIL {mode}: FS-UAE exited ({base / 'emulator.log'})")
                time.sleep(.25)
            time.sleep(1)
        finally:
            emu.terminate()
            try:
                emu.wait(timeout=5)
            except subprocess.TimeoutExpired:
                emu.kill()
                emu.wait()
    if not (boot / "finished").exists():
        raise SystemExit(f"FAIL {mode}: WHDLoad did not return in {args.seconds} s ({base})")
    output = (boot / "result").read_text(errors="replace") if (boot / "result").exists() else ""
    reg = game / ".whdl_register"
    report = reg.read_text(encoding="latin-1") if reg.exists() else ""
    first = next((line.strip() for line in report.splitlines() if line.strip()), "")
    print(f"{mode}: WHDLoad: {first or output.strip()[:200]}")
    if mode in ("quit", "mmu", "memfree"):
        if "Return OK" not in report:
            raise SystemExit(f"FAIL {mode}: the slave did not return normally ({base})\n{report[:1500]}{output}")
        game_report = (game / "data/report").read_text(errors="replace")
        stop = next((line for line in game_report.splitlines() if "stop:" in line), "")
        print(f"{mode}: game: {stop}")
        if "quit: QUITAFTER" not in stop or "vblanks=$000005DC" not in game_report:
            raise SystemExit(f"FAIL {mode}: the game did not quit by QUITAFTER at 1500 ({base})\n{game_report}")
        bad = cache_policy(report)
        if bad:
            raise SystemExit(f"FAIL {mode}: cache setup: {bad}")
        for line in report.splitlines():
            if line.startswith("setcpu=") or " CACR=" in line or line.startswith("CACR"):
                print(f"{mode}:   {line.strip()}")
        if mode == "mmu" and not mmu_on(report):
            raise SystemExit(f"FAIL {mode}: WHDLoad's report does not show its MMU on ({base})\n{report[:1500]}")
        if mode == "memfree":
            free = (game / "data/memfree").read_bytes()
            chip, fast = int.from_bytes(free[:4], "big"), int.from_bytes(free[4:8], "big")
            print(f"memfree: lowest largest free chunk: Chip {chip:,} bytes, Fast {fast:,} bytes")
        print(f"PASS {mode}: 1500 vertical blanks under WHDLoad and a normal return")
    else:
        if "could not start" not in report + output:
            raise SystemExit(f"FAIL {mode}: no startup refusal ({base})\n{report[:1500]}{output}")
        if "Return OK" in report:
            raise SystemExit(f"FAIL {mode}: a normal return")
        print(f"PASS {mode}: the slave's refusal, not a crash")
    shutil.rmtree(base)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("modes", nargs="*", default=["quit", "mmu", "noatr", "badatr"])
    p.add_argument("--setup", default="a1200-030", help="a shared AMIGA_SETUP machine")
    p.add_argument("--exe", type=Path, default=ROOT / "amiga/out/AlleyCat")
    p.add_argument("--plant", action="store_true",
                   help="the mmu mode with the slave's getVBR patch undone: must fail")
    p.add_argument("--seconds", type=int, default=400, help="host ceiling per run")
    args = p.parse_args()
    assert set(args.modes) <= set(MODES), args.modes
    assert not args.plant or args.modes == ["mmu"], "--plant is for the mmu mode"
    (ROOT / "tmp").mkdir(exist_ok=True)
    image = atr()
    for mode in args.modes:
        run(mode, args, image)


if __name__ == "__main__":
    main()
