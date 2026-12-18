#!/usr/bin/env python3
"""Check the field boundaries and pass costs used by the A500 alley meter."""
import gzip
import hashlib
import pickle
import struct
import sys
import tempfile
import zlib
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from a500_profile import (Profile, alley_fields, buckets, completed_alley_passes, display_costs,
                          load, longest_no_event, main_calls, presenter_fields)


def cadence():
    red = Profile()
    red.fields = [{}] * 5
    red.events = [
        (0, "publish0"), (0, "return0"),       # work already in the presenter at capture start
        (0, "vbi"), (0, "swap"), (0, "drop"),  # presentSwap calls presentRestart too
        (0, "present"), (0, "built"), (0, "return0"),
        (1, "vbi"), (1, "swap"), (1, "drop"), (1, "present"), (1, "built"),
        (2, "vbi"), (2, "drop"),              # nested VBI drops its own presentation
        (3, "publish0"), (3, "return0"),      # frame 2 publishes after its deadline
        (4, "vbi"), (4, "swap"), (4, "drop"), (4, "present"), (4, "built"),
    ]
    fields = alley_fields(red)
    assert fields[0]["carried"] == fields[0]["unchanged"] == 1 and not fields[0]["dropped"]
    assert fields[1]["changed"] == 1 and not fields[1]["published"] and not fields[1]["pending"]
    assert fields[2]["dropped"] == fields[3]["published"] == fields[3]["late"] == 1
    assert not fields[3]["vbi"] and fields[4]["pending"] == 1
    assert [row["missed"] for row in fields] == [0, 1, 1, 1, 1]
    assert longest_no_event(fields, "published") == 2
    assert longest_no_event(fields, "passes") == 5


def presenter_timing():
    red = Profile()
    red.fields = [dict(total=100)] * 4
    red.presenter_events = [
        (0, 10, "outside"),                  # a publication or return closes carried work
        (0, 20, "present"), (0, 40, "build"),
        (2, 30, "present"), (2, 35, "copper"), (2, 40, "convert"),
        (3, 10, "present"), (3, 15, "outside"),
    ]
    stages = presenter_fields(red)
    assert [r["presenter_at_start"] for r in stages] == ["unknown", "build", "build", "convert"]
    assert [r["build_cycles"] for r in stages] == [60, 100, 30, 0]
    assert [r["copper_cycles"] for r in stages] == [0, 0, 5, 0]
    assert [r["convert_cycles"] for r in stages] == [0, 0, 60, 10]
    assert [r["present_cycles"] for r in stages] == [20, 0, 5, 5]
    assert [r["unknown_cycles"] for r in stages] == [10, 0, 0, 0]
    assert all(sum(v for k, v in r.items() if k.endswith("_cycles")) == 100 for r in stages)


def costs():
    red = Profile()
    red.fields = [{}] * 2
    # The pass starts before the window. Its assembly hook can be the first frame in the stack.
    red.at.update({((0x200,), 0x200): 10, ((0x200, 0x300), 0x300): 100,
                   ((0x400, 0x500), 0x500): 20, ((0x400, 0x500, 0x600), 0x600): 30,
                   ((0x400, 0x700), 0x700): 900, ((0xA00, 0x800), 0x800): 200,
                   ((0xA00, 0x810), 0x810): 160,
                   ((("irq", 0x900), 0x200, 0x300), 0x300): 1000})
    red.nat.update({((0x200,), 0x200): 1, ((0x400, 0x500), 0x500): 1,
                    ((0xA00, 0x800), 0x800): 2, ((0xA00, 0x810), 0x810): 1})
    # The supervisor delivers the deferred VBI on its own stack. Its generated
    # entry can appear as a root with no delivery frame beneath it.
    red.at.update({((0xA10,), 0xA12): 150, ((0xA10, 0x820), 0x820): 250,
                   ((0xA00, 0x800, 0xA10, 0x820), 0x820): 350})
    red.nat[((0xA10, 0x820), 0x820)] = 1
    red.counts[0xA00] = 1
    meta = dict(base=0, prog=(0xA00, 0xB00), syms=[
        (0x200, "rt_hle_pace_alley", "entries.o"), (0x300, "rt_clock_alley", "clock.o"),
        (0x400, "rt_hle_wait_alley", "entries.o"), (0x500, "rt_clock_wait", "clock.o"),
        (0x600, "_Z7realNowv", "RealTime.o"), (0x700, "rt_clock_spin", "clock.o"),
        (0x800, "rt_keep_ccr", "entries.o"), (0x810, "rt_pm_store_ccr", "entries.o"),
        (0x820, "pokey_r_random", "entries.o"), (0x900, "rt_level3", "entries.o"),
        (0xA00, "g_560F", "program.o"), (0xA10, "g_5CEC", "program.o"),
        (0xA12, "g_5CEF", "program.o"),
    ])
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "profile.pkl.gz"
        with gzip.open(path, "wb") as out:
            pickle.dump(dict(meta=meta, red=red.__dict__), out)
        _, ent, body = main_calls(path, alley_pacing=True)
        assert completed_alley_passes(path) == 0.5
        assert ent == {"rt_hle_pace_alley": (0.5, 55), "rt_clock_wait": (0.5, 25),
                       "rt_keep": (1, 100), "rt_pm_store": (0.5, 80)}
        assert body == {"clock": 50, "other": 100, "collide": 80}, body
        _, reduced, attr = load(path)
        assert buckets(reduced, attr)["guest vbi"] == 150


