#!/usr/bin/env python3
"""Run release/Install in real Installer 43 under FS-UAE with scripted answers, then start the
installed game from its icon (docs/release.md).

    python3 tools/test_release_installer.py [mode ...] [--setup a1200-030] [--sabotage]

After Secret Weapons of the Luftwaffe's tools/test_release_installer.py at e664ec2
(docs/donor-changes.md). The installation files are the package
members (tools/package_release.py from the current build). The requesters are answered by
replacing their forms in the script with the answers and a marker file (script-flow coverage:
the requesters' wording and layout are checked by eye). Each emulator is stopped by its own PID.
Inputs are local: the ATR (checked against manifest/originals.sha256), Installer 43, WHDLoad,
SetPatch and the Workbench floppy; the machine is a shared AMIGA_SETUP (default a1200-030).

Modes:
  fresh       a fresh install; the disk image is "DH2:disk/My Alley Cat.atr" (a space in its
              name), checked by the game's VERIFY and copied as data/AlleyCat.atr
  bad-atr     a fresh install whose first disk image has one byte changed: refused, asked again,
              and the second answer (the right image) installed
  keep        over an install: Keep, then Use existing: the image is not asked for, the program
              and the slave are updated, the drawer's other files kept
  replace     over an install with a damaged image: Keep, then Replace: the image is installed
  remove      over an install: Remove: the old drawer's files are gone
  no-whdload  fresh, with no WHDLoad in the path: the install completes, and says so
  icon        fresh, then Workbench starts the installed "Alley Cat" icon from WBStartup (a copy
              with the tool types QUITAFTER=1500 and REPORT=report and the default tool's full
              path): the game's report (data/report) says it quit by QUITAFTER at vertical blank
              1500, so it found data/AlleyCat.atr beside itself
  icon-noatr  as icon, without data/AlleyCat.atr: the report gives the refusal (the requester
              then waits for its OK)
--sabotage runs each plant of PLANTS (a changed Install) in its mode and must see the check fail.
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
sys.path.insert(0, str(ROOT / "tools"))
from package_release import members  # noqa: E402

MODES = ("fresh", "bad-atr", "keep", "replace", "remove", "no-whdload", "icon", "icon-noatr")
DEFAULT = ("fresh", "bad-atr", "keep", "replace", "remove", "no-whdload", "icon", "icon-noatr")
PACKAGE = {}
SCRIPT = None                  # a planted Install, for --sabotage
ATR = b""
SOURCE = "My Alley Cat.atr"
# The plants: (name, mode, Install text, its replacement).
PLANTS = [
    ("direct-tool", "fresh", '(setdefaulttool "data/AlleyCat")', '(setdefaulttool "AlleyCat")'),
    ("no-slave-tooltype", "fresh", '(settooltype "Slave" "AlleyCat.slave") ', ""),
    ("unchecked-atr", "bad-atr", '(if (= 0 (run ("\\"%s\\" VERIFY=\\"%s\\"" #exe #atr-source)))',
     "(if 1"),
    ("asked-again", "keep", '(if #install-atr\n  ((set #atr-prompt', '(if 1\n  ((set #atr-prompt'),
]


def replace_form(text, start, replacement):
    a = text.index(start)
    depth, quoted, i = 0, False, a
    while i < len(text):
        c = text[i]
        if quoted and c == "\\":
            i += 2
            continue
        if c == '"':
            quoted = not quoted
        elif not quoted:
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    return text[:a] + replacement + text[i + 1:]
        i += 1
    raise ValueError("unbalanced Installer form: " + start)


def mark(name, then=""):
    return f'((textfile (dest "DH2:{name}") (append "yes")) {then})'


def script(mode):
    s = (Path(SCRIPT).read_bytes() if SCRIPT else PACKAGE["Install"]).decode("latin-1")
    s = replace_form(s, "(welcome)", "(if 0 (welcome)) (set #atr-tries 0)")
    s = replace_form(s, "(set #source", '(set #source "DH0:")')
    s = s.replace("SYS:Utilities/MultiView", "Execute DH0:multiview").replace("SYS:Utilities/More", "Execute DH0:more")
    s = replace_form(s, '(message "WHDLoad was not found', mark("no-whdload-told"))
    s = replace_form(s, '(message "Alley Cat (WHDLoad) needs', mark("kickstart-told"))
    s = replace_form(s, "(set #parent", mark("parent-asked", '(set #parent "DH2:out")'))
    s = replace_form(s, "(set #remove-existing", mark("remove-asked", f'(set #remove-existing {int(mode == "remove")})'))
    s = replace_form(s, "(set #install-atr\n", mark("reuse-asked", f'(set #install-atr {int(mode == "replace")})'))
    # The disk image: the bad one first in bad-atr, else the right one. Each answer writes its own
    # marker (textfile replaces a file, it does not append to it).
    first = "DH2:disk/bad.atr" if mode == "bad-atr" else f"DH2:disk/{SOURCE}"
    s = replace_form(s, "(set #atr-source",
                     '(set #atr-tries (+ #atr-tries 1)) '
                     '(set #atr-answer ("DH2:atr-answer-%ld" #atr-tries)) '
                     '(textfile (dest #atr-answer) (append "yes")) '
                     f'(if (= #atr-tries 1) (set #atr-source "{first}") (set #atr-source "DH2:disk/{SOURCE}"))')
    s = replace_form(s, "(set #atr-prompt (", mark("atr-refused"))
    s = replace_form(s, "(exit)", "(exit (quiet))")
    return s.encode("latin-1")


def setup_args(name):
    out = subprocess.run(["bash", "-c", '. "$1" && AMIGA_SETUP="$2" fsuae_setup && '
                          'printf "%s\\n" "${FSUAE_SETUP_ARGS[@]}"', "setup", path("FSUAE_COMMON"), name],
                         check=True, capture_output=True, text=True)
    return out.stdout.splitlines()


def startup(boot, then):
    # A boot without ENV: hangs Installer at its first getenv (Revs's docs/whdload.md); Path DH0:
    # ADD puts WHDLoad, when there, in the command path.
    (boot / "s/startup-sequence").write_text(
        "DH0:c/SetPatch QUIET\nCD DH0:\nStack 16384\nDF0:C/Assign C: DF0:C\nDF0:C/Assign LIBS: DF0:Libs\n"
        "DF0:C/Assign DEVS: DH0:devs\nDF0:C/Assign ENV: RAM:\nDF0:C/Assign ENVARC: DH0:env\n"
        "Copy ENVARC:WHDLInstPath ENV:WHDLInstPath\nDF0:C/Assign T: RAM:\nPath DH0: ADD\n" + then)


def fixture(mode, base):
    boot, out = base / "boot", base / "out"
    for p in (boot / "s", boot / "env", boot / "c", boot / "devs/Kickstarts", out, base / "disk", base / "state"):
        p.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path("INSTALLER43"), boot / "Installer")
    shutil.copyfile(path("SETPATCH"), boot / "c/SetPatch")
    if mode != "no-whdload":
        shutil.copyfile(path("WHDLOAD_BINARY"), boot / "WHDLoad")
    for name, data in PACKAGE.items():
        (boot / name).write_bytes(data)
    (boot / "Install").write_bytes(script(mode))
    (boot / "devs/Kickstarts/kick40068.A1200").touch()
    (boot / "devs/Kickstarts/kick40068.A1200.RTB").touch()
    for viewer, rc in (("multiview", 20 if mode == "fresh" else 0), ("more", 0)):
        (boot / viewer).write_text(f".key FILE/A\nEcho \"<FILE>\" >DH2:{viewer}-readme\nQuit {rc}\n")
    (boot / "env/WHDLInstPath").write_text("DH2:previous parent")
    (base / "disk" / SOURCE).write_bytes(ATR)
    bad = bytearray(ATR)
    bad[len(bad) // 2] ^= 1
    (base / "disk/bad.atr").write_bytes(bad)
    dest = out / "Alley Cat"
    if mode in ("keep", "replace", "remove"):
        (dest / "data").mkdir(parents=True)
        (dest / "data/AlleyCat.atr").write_bytes(bad if mode == "replace" else ATR)
        (dest / "data/AlleyCat").write_bytes(b"an older AlleyCat")
        (dest / "AlleyCat.slave").write_bytes(b"an older slave")
        (dest / "old-marker").touch()
    (out / "unrelated").write_text("keep")
    startup(boot, "C:LoadWB\nInstaller SCRIPT DH0:Install APPNAME \"Alley Cat\" MINUSER NOVICE DEFUSER NOVICE "
                  "LOGFILE DH2:installer.log NOPRETEND >DH2:console.log\nEcho done >DH2:finished\n")


def emulate(base, args, done, seconds):
    fsuae = os.environ.get("FSUAE") or path("FSUAE_ARM")
    with (base / "emulator.log").open("a") as log:
        emu = subprocess.Popen([fsuae] + setup_args(args.setup) + [
            "--hard_drive_0=" + str(base / "boot"), "--hard_drive_0_priority=10",
            "--hard_drive_2=" + str(base), "--floppy_drive_0=" + str(path("WORKBENCH_ADF")),
            "--audio_driver=dummy", "--joystick_port_0=nothing", "--joystick_port_1=nothing",
            "--warp_mode=1", "--fullscreen=0", "--automatic_input_grab=0",
            "--base_dir=" + str(base / "fsuae"), "--state_dir=" + str(base / "state")],
            stdout=log, stderr=log, env=dict(os.environ, SDL_AUDIODRIVER="dummy"))
        try:
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline and not done():
                if emu.poll() is not None:
                    raise SystemExit(f"FAIL: emulator exited ({base})")
                time.sleep(.25)
            time.sleep(1)
        finally:
            emu.terminate()
            try:
                emu.wait(timeout=5)
            except subprocess.TimeoutExpired:
                emu.kill()
                emu.wait()


def tree(base):
    # FS-UAE keeps Amiga protection bits and dates in .uaem sidecar files.
    return sorted(str(p.relative_to(base)) for p in base.rglob("*") if p.is_file() and p.suffix != ".uaem")


def check(mode, base):
    asked = lambda name: (base / name).exists()
    dest = base / "out/Alley Cat"
    assert (base / "multiview-readme").read_text().strip() == "DH0:ReadMe"
    assert asked("more-readme") == (mode == "fresh"), "More after MultiView failed"
    assert (base / "boot/env/WHDLInstPath").read_text().strip() == "DH2:out"
    assert (base / "out/unrelated").read_text() == "keep"
    assert asked("no-whdload-told") == (mode == "no-whdload"), "the WHDLoad message"
    assert not asked("kickstart-told"), "the Kickstart message"
    existing = mode in ("keep", "replace", "remove")
    assert asked("remove-asked") == existing
    assert asked("reuse-asked") == (mode in ("keep", "replace"))
    answers = len([p for p in base.glob("atr-answer-*") if p.suffix != ".uaem"])
    assert asked("atr-refused") == (mode == "bad-atr"), "a refused disk image"
    assert answers == (2 if mode == "bad-atr" else 0 if mode == "keep" else 1), f"{answers} disk image answers"
    assert (dest / "data/AlleyCat.atr").read_bytes() == ATR, "the installed disk image"
    assert (dest / "data/AlleyCat").read_bytes() == PACKAGE["AlleyCat"]
    assert (dest / "AlleyCat.slave").read_bytes() == PACKAGE["AlleyCat.slave"]
    assert (dest / "ReadMe").read_bytes() == PACKAGE["ReadMe"] and (dest / "ReadMe.info").exists()
    assert (dest / "old-marker").exists() == (mode in ("keep", "replace"))
    want = ["Alley Cat (WHDLoad).info", "Alley Cat.info", "AlleyCat.slave", "ReadMe", "ReadMe.info",
            "data/AlleyCat", "data/AlleyCat.atr"] + (["old-marker"] if mode in ("keep", "replace") else [])
    assert tree(dest) == sorted(want), tree(dest)
    assert (base / "out/Alley Cat.info").exists(), "the drawer icon"
    # Alley Cat.info starts the program directly, Alley Cat (WHDLoad).info through the slave; both
    # are the package's game icon (a project icon, do_Type 4) with a 16 KiB stack.
    direct, whdload = (dest / "Alley Cat.info").read_bytes(), (dest / "Alley Cat (WHDLoad).info").read_bytes()
    for icon in (direct, whdload):
        assert icon[:4] == b"\xe3\x10\0\1" and icon[48] == 4 and icon[74:78] == (16384).to_bytes(4, "big")
    assert b"data/AlleyCat\0" in direct and b"WHDLoad" not in direct and b"Slave" not in direct
    assert b"WHDLoad\0" in whdload
    assert b"slave=alleycat.slave\0" in whdload.lower() and b"preload\0" in whdload.lower()


def icon_start(mode, base, args):
    """Workbench starts a copy of the installed Alley Cat icon from WBStartup."""
    dest = base / "out/Alley Cat"
    if mode == "icon-noatr":
        (dest / "data/AlleyCat.atr").unlink()
    (base / "boot/WBStartup").mkdir(exist_ok=True)
    (base / "boot/prepare").write_text(
        '(if 0 (welcome))\n(copyfiles (source "DH2:out/Alley Cat/Alley Cat.info") (dest "DH0:WBStartup"))\n'
        '(tooltype (dest "DH0:WBStartup/Alley Cat") (setdefaulttool "DH2:out/Alley Cat/data/AlleyCat")\n'
        '  (settooltype "QUITAFTER" "1500") (settooltype "REPORT" "report"))\n(exit (quiet))\n')
    startup(base / "boot", "Installer SCRIPT DH0:prepare APPNAME Prepare MINUSER NOVICE DEFUSER NOVICE NOPRETEND "
                           ">DH2:prepare.log\nEcho prepared >DH2:prepared\nC:LoadWB\nEndCLI >NIL:\n")
    report = dest / "data/report"
    want = "stop:" if mode == "icon" else "AlleyCat.atr"
    emulate(base, args, lambda: report.exists() and want in report.read_text(errors="replace"), 600)
    assert (base / "prepared").exists(), "the icon was not prepared"
    text = report.read_text(errors="replace") if report.exists() else ""
    print(f"{mode}: game: {text.splitlines()[0] if text else '(no report)'}")
    if mode == "icon":
        assert "quit: QUITAFTER" in text and "vblanks=$000005DC" in text, text or "no report"
    else:
        assert "AlleyCat: AlleyCat.atr cannot be opened" in text, text or "no report"


def run_mode(mode, args, bases=None):
    base = Path(tempfile.mkdtemp(prefix=f"installer-{mode}-", dir=ROOT / "tmp"))
    if bases is not None:
        bases.append(base)
    print(f"{mode}: fixture {base}", flush=True)
    fixture(mode, base)
    emulate(base, args, lambda: (base / "finished").exists(), 600)
    assert (base / "finished").exists(), f"Installer did not finish: {base}"
    check(mode, base)
    if mode in ("icon", "icon-noatr"):
        icon_start(mode, base, args)
    return base


def sabotage(args):
    global SCRIPT
    missed = []
    for name, mode, old, new in PLANTS:
        text = PACKAGE["Install"].decode("latin-1")
        assert text.count(old) == 1, f"plant {name}: its text is not in Install once"
        planted = ROOT / f"tmp/Install.plant-{name}"
        planted.write_text(text.replace(old, new), encoding="latin-1")
        SCRIPT = str(planted)
        bases = []
        try:
            run_mode(mode, args, bases)
            caught = False
        except (AssertionError, SystemExit) as e:
            caught, why = True, str(e)[:120] or "an assertion of check()"
        print(f"plant {name} ({mode}): " + (f"caught: {why}" if caught else f"MISSED ({bases[0]})"), flush=True)
        if caught:
            shutil.rmtree(bases[0])
        else:
            missed.append(name)
        planted.unlink()
    SCRIPT = None
    print("SABOTAGE FAIL installer: missed " + ", ".join(missed) if missed else "SABOTAGE PASS installer")
    return 1 if missed else 0


def main():
    global ATR
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("modes", nargs="*", default=DEFAULT)
    p.add_argument("--setup", default="a1200-030")
    p.add_argument("--exe", type=Path, default=ROOT / "amiga/out/AlleyCat")
    p.add_argument("--sabotage", action="store_true")
    args = p.parse_args()
    assert set(args.modes) <= set(MODES), args.modes
    digest, name = (ROOT / "manifest/originals.sha256").read_text().split()[:2]
    ATR = (ROOT / "ref" / name).read_bytes()
    assert hashlib.sha256(ATR).hexdigest() == digest, f"ref/{name} is not the pinned ATR"
    PACKAGE.update(members(args.exe))
    (ROOT / "tmp").mkdir(exist_ok=True)
    if args.sabotage:
        return sabotage(args)
    for mode in args.modes:
        base = run_mode(mode, args)
        print(f"PASS: Installer {mode}", flush=True)
        shutil.rmtree(base)


if __name__ == "__main__":
    sys.exit(main())
