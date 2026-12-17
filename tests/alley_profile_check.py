#!/usr/bin/env python3
"""Check the field boundaries and pass costs used by the A500 alley meter."""
import gzip
import pickle
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from a500_profile import (Profile, alley_fields, completed_alley_passes, display_costs,
                          longest_no_event, main_calls, presenter_fields)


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
    red.counts[0xA00] = 1
    meta = dict(base=0, prog=(0xA00, 0xB00), syms=[
        (0x200, "rt_hle_pace_alley", "entries.o"), (0x300, "rt_clock_alley", "clock.o"),
        (0x400, "rt_hle_wait_alley", "entries.o"), (0x500, "rt_clock_wait", "clock.o"),
        (0x600, "_Z7realNowv", "RealTime.o"), (0x700, "rt_clock_spin", "clock.o"),
        (0x800, "rt_keep_ccr", "entries.o"), (0x810, "rt_pm_store_ccr", "entries.o"),
        (0x900, "rt_level3", "entries.o"), (0xA00, "g_560F", "program.o"),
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
    cadence()
    presenter_timing()
    costs()
    build_costs()
    display_work()
    print("alley-profile: ok (field boundaries, pacing and presenter cost attribution)")