def build_costs():
    red = Profile()
    red.build_probes = (0x100, {0x110: "recoloured", 0x120: "rebuilt"}, {0x130}, {0x200}, {0x300})
    red.sample_build(0x100, (0x100,), 4, 0)
    red.sample_build(0x200, (0x100, 0x200), 8, 0)
    red.sample_build(0x210, (0x100, 0x200, 0x210), 12, 0)
    red.sample_build(0x900, (0x900,), 100, 0x2000)
    red.sample_build(0x300, (0x100, 0x300), 16, 0)
    red.sample_build(0x110, (0x100,), 4, 0)
    red.sample_build(0x120, (0x100,), 4, 0)  # both paths increment the published-frame counter
    red.sample_build(0x130, (0x100,), 4, 0)
    red.sample_build(0x100, (0x100,), 4, 0)
    red.sample_build(0x200, (0x100, 0x200), 8, 0)  # this build is still in flight
    assert red.build_samples == {"recoloured": [1, 1, 20, 1, 16]}, red.build_samples


def scanout_fields():
    from alley_scanout import aperture, compare_fields, latched_list, reference_digest, scanout_digest, summary
    from amiga_present_check import H, W
    from present_diff import X_WINDOW

    # One move of a player, then a palette/playfield change in the next raster.
    previous = bytearray(W * H)
    previous[W + X_WINDOW[0] + 10] = 1
    moved = previous.copy()
    moved[W + X_WINDOW[0] + 10:W + X_WINDOW[0] + 12] = b"\x00\x01"
    current = moved.copy()
    current[2 * W + X_WINDOW[0] + 20] = 2
    colours = (0, 0xfff, 0x123)
    old, stale, now = [reference_digest(p, colours) for p in (previous, moved, current)]
    assert len({old, stale, now}) == 3
    assert reference_digest(bytes(W * H), colours) == hashlib.sha256(
        bytes(4 * H * (X_WINDOW[1] - X_WINDOW[0]) * 3)).hexdigest()
    x0, width, y0, height = aperture()
    stride = width * 3 + 1
    raster = bytearray(stride * height)

    def png():
        def chunk(kind, data):
            return (struct.pack(">I", len(data)) + kind + data +
                    struct.pack(">I", zlib.crc32(kind + data)))
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
                chunk(b"IDAT", zlib.compress(raster)) + chunk(b"IEND", b""))

    for x, y, rgb in ((11, 1, b"\xff\xff\xff"), (20, 2, b"\x10\x20\x30")):
        for dy in range(2):
            i = (y0 + 2 * y + dy) * stride + (x0 + 2 * x) * 3 + 1
            raster[i:i + 6] = rgb * 2
    assert scanout_digest(png()) == now
    raster[i + 5] = 0       # just one sample of a single playfield pixel
    assert scanout_digest(png()) != now
    checkpoint = (1, 2, 3, 4, 5, 6)
    rows = [dict(field=i + 1, passes=22, missed=0) for i in range(52)]
    refs = [dict(number=500 + i, passes=22, state=checkpoint, pixels=now) for i in range(52)]
    scanouts = [dict(copper=0x100, written=[], pixels=now) for _ in range(53)]
    states = [checkpoint] * 52
    assert summary(compare_fields(rows, scanouts, states, refs, True)) == (0, 0, 50)
    refs[0].update(pixels=old)
    scanouts[1].update(pixels=old)
    scanouts[2].update(pixels=stale)     # the moved player over frame 0's playfield
    current[3 * W + X_WINDOW[0] + 20] = 2
    refs[2].update(pixels=reference_digest(current, colours))
    scanouts[3].update(pixels=refs[1]["pixels"])     # frame 1 in its entirety, one field late
    scanouts[4].update(pixels=None)
    scanouts[5].update(copper=0x200)      # even matching pixels can't prove the expected latch
    scanouts[6].update(copper=0x200)
    scanouts[4].update(written=[0x200])   # field 5 follows a genuine publication
    states[5] = None
    rows[6]["missed"] = 1
    results = compare_fields(rows, scanouts, states, refs, True)
    assert [row["failures"] for row in results[1:7]] == [
        "pixels", "pixels", "capture pixels", "", "state", "latch deadline"]
    assert summary(results) == (5, 3, 45)
    assert summary(compare_fields(rows, scanouts, states, refs, False)) == (52, 52, 0)

    dma = bytearray(58)
    struct.pack_into("<HH", dma, 0, 0x08C, 0x008E)
    struct.pack_into("<I", dma, 12, 0x100)
    dma[29] = 3
    field = SimpleNamespace(dma=dma, dma_size=len(dma))
    assert latched_list(field, (0x100, 0x200)) == 0x100
    other = dma.copy()
    struct.pack_into("<I", other, 12, 0x200)
    field.dma = dma + other
    assert latched_list(field, (0x100, 0x200)) is None


