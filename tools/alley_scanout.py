#!/usr/bin/env python3
"""Compare PAL A500 scanouts with consecutive NTSC atari800 frames under O6."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import struct
import subprocess
from itertools import groupby

from amiga_present_check import H, W, png_rgb
from present_diff import X_WINDOW, palette

ROOT = Path(__file__).resolve().parent.parent
START_INPUT = "title+90 start down; title+160 start up"
SCENES = {
    "alley-scan-walk": (70, ()),
    "alley-scan-keys": (204, ((200, "key", "$21"), (204, "key", "none"))),
    "alley-scan-bin": (170, ((60, "joy0", "left"), (124, "joy0", "right"))),
}
# Order agrees with refrun's --frames checkpoint.
CHECKPOINT = (0x9987, 0x9996, 0x9995, 0x998F, 0x990F, 0x02A5)


def schedule(scene):
    return SCENES[scene][1]


def latched_list(field, bases):
    # FS-UAE serializes DMA records with the Copper access tag at byte 29.
    # The DIWSTRT address word is the first real fetch from a game list.
    if field.dma_size != 58 or len(field.dma) % 58:
        return None
    matches = set()
    for offset in range(0, len(field.dma), 58):
        if field.dma[offset + 29] != 3:
            continue
        reg, word = struct.unpack_from("<HH", field.dma, offset)
        if (reg, word) == (0x08C, 0x008E):
            address = struct.unpack_from("<I", field.dma, offset + 12)[0]
            if address in bases:
                matches.add(address)
    return next(iter(matches)) if len(matches) == 1 else None


def aperture():
    left, right = X_WINDOW
    return 2 * left + 26, 2 * right + 26, 36, 2 * H + 36


def scanout_digest(shot):
    if not shot:
        return None
    x0, x1, y0, y1 = aperture()
    try:
        from PIL import Image
    except ImportError:
        Image = None
    try:
        if Image is not None:
            from io import BytesIO
            with Image.open(BytesIO(shot)) as im:
                if im.format != "PNG" or im.width < x1 or im.height < y1:
                    return None
                rgb = im.crop((x0, y0, x1, y1)).convert("RGB").tobytes()
            return hashlib.sha256(rgb.translate(NIBBLES)).hexdigest()
        w, h, rows = png_rgb(shot)
    except (OSError, ValueError):
        return None
    if w < x1 or h < y1:
        return None
    return hashlib.sha256(b"".join(
        RGB12[c] for row in rows[y0:y1] for c in row[x0:x1])).hexdigest()


RGB12 = tuple(bytes((c >> 8, (c >> 4) & 15, c & 15)) for c in range(4096))
NIBBLES = bytes(c >> 4 for c in range(256))


def reference_digest(frame, colours):
    if len(frame) != W * H:
        raise ValueError("incomplete atari800 frame")
    left, right = X_WINDOW
    digest = hashlib.sha256()
    doubled = [RGB12[c] * 2 for c in colours]
    for y in range(H):
        row = b"".join(doubled[c] for c in frame[y * W + left:y * W + right])
        digest.update(row * 2)
    return digest.hexdigest()


def play_frame(directory):
    return next(int(line.split()[1]) for line in (directory / "play/info.txt").read_text().splitlines()
                if line.startswith("frame "))


def capture_reference(scene, directory):
    import tempfile
    import os

    fields, _ = SCENES[scene]
    env = dict(os.environ, REF_VIDEO="ntsc")
    with tempfile.TemporaryDirectory(dir=directory.parent) as temp:
        t = Path(temp)
        tape = t / "input.txt"
        tape.write_text(START_INPUT.replace("; ", "\n") + "\n" + "".join(
            f"play+{n} {control} {value}\n" for n, control, value in schedule(scene)))
        runner = ROOT / "tools/atari800/ref_run.sh"
        boot = [str(runner), str(t / "seek"), "game-entry,title,play", str(tape), "--seed", "0"]
        subprocess.run(boot, cwd=ROOT, env=env, check=True)
        origin = play_frame(t / "seek")
        run = [str(runner), str(directory), "game-entry,title,play", str(tape), "--seed", "0"]
        subprocess.run(run + ["--frames", f"{origin}:{origin + fields}", "--budget",
                              "game-entry", "--budget-table", "reference/budget.tsv",
                              "--budget-display", "annotations/display.csv"],
                       cwd=ROOT, env=env, check=True)
        if play_frame(directory) != origin:
            raise ValueError("atari800 reached play on a different frame")
        (directory / "scanout.json").write_text(json.dumps(
            dict(scene=scene, video="ntsc", origin=origin, events=schedule(scene))))


def reference_frames(directory, scene, fields):
    from budget import Run
    meta = json.loads((directory / "scanout.json").read_text())
    if (meta["scene"] != scene or meta["video"] != "ntsc" or
            tuple(map(tuple, meta["events"])) != schedule(scene) or
            meta["origin"] != play_frame(directory)):
        raise ValueError("the atari800 capture has a different state or input schedule")
    run = Run("ntsc", scene, directory / "budget.txt")
    if run.records:
        raise ValueError(f"atari800 budget errors: {run.records}")
    counts = {f["frame"]: f["passes"]["alley_pass"] for f in run.game}
    colours = palette()
    refs = []
    previous = None
    for offset in range(fields + 1):
        n = meta["origin"] + offset
        path = directory / "frames" / f"{n:05d}.bin"
        try:
            pixels = reference_digest(path.read_bytes(), colours)
            state = tuple(map(int, path.with_suffix(".state").read_text().split()))
            if len(state) != len(CHECKPOINT):
                raise ValueError("incomplete atari800 checkpoint")
            row = dict(number=n, state=state, pixels=pixels, passes=counts[n],
                       kind="startup" if offset == 1 else
                       "unchanged" if pixels == previous else "changed")
        except (FileNotFoundError, KeyError, ValueError):
            row = dict(number=n)
        refs.append(row)
        previous = row.get("pixels")
    return refs[1:]


def compare_fields(rows, scanouts, states, references, valid_schedule):
    results = []
    for i, (source, expected, state) in enumerate(zip(rows, references, states, strict=True)):
        before, shown = scanouts[i:i + 2]
        failures = []
        if not valid_schedule:
            failures.append("schedule")
        if shown["copper"] is None or shown["pixels"] is None or "pixels" not in expected:
            failures.append("capture")
        state_match = state is not None and state == expected.get("state")
        if not state_match:
            failures.append("state")
        if shown["pixels"] != expected.get("pixels"):
            failures.append("pixels")
        wanted = before["written"][-1] if before["written"] else before["copper"]
        if wanted is None or shown["copper"] != wanted:
            failures.append("latch")
        if source["missed"]:
            failures.append("deadline")
        results.append(dict(source_field=source["field"], scanout_field=source["field"] + 1,
                            reference=expected["number"], passes=source["passes"],
                            reference_passes=expected.get("passes"), copper=shown["copper"],
                            state_match=state_match,
                            pixels_match=shown["pixels"] is not None and shown["pixels"] == expected.get("pixels"),
                            failures=" ".join(failures)))
    return results


def summary(results):
    fails = [bool(row["failures"]) for row in results]
    longest = max((sum(1 for _ in run) for fail, run in groupby(fails) if fail), default=0)
    worst = min((50 - sum(fails[i:i + 50]) for i in range(len(fails) - 49)), default=None)
    return sum(fails), longest, worst


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    ref = sub.add_parser("reference")
    ref.add_argument("scene", choices=SCENES)
    ref.add_argument("directory", type=Path)
    check = sub.add_parser("check")
    check.add_argument("profile", type=Path)
    check.add_argument("directory", type=Path)
    check.add_argument("ledger", type=Path)
    cost = sub.add_parser("budget")
    cost.add_argument("profile", type=Path)
    cost.add_argument("directory", type=Path)
    cost.add_argument("cycles", type=Path)
    cost.add_argument("ledger", type=Path)
    cost.add_argument("--steady", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "reference":
        args.directory.resolve().parent.mkdir(parents=True, exist_ok=True)
        capture_reference(args.scene, args.directory.resolve())
        return 0
    if args.command == "budget":
        from feasibility import alley_budget
        alley_budget(args.profile, args.directory, args.cycles, args.ledger, args.steady)
        return 0
    from a500_profile import alley_fields, load
    meta, red, _ = load(args.profile)
    scene = meta["scene"]
    rows = alley_fields(red)
    reference = reference_frames(args.directory, scene, len(rows))
    ram = (args.directory / "play/ram.bin").read_bytes()
    anchor = tuple(ram[addr] for addr in CHECKPOINT)
    valid_schedule = (meta["setup"] == "a500" and meta["state"] == "play" and meta["after"] == 1 and
                      meta["scanout_anchor"] == anchor and
                      meta["scanout_events"] == list(schedule(scene)) and
                      len(rows) == SCENES[scene][0])
    results = compare_fields(rows, red.scanouts, meta["scanout_states"], reference, valid_schedule)
    with args.ledger.open("w", newline="") as fp:
        ledger = csv.DictWriter(fp, results[0])
        ledger.writeheader()
        ledger.writerows(results)
    failed, longest, worst = summary(results)
    reasons = {reason: sum(reason in row["failures"].split() for row in results)
               for reason in ("schedule", "capture", "state", "pixels", "latch", "deadline")}
    print(f"{scene}: {failed}/{len(results)} failed fields, longest failure run {longest}, "
          f"worst rolling second {worst if worst is not None else 'unavailable'}/50 current pictures")
    print("  failed checks: " + ", ".join(f"{k} {count}" for k, count in reasons.items()))
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