def reference_weights():
    from feasibility import reference_budget
    refs = [dict(number=500 + i, kind=kind, passes=passes) for i, (kind, passes) in enumerate(
        (("startup", 24), ("unchanged", 20), ("changed", 22)))]
    rows = reference_budget(refs, 4_800, 30_000,
                            dict(startup=40_000, unchanged=3_000, changed=20_000))
    assert [row["fixed"] for row in rows] == [70_000, 33_000, 50_000]
    assert [row["main"] for row in rows] == [115_200, 96_000, 105_600]
    assert [row["spare"] < 0 for row in rows] == [True, False, True]


def nested_work():
    from collections import Counter
    red = Profile()
    vbi, present, emit, convert = 0x100, 0x200, 0x300, 0x400
    red.work_probes = (present, vbi, emit, convert, None)
    irq = ("irq", vbi)
    work = Counter()
    for stack, mark, cost in (
        ((irq,), "vbi", 5),
        ((irq, present), "present", 7),
        ((irq, present, emit), None, 11),
        ((irq, present, emit, irq), "vbi", 13),
        ((irq, present, convert), "built", 17),
        ((irq, present), "publish0", 19),
        ((irq, present), "return0", 23),
    ):
        red.sample_work(work, stack, mark, cost)
    assert work == {"interrupt": 5, "nested": 13, "picture": 77}
    assert red.picture_work == [dict(field=1, cycles=77, emission=11,
                                    conversion=17, kind="startup")]


def display_work():
    red = Profile()
    red.display_probes = ({0x410, 0x412}, {0x412: 2}, {0x310}, {0x510}, {0x510})
    red.sample_publication("publish0", 50)  # the build started before the capture
    red.publish_start = 60
    red.sample_publication("drop", 150)      # a nested VBI also falls between build and publication
    red.sample_publication("publish0", 160)
    red.publish_start = 200                  # a trailing partial build has no publication
    red.self.update({0x410: 200, 0x412: 100, 0x510: 96})
    red.counts.update({0x300: 2, 0x310: 3, 0x412: 63, 0x510: 2})
    red.stacks[(0x300,)] = 120
    red.stacks[(0x300, ("irq", 0x600), 0x700)] = 300
    report = display_costs(red, dict(base=0, syms=[(0x300, "patchSpriteRows", "present.o")]))
    assert report == [
        "  patchSpriteRows: 2 calls, 60.0 inclusive cycles each, 3 sprite rows changed, 40.0 cycles per changed row",
        "  PM source selection: 96 attributed cycles, 2 page rows changed, 48.0 cycles per changed page row",
        "  copyPlanes: 300 attributed cycles, 126 bytes, 300.0 cycles per 3-plane row",
        "  build to COP1LC: 1 complete publications, 100 cycles mean, 100 longest (elapsed)",
    ], report


if __name__ == "__main__":
    scanout_fields()
    reference_weights()
    nested_work()
    cadence()
    presenter_timing()
    costs()
    build_costs()
    display_work()
    print("alley-profile: ok (scanout, field boundaries, reference weighting and cost attribution)")
