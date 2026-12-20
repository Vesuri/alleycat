#!/usr/bin/env python3
"""The A500's cycles by surface, from FS-UAE instruction profiles of named scenes (make profile,
docs/open-work.md item 25).

usage: a500_profile.py drive SCENE [OUT.pkl.gz]         (amiga/diag_run.sh's DRIVER; OUT
                                                         defaults to $PROFILE_OUT)
       a500_profile.py report PROFILE.pkl.gz [--top N]
       a500_profile.py compare A.pkl.gz B.pkl.gz
       a500_profile.py same A.pkl.gz B.pkl.gz           (exit 1 unless every PC's cycles match)
       a500_profile.py demand PROFILE.pkl.gz [--passes N]  (an alley profile at the reference's
                                                         pass rate, 1,200/56 a field by default)

- **A scene** is an input script (reference/input's form, SCENES) run on the A500 setup by
  tools/a500_tape.py to a state, then N vertical blanks more, then FIELDS fields profiled (`monitor profile`, every
  instruction's cycles, AmigaXDev's Barto reader). The capture is reduced
  (`amigaxdev.callprofile`, the call stacks rebuilt from JSR/BSR and SP) and deleted; the
  reduction keeps the ELF's symbols and the run's base, so a report needs no build.
- **The surfaces.** Each cycle goes to the innermost frame of its stack, the PC included, that a
  surface owns, by the runtime's names (never a guest address): the DLIs (`dlieval`,
  `dlicode`, the presenter's DLI steps, `rt_dli_*`, and the cache entries' code, which runs in
  `rt_dli_cache`: its run's address is kept with the profile), the collisions and PM (`collide`, `rt_collide_*`,
  `rt_pm_store`), the presenter, the OS VBI (`vbi.cpp`), the sound, the guest clock, the waits
  (the pacing rows' and the clock's), interrupt delivery. Generated code under no owner is main
  code; under the interrupt delivery it is the guest's VBI. Kickstart, STOP and the exception
  gaps are their own lines.
- **Comparison.** The cycle-exact A500 profiles use deterministic mode by default.
  `same` checks repetition at every PC. `compare` shows the change by surface and
  reports the alley's work counts and costs per call.
"""
from __future__ import annotations

import argparse
import bisect
import collections
import csv
import gzip
import json
import os
import pickle
import re
import subprocess
import sys
import time
from itertools import groupby
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, os.environ.get("AMIGA_PYLIB", os.path.expanduser("~/.local/share/amiga/pylib")))
from amigaxdev.callprofile import Reduction  # noqa: E402

# name: (input, stops, start state, VBIs after it, fields). The input is the scene's own, in
# reference/input's form. The long START press gets the benchmark past the title.
START = "title+90 start down; title+160 start up"
PLAY = START + "; play+20 joy0 right; play+590 joy0 centre"
SCENES = {
    "title": ("", "game-entry,title", "title", 120, 100),
    "convert": ("", "game-entry,title", "title", 0, 40),
    "alley": (PLAY, "game-entry,title,play", "play", 60, 20),
    "alley-walk-in": (PLAY, "game-entry,title,play", "play", 60, 400),
    "alley-keys": (START, "game-entry,title,play", "play", 1, 0),
    "alley-joystick": (START, "game-entry,title,play", "play", 60, 20),
    "alley-fence": (START, "game-entry,title,play", "play", 0, 40),
    "alley-fence-long": (START, "game-entry,title,play", "play", 0, 250),
    # The automatic walk-in, the stick centred: from the first playable frame until the guest
    # has finished it and the displayed sprite 0 is at the centre (fields 0: until then).
    "alley-walk-centre": (START, "game-entry,title,play", "play", 0, 0),
}
WALK_CENTRE = 0x78         # $9912's initial walk-in target, reached at $64BB (tools/a500_walk_in.py)
WALK_LIMIT = 1500          # fields: a walk-in that has not ended by then fails the scene
# The guest's progress in a window: the main loops' passes (reference/budget.tsv's pass heads)
# and the title's attract steps, the first instruction after `DEC $9913` goes negative in
# title_frame_code (`LDA #$50` at $577D, DERIVED from the code: one step every 81 passes).
MARKS = (("attract steps", 0x577D),)
TITLE_COUNTERS = {
    "waits": "g_pace.waits[2]",
    "spins": "g_pace.spins[2]",
    "dropped_cycles": "g_pace.dropped[2]",
    "built": "g_presentStats.frames",
    "unchanged": "g_presentStats.unchanged",
}
ALLEY_COUNTERS = {
    "waits": "g_pace.waits[0]", "spins": "g_pace.spins[0]", "dropped_cycles": "g_pace.dropped[0]",
    "calls66ba": "g_pace.calls66ba", "built": "g_presentStats.frames",
    "unchanged": "g_presentStats.unchanged", "converted": "g_presentStats.converted",
    "recoloured": "g_presentStats.recoloured", "sprites_kept": "g_presentStats.spritesKept",
    "dlis": "(g_dliCount + g_dliEvaluated)", "replayed": "g_dliReplayed",
    "tabled": "g_dliTabled", "refilled": "g_dliRefilled",
}
SURFACES = ("main", "guest vbi", "dli", "collide", "present", "os vbi", "sound", "clock",
            "wait", "delivery", "other", "rom", "stop", "exception")
OBJDUMP = os.environ.get("OBJDUMP", os.path.expanduser("~/.local/opt/bin/m68k-amiga-elf-objdump"))


def symbols(elf: Path) -> tuple[list, dict, tuple]:
    """(sorted [(addr, name, object)], {name: addr}, program.o's range) from the ELF and map."""
    objs = {}
    lo = hi = None
    mp = elf.with_suffix(".map").read_text().splitlines()
    for i, ln in enumerate(mp):
        m = re.match(r"^ \.text\.(\S+)\s*$", ln)
        if m and i + 1 < len(mp):
            m2 = re.match(r"^\s+0x[0-9a-f]+\s+0x[0-9a-f]+\s+(\S+)", mp[i + 1])
            if m2:
                objs[m.group(1)] = Path(m2.group(1)).name
        m = re.match(r"^ \.text\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)\s+(\S+)", ln)
        if m and int(m.group(2), 16):
            a, n, o = int(m.group(1), 16), int(m.group(2), 16), Path(m.group(3)).name
            objs[("range", o)] = (a, a + n)
            if o == "program.o":
                lo, hi = a, a + n
    if lo is None:
        raise SystemExit("a500_profile: no program.o in the map")
    out = subprocess.run([OBJDUMP, "-t", str(elf)], capture_output=True, text=True, check=True).stdout
    syms = []
    for ln in out.splitlines():
        m = re.match(r"^([0-9a-f]{8}) .{7} \.text\s+[0-9a-f]+ (\S+)$", ln)
        if not m:
            continue
        a, n = int(m.group(1), 16), m.group(2)
        if n.startswith(".") or n.startswith("_GLOBAL"):
            continue
        o = objs.get(n)
        if o is None:
            for k, (r0, r1) in ((k, v) for k, v in objs.items() if isinstance(k, tuple)):
                if r0 <= a < r1:
                    o = k[1]
                    break
        syms.append((a, n, o or "?"))
    syms.sort()
    return syms, {n: a for a, n, _ in syms}, (lo, hi)


def surface(name: str, obj: str) -> str:
    """The surface a runtime function belongs to, by its object and name; '' for none."""
    if obj == "program.o":
        return ""
    if obj in ("dlieval.o", "dlicode.o") or re.search(r"Dli|dliCode|rt_dli_|_dli", name):
        return "dli"
    if obj == "collide.o" or re.search(r"rt_collide|rt_pm_store|rt_present_pm|presentPm|pmSegments", name):
        return "collide"
    if re.search(r"rt_clock_wait|rt_clock_spin|rt_hle_wait|rt_hle_pace", name):
        return "wait"
    if obj in ("present.o", "Display.o", "CopperList.o", "Bitmap.o", "Sprite.o", "Palette.o",
               "Palette24Bit.o") or name.startswith("rt_present"):
        return "present"
    if obj == "vbi.o":
        return "os vbi"
    if obj in ("sound.o", "Audio.o"):
        return "sound"
    if obj == "clock.o":
        return "clock"
    if re.search(r"rt_level|rt_vbi_service|rt_vbi_present|rt_dli_service|VbiDelivery", name) or \
            obj == "VbiDelivery.o":
        return "delivery"
    if name in ("rt_run",):
        return ""
    return "other"


def deferred_vbi_labels() -> set[str]:
    # The Atari OS dispatches through VVBLKD at $E829. Its measured targets are
    # the generated roots that can appear after the runtime switches stacks.
    with (REPO / "annotations/indirect.csv").open() as src:
        rows = csv.DictReader(line for line in src if not line.startswith("#"))
        return {f"g_{int(target[1:], 16):04X}" for row in rows
                if row["image"] == "game" and row["site"] == "$E829"
                for target in row["targets"].split()}


class Attr:
    def __init__(self, syms, base, prog, dli_cache=None):
        self.addrs = [a + base for a, _, _ in syms]
        self.syms = syms
        self.prog = (prog[0] + base, prog[1] + base)
        self.dli_cache = dli_cache      # (address, size) of the run's rt_dli_cache: code runs there
        self.cache = {}
        vbi_labels = deferred_vbi_labels()
        self.vbi_entries = {addr + base for addr, name, _ in syms if name in vbi_labels}

    def func(self, pc: int) -> tuple[str, str]:
        if pc >= 0xF80000:
            return "Kickstart", "rom"
        if self.dli_cache and 0 <= pc - self.dli_cache[0] < self.dli_cache[1]:
            return "rt_dli_cache", "dlieval.o"
        i = bisect.bisect_right(self.addrs, pc) - 1
        if i < 0 or pc - self.addrs[i] > 0x20000:
            return hex(pc), "?"
        _, n, o = self.syms[i]
        if self.prog[0] <= pc < self.prog[1]:
            o = "program.o"
        return n, o

    def owner(self, fr) -> str:
        k = self.cache.get(fr)
        if k is None:
            if isinstance(fr, tuple):
                k = "rom" if fr[1] >= 0xF80000 else "delivery"
            elif isinstance(fr, str):
                k = {"stop": "stop", "exception": "exception"}.get(fr, "other")
            elif fr >= 0xF80000:
                k = "rom"
            else:
                n, o = self.func(fr)
                k = surface(n, o)
            self.cache[fr] = k
        return k


class Profile(Reduction):
    """amigaxdev.callprofile's reduction, which also keeps the cycles and the executions per
    (stack, PC), so a stack's own instructions can be owned by their function and a call from
    main code counted, and keeps a stack per CPU mode: main code and the runtime it calls run in
    user mode, the interrupts in supervisor mode on their own stack (SR's S bit in each record),
    which starts empty at each entry from user mode."""

    def __init__(self):
        super().__init__()
        self.at = collections.Counter()      # (stack, PC) -> cycles
        self.nat = collections.Counter()     # (stack, PC) -> executions
        self.delay_turns = collections.Counter()
        self.delay_samples = {}              # (turns, hit $41) -> (calls, cycles)
        self.delay_start = None
        self.replay_samples = {}             # (DLI index, steps or -1 on miss, encoded) -> (calls, cycles)
        self.replay_start = None
        self.replay_encoded = False
        self.build_probes = None
        self.build_active = None
        self.build_samples = {}
        self.display_probes = None
        self.publish_start = None
        self.publish_cycles = []
        self.presenter_events = []
        self.copper_bases = ()
        self.scanouts = []
        self.field_work = []
        self.picture_work = []
        self.picture = None
        self.work_probes = None
        self._work_cache = {}

    def scanout(self, field, accepted=True):
        from alley_scanout import latched_list, scanout_digest
        if self.scanouts:
            self.scanouts[-1]["pixels"] = scanout_digest(field.shot)
        if accepted:
            self.scanouts.append(dict(copper=latched_list(field, self.copper_bases),
                                      pixels=None, written=[]))

    def sample_work(self, field, stack, mark, cycles):
        present, level3, emit, convert, attr = self.work_probes
        if stack not in self._work_cache:
            irqs = [i for i, fr in enumerate(stack) if isinstance(fr, tuple)]
            caller = irqs[-1] if irqs else -1
            if present in stack[caller + 1:]:
                kind = "picture"
            elif caller >= 0 and present in stack[:caller]:
                kind = "nested"
            elif caller >= 0 and stack[caller][1] == level3:
                kind = "interrupt"
            elif caller < 0 and any(for_the_frame(attr, fr) for fr in stack):
                kind = "shared"
            else:
                kind = None
            self._work_cache[stack] = kind
        kind = self._work_cache[stack]
        if kind:
            field[kind] += cycles
        if mark == "present":
            self.picture = dict(field=len(self.fields) + 1, cycles=0, emission=0,
                                conversion=0, kind="unchanged")
        if self.picture is None or kind != "picture":
            return
        picture = self.picture
        picture["cycles"] += cycles
        if emit in stack:
            picture["emission"] += cycles
        if convert in stack:
            picture["conversion"] += cycles
        if mark and mark.startswith("publish"):
            picture["kind"] = "startup" if picture["emission"] else "changed"
        if mark and mark.startswith("return"):
            self.picture_work.append(picture)
            self.picture = None

    def sample_build(self, pc, stack, cycles, mode):
        start, kinds, returns, placement, copper = self.build_probes
        if pc == start:
            self.build_active = [mode, None, 0, 0, 0, 0]
        sample = self.build_active
        if sample is None or sample[0] != mode:
            return
        if pc in kinds and (sample[1] is None or kinds[pc] != "rebuilt"):
            sample[1] = kinds[pc]
        if pc in placement:
            sample[2] += 1
        if pc in copper:
            sample[4] += 1
        if any(frame in placement for frame in stack):
            sample[3] += cycles
        if any(frame in copper for frame in stack):
            sample[5] += cycles
        if pc in returns:
            if sample[1] is not None:
                row = self.build_samples.setdefault(sample[1], [0, 0, 0, 0, 0])
                for i, n in enumerate([1, *sample[2:]]):
                    row[i] += n
            self.build_active = None

    def sample_publication(self, mark, end):
        if mark.startswith("publish") and self.publish_start is not None:
            self.publish_cycles.append(end - self.publish_start)
            self.publish_start = None

    def feed(self, trace, end_pc=None):
        import struct
        from amigaxdev import barto
        from amigaxdev.callprofile import _opkind
        t = barto.load(str(trace))
        if t.pc_base:
            raise ValueError("relative-PC traces (.pc-base) are not supported")
        d, u, cache = t.data, struct.unpack_from, {}
        stack, sps, pend, pos = self._stack, self._sps, self._pend, self.pos
        sup = getattr(self, "_sup", None)       # the user stack while in supervisor mode
        mode = getattr(self, "_mode", None)
        stacks, selfc, counts, at, nat = self.stacks, self.self, self.counts, self.at, self.nat
        marks = {pc: name for name, pc in self.marks.items()}
        finished = False
        for f in t.fields:
            if end_pc is not None and any(pc == end_pc for pc, _, _ in t.instructions(f)):
                if self.copper_bases:
                    self.scanout(f, accepted=False)
                finished = True          # exclude the whole field that enters the pause
                break
            if self.copper_bases:
                self.scanout(f)
            work = collections.Counter()
            off, end = f.insn_off, f.insn_end
            tot = nopc = gap = 0
            while off < end:
                pc = None
                while True:
                    v = u("<I", d, off)[0]
                    off += 4
                    if v >= 0xffff0000:
                        break
                    if pc is None:
                        pc = v
                c = 0xffffffff - v
                sp = u("<I", d, off + 60)[0]
                sr = u("<I", d, off + 64)[0] & 0x2000
                off += 68
                if pc is not None and pc != 0x7fffffff and sr != mode:
                    if mode is not None:
                        if sr:              # into an interrupt: its own stack, empty
                            sup = (stack, sps)
                            stack, sps = (), ()
                        elif sup is not None:   # back to user mode: its stack again
                            stack, sps = sup
                            sup = None
                    mode = sr
                tot += c
                pos += c
                if pc is None:
                    nopc += c
                    stacks[stack + ("stop",)] += c
                    at[((), "stop")] += c
                    continue
                if pc == 0x7fffffff:
                    gap += c
                    pend = 3
                    stacks[stack + ("exception",)] += c
                    at[((), "exception")] += c
                    continue
                while sps and sp > sps[-1]:
                    stack, sps = stack[:-1], sps[:-1]
                if pend == 1:
                    stack, sps = stack + (pc,), sps + (sp,)
                elif pend == 3:
                    stack, sps = stack + (("irq", pc),), sps + (sp,)
                mark = marks.get(pc)
                if self.work_probes is not None:
                    self.sample_work(work, stack, mark, c)
                selfc[pc] += c
                counts[pc] += 1
                if self.build_probes is not None and (self.build_active is not None or pc == self.build_probes[0]):
                    if pc == self.build_probes[0]:
                        self.presenter_events.append((len(self.fields), tot - c, "build"))
                        self.publish_start = pos - c
                    elif self.build_active[0] == sr and pc in self.build_probes[2]:
                        self.presenter_events.append((len(self.fields), tot - c, "present"))
                    self.sample_build(pc, stack, c, sr)
                if mark is not None:
                    if mark == "delay_entry":
                        self.delay_start = pos - c
                    elif mark.startswith("turns"):
                        returned = u("<I", d, off - 68)[0]   # d0 at rt_clock_alley's RTS
                        turns = 1 + (returned >> 8)
                        self.delay_turns[turns] += 1
                        if self.delay_start is not None:
                            # The assembly entry masks the interrupts for the whole C call.
                            key = (turns, (returned & 255) == 0x41)
                            calls, cycles = self.delay_samples.get(key, (0, 0))
                            self.delay_samples[key] = calls + 1, cycles + pos - self.delay_start
                            self.delay_start = None
                    elif mark == "replay_start":
                        # rt_dli_run compares the little-endian VDSLST word in d7.
                        if u("<H", d, off - 40)[0] == 0xE376:
                            self.replay_start = pos - c
                            self.replay_encoded = False
                    elif mark == "replay_encode":
                        self.replay_encoded = True
                    elif mark in ("replay_hit", "replay_miss"):
                        if self.replay_start is not None:
                            index = u("<B", d, off - 52)[0]   # d4.b
                            steps = u("<H", d, off - 68)[0] if mark == "replay_hit" else -1
                            key = (index, steps, self.replay_encoded)
                            calls, cycles = self.replay_samples.get(key, (0, 0))
                            self.replay_samples[key] = calls + 1, cycles + pos - c - self.replay_start
                            self.replay_start = None
                    elif mark == "copper":
                        self.presenter_events.append((len(self.fields), tot - c, "copper"))
                    else:
                        self.events.append((len(self.fields), mark))
                        if self.copper_bases and mark.startswith("publish"):
                            self.scanouts[-1]["written"].append(u("<I", d, off - 68)[0])
                        self.sample_publication(mark, pos)
                        if mark == "present":
                            self.presenter_events.append((len(self.fields), tot - c, "present"))
                        elif mark == "built":
                            self.presenter_events.append((len(self.fields), tot - c, "convert"))
                        elif mark.startswith("publish"):
                            self.presenter_events.append((len(self.fields), tot - c, "present"))
                        elif mark.startswith("return"):
                            self.presenter_events.append((len(self.fields), tot - c, "outside"))
                stacks[stack] += c
                at[(stack, pc)] += c
                nat[(stack, pc)] += 1
                pend = _opkind(t, pc, cache)
            self.fields.append(dict(cycles=f.cycles, idle=f.idle, total=tot, nopc=nopc, gap=gap))
            if self.work_probes is not None:
                self.field_work.append(dict(work))
        self._stack, self._sps, self._pend, self.pos = stack, sps, pend, pos
        self._sup, self._mode = sup, mode
        return len(t.fields), finished


def owner(at: Attr, st: tuple, pc) -> str:
    """The surface of one instruction: its own function's, else the innermost frame's that a
    surface owns ("other", a helper such as memcpy, defers to its caller); generated code
    under the interrupt delivery is the guest's VBI, under no owner main code."""
    if isinstance(pc, str):
        return pc
    own = at.owner(pc)
    if own == "other":
        own = ""
    gen = not own and at.func(pc)[1] == "program.o"
    if not own:
        for fr in reversed(st):
            k = at.owner(fr)
            if k and k != "other":
                own = k
                break
    if gen:
        if own == "delivery" or pc in at.vbi_entries or any(fr in at.vbi_entries for fr in st):
            return "guest vbi"
        return own or "main"
    return own or "other"


def buckets(red: Profile, at: Attr) -> collections.Counter:
    res = collections.Counter()
    for (st, pc), c in red.at.items():
        res[owner(at, st, pc)] += c
    return res


# the surfaces that are not the runtime's: translated code and the waits
NOT_RUNTIME = ("main", "guest vbi", "wait")


def runtime_per_field(path: Path) -> tuple[dict, dict]:
    """A profile's meta and its cycles a field by surface (tools/feasibility.py --runtime)."""
    m, red, at = load(path)
    n = max(1, len(red.fields))
    return m, {s: c / n for s, c in buckets(red, at).items()}


def call_frame(at: Attr, st: tuple):
    """The frame of a runtime call from main code that a user-mode stack is in: the first
    runtime frame right under a frame of generated code, with no surface's frame beneath it
    (a DLI's evaluation runs generated code under rt_dli_eval_call). None in an interrupt's
    stack and outside such a call."""
    under = False
    for fr in st:
        if not isinstance(fr, int) or fr in at.vbi_entries:
            return None
        gen = at.func(fr)[1] == "program.o"
        if not gen:
            if under:
                return fr
            if at.owner(fr) not in ("", "other"):
                return None
        under = gen
    return None


def for_the_frame(at: Attr, fr) -> bool:
    """Work under a call from main code that is not the call's: the delivery's service, which
    runs in user mode under the code it interrupted, and the collision walk and the DLIs'
    evaluation, which visit each line once a frame, up to the access that needs it or at the
    VBI (docs/runtime.md, "Collisions"); and an interrupt's frame."""
    if not isinstance(fr, int):
        return True
    name, obj = at.func(fr)
    return (fr in at.vbi_entries or at.owner(fr) == "delivery" or
            (obj == "collide.o" and "walk" in name) or "dliEvalTo" in name)


ALLEY_PACING = ("rt_hle_pace_alley", "rt_clock_wait")
ENTRY_ALIASES = {"rt_keep_ccr": "rt_keep", "rt_pm_store_ccr": "rt_pm_store"}


def main_calls(path: Path, alley_pacing: bool = False) -> tuple[dict, dict, dict]:
    """The runtime calls main code makes in a profile (tools/feasibility.py --runtime): per
    entry, its calls a field and their bodies' cycles a field, and those cycles by surface. A
    body is every instruction under the call's frame but main code's, the guest VBI's and the
    waits' (NOT_RUNTIME), and but those under or in a function for_the_frame; a call is an
    execution of the entry's first instruction in its frame. For the alley also price the
    VCOUNT hook and the wait's setup call, whose sites are in the generated pacing row."""
    m, red, at = load(path)
    if not hasattr(red, "nat"):
        raise ValueError(f"{path}: no executions per stack (a profile from before they were "
                         f"kept): run make profile again")
    n = max(1, len(red.fields))
    calls, body, surf, memo = (collections.Counter(), collections.Counter(),
                               collections.Counter(), {})
    for (st, pc), c in red.at.items():
        if st not in memo:
            fr = call_frame(at, st)
            pacing = False
            if alley_pacing and st and all(isinstance(f, int) for f in st):
                root = fr if fr is not None else st[0]
                if at.func(root)[0] == "rt_hle_pace_alley":
                    fr, pacing = root, True
                elif at.func(root)[0] == "rt_hle_wait_alley":
                    setup = st[st.index(root) + 1:]
                    if setup and at.func(setup[0])[0] == "rt_clock_wait":
                        fr, pacing = setup[0], True
            memo[st] = (fr, pacing, fr is not None and any(
                for_the_frame(at, f) for f in st[st.index(fr):]))
        fr, pacing, frame_work = memo[st]
        if fr is None:
            continue
        name = at.func(fr)[0]
        name = ENTRY_ALIASES.get(name, name)
        if pc == fr and st[-1] == fr:
            calls[name] += red.nat[(st, pc)]
        own = owner(at, st, pc)
        if (own in NOT_RUNTIME and not (pacing and own == "wait")) or frame_work or for_the_frame(at, pc):
            continue
        body[name] += c
        if own not in NOT_RUNTIME:
            surf[own] += c
    names = set(calls) | set(body)
    return (m, {k: (calls[k] / n, body[k] / n) for k in names},
            {k: v / n for k, v in surf.items()})


def completed_alley_passes(path: Path) -> float:
    """Generated delay exits per captured field, for the observed hook calls per pass."""
    m, red, _ = load(path)
    address = next((pc + m["base"] for pc, name, _ in m["syms"] if name == "g_560F"), None)
    return red.counts.get(address, 0) / max(1, len(red.fields))


def alley_marks(elf, by, base):
    marks = {name: base + by[symbol] for name, symbol in (
        ("vbi", "rt_vbi_service"), ("swap", "_Z11presentSwapv"), ("drop", "_Z14presentRestartv"),
        ("present", "rt_vbi_present"), ("built", "_Z14presentConvertv"),
        ("passes", "g_55E3"), ("calls66ba", "g_5607"), ("delay_calls", "rt_hle_pace_alley"),
        ("delay_entry", "rt_clock_alley"))}
    if "_Z13presentCopperv" in by:
        marks["copper"] = base + by["_Z13presentCopperv"]
    for symbol, event, pattern in (
        ("rt_vbi_present", "return", r"rts\s*$"),
        ("rt_clock_alley", "turns", r"rts\s*$"),
        ("_Z11displayShowi", "publish", r"move\.l\s+d0,\s*(?:0x)?dff080\b"),
    ):
        insns = subprocess.check_output([OBJDUMP, "-d", f"--disassemble={symbol}", str(elf)], text=True)
        pcs = [int(m[1], 16) for ln in insns.splitlines() if (m := re.match(
            r"\s*([0-9a-f]+):\s+(?:[0-9a-f]{4}\s+)+" + pattern, ln))]
        if not pcs or (event == "publish" and len(pcs) != 1):
            raise ValueError(f"{symbol}: cannot locate {event} in {elf.name}")
        marks.update({f"{event}{i}": base + pc for i, pc in enumerate(pcs)})
    # Price the whole append, including the slot checks before the cache call. Its miss
    # branch and the increment that closes a successful record identify the outcomes.
    insns = subprocess.check_output([OBJDUMP, "-d", "--disassemble=rt_dli_run", str(elf)], text=True)
    start = re.search(r"^\s*([0-9a-f]+):[^\n]+\bmove\.w\s+6496\(a1\),d2\s*$", insns, re.M)
    call = re.search(r"^\s*[0-9a-f]+:[^\n]+\bjsr\s+\d+\(a6\)\s*\n"
                     r"[^\n]+\bbeq\.w\s+([0-9a-f]+)\s", insns, re.M)
    hit = re.search(r"^\s*([0-9a-f]+):[^\n]+\baddq\.b\s+#1,d3\s*$", insns, re.M)
    if not start or not call or not hit:
        raise ValueError(f"rt_dli_run: cannot locate replay outcomes in {elf.name}")
    marks.update(replay_start=base + int(start[1], 16), replay_miss=base + int(call[1], 16),
                 replay_hit=base + int(hit[1], 16), replay_encode=base + by["rt_dli_encode"])
    return marks


def build_probes(elf, by, base):
    """Classify presentBuild by the counter it increments on a successful return."""
    out = subprocess.check_output([OBJDUMP, "-d", "--disassemble=_Z12presentBuildi", str(elf)], text=True)
    kinds, returns = {}, set()
    categories = {"": "rebuilt", "+0x16": "unchanged", "+0x1e": "recoloured"}
    for ln in out.splitlines():
        if not (m := re.match(r"\s*([0-9a-f]+):\s+(?:[0-9a-f]{4}\s+)+(.+)", ln)):
            continue
        pc, insn = base + int(m[1], 16), m[2]
        if insn == "rts":
            returns.add(pc)
        # With several returns sharing the increment, GCC can emit a load/add/store.
        if write := re.match(r"(?:addq\.l\s+#1|move\.l\s+d[0-7]),\w+ "
                             r"<g_presentStats(\+0x[0-9a-f]+)?>", insn):
            if (offset := write[1] or "") in categories:
                kinds[pc] = categories[offset]
    placement = {base + a for n, a in by.items() if n.startswith("_ZN12_GLOBAL__N_1L9placeDlisE")}
    copper = {base + a for n, a in by.items() if n.startswith("_ZN12_GLOBAL__N_1L11buildCopperE")}
    if not returns or not placement or not copper or set(kinds.values()) != set(categories.values()):
        raise ValueError(f"cannot locate the presenter build outcomes in {elf.name}")
    return base + by["_Z12presentBuildi"], kinds, returns, placement, copper


def display_probes(elf, by, base):
    """Locate plane copy work and PM source and sprite row stores, including inlined code."""
    def instructions(symbol):
        out = subprocess.check_output([OBJDUMP, "-d", f"--disassemble={symbol}", str(elf)], text=True)
        return {int(m[1], 16): m[2] for line in out.splitlines() if (m := re.match(
            r"\s*([0-9a-f]+):\s+(?:[0-9a-f]{4}\s+)+(.+)", line))}

    patch = next(name for name in by if "15patchSpriteRowsE" in name)
    ops = instructions("_Z14presentConvertv") | instructions("_Z12presentBuildi") | instructions(patch)
    pm_page = next((name for name in by if "12selectPmPageE" in name), None)
    if pm_page:
        ops.update(instructions(pm_page))
    addr2line = re.sub(r"objdump$", "addr2line", OBJDUMP)
    out = subprocess.run([addr2line, "-a", "-f", "-C", "-i", "-e", str(elf)],
                         input="\n".join(map(hex, ops)), capture_output=True, text=True, check=True).stdout
    copies, stores, widths = set(), set(), {}
    selection, source_stores = set(), set()
    for part in re.split(r"(?m)^(?=0x[0-9a-f]+$)", out):
        if not part:
            continue
        address, scope = part.split("\n", 1)
        pc = int(address, 16)
        op = ops[pc]
        if re.search(r"(?m)^copyPlanes$", scope):
            copies.add(base + pc)
            if move := re.fullmatch(r"move\.([wl])\s+\(a\d\)\+?,\(a\d\)\+?", op):
                widths[base + pc] = 2 if move[1] == "w" else 4
        if ("patchSpriteObject<" in scope and
                re.fullmatch(r"move\.w\s+d\d,\(0,a\d,d\d\.[wl]\)", op)):
            stores.add(base + pc)
        if re.search(r"(?m)^(?:selectPmRows$|(?:\(anonymous namespace\)::)?selectPmPage\b)", scope):
            selection.add(base + pc)
            if re.fullmatch(r"move\.b\s+d\d,\((?:0,)?a\d(?:,[ad]\d\.[wl])?\)", op):
                source_stores.add(base + pc)
    if not copies or not widths or not stores or len(source_stores) != 1:
        raise ValueError(f"cannot locate the plane copies or PM row stores in {elf.name}")
    return copies, widths, stores, selection, source_stores


FIELD_COUNTS = ("field", "vbi", "accepted", "dropped", "built", "changed", "unchanged",
                "pending", "published", "late", "carried", "missed", "passes", "calls66ba", "delay_calls")
PRESENTER_PHASES = ("build", "copper", "convert", "present", "outside", "unknown")
FIELD_COLUMNS = (*FIELD_COUNTS, "presenter_at_start", *(f"{p}_cycles" for p in PRESENTER_PHASES))
WORK_KINDS = ("interrupt", "nested", "picture", "shared")
WORK_COLUMNS = tuple(f"{kind}_work_cycles" for kind in WORK_KINDS)


def field_work(work):
    return {column: work.get(kind, 0) for column, kind in zip(WORK_COLUMNS, WORK_KINDS)}


def alley_fields(red):
    """Count build and publication events by physical field, with deadlines from their VBIs."""
    rows = [dict.fromkeys(FIELD_COUNTS, 0) for _ in red.fields]
    for i, row in enumerate(rows):
        row["field"] = i + 1
    vbi = next_source = source = built = None
    accepted = wrote = False
    on_time = set()
    for field, event in red.events:
        row = rows[field]
        if event == "vbi":
            row["vbi"] += 1
            vbi, accepted = field, False
        elif event == "swap":
            next_source = vbi
            accepted = True
            if vbi is not None:
                rows[vbi]["accepted"] += 1
                rows[vbi]["pending"] += 1
        elif event == "drop":
            if vbi is not None and not accepted:   # presentSwap also calls presentRestart
                rows[vbi]["dropped"] += 1
        elif event == "present":
            source, next_source = next_source, None
            built, wrote = None, False
        elif event == "built":
            row["built"] += 1
            built = field
        elif event.startswith("publish"):
            row["published"] += 1
            wrote = True
            if source is None:
                row["carried"] += 1
            elif field > source:
                row["late"] += 1
            else:
                on_time.add(source)
            if built is not None:
                rows[built]["changed"] += 1
        elif event.startswith("return"):
            if built is not None and not wrote:
                rows[built]["unchanged"] += 1
                if field == source:
                    on_time.add(source)
            if source is not None:
                rows[source]["pending"] -= 1
            source = built = None
        else:
            row[event] += 1
    for field, row in enumerate(rows):
        row["missed"] = int(field not in on_time or row["vbi"] != 1 or bool(row["dropped"]))
    return rows


def longest_presenter_phases(red):
    """Measure complete phases, including interrupt time in the preemptible phases."""
    starts = [0]
    for field in red.fields:
        starts.append(starts[-1] + field["total"])
    previous = None
    longest = {}
    for field, offset, phase in red.presenter_events:
        now = starts[field] + offset
        if previous and previous[0] in ("build", "copper", "convert"):
            kind, at, first = previous
            longest[kind] = max(longest.get(kind, (0, 0, 0)), (now - at, first, field + 1))
        previous = phase, now, field + 1
    return longest


def presenter_fields(red):
    """Elapsed cycles between presenter markers, including any interrupt that preempts them."""
    events = iter(red.presenter_events)
    event = next(events, None)
    phase = "unknown"                  # a capture can begin inside a build or conversion
    records = []
    for i, field in enumerate(red.fields):
        start, previous = phase, 0
        cycles = dict.fromkeys(PRESENTER_PHASES, 0)
        while event is not None and event[0] == i:
            _, offset, following = event
            cycles[phase] += offset - previous
            phase, previous = following, offset
            event = next(events, None)
        cycles[phase] += field["total"] - previous
        records.append(dict(presenter_at_start=start, **{f"{k}_cycles": v for k, v in cycles.items()}))
    return records


def longest_no_event(rows, name):
    return max((sum(1 for _ in run) for has_event, run in groupby(rows, lambda row: bool(row[name]))
                if not has_event), default=0)


def sample(g, counters):
    if not counters:
        return {}
    output = g.cmd('printf "' + " %u" * len(counters) + '\\n", ' + ", ".join(counters.values()))
    values = output.split()
    if len(values) != len(counters) or not all(v.isdecimal() for v in values):
        raise ValueError(f"gdb could not sample profile counters: {output}")
    return dict(zip(counters, map(int, values)))


def deltas(before, after):
    return {key: (after[key] - start) & 0xFFFFFFFF for key, start in before.items()}


def capture_fields(g, red, capture, fields, end_pc=None):
    try:
        g.cmd(f'monitor profile {fields} "" "{capture}"', timeout=240)
        got, stopped = red.feed(str(capture), end_pc)
        if got != fields:
            raise ValueError(f"FS-UAE captured {got} fields, requested {fields}")
        return stopped
    finally:
        capture.unlink(missing_ok=True)


def capture_keys(g, t, v0, red, capture, pause_pc, initial):
    import a500_tape as A
    events = [e for e in A.script(REPO / "reference/input/keys.txt", set())
              if e["state"] == "play" and e["control"] == "key"][:2]
    if len(events) != 2 or events[0]["value"] != "$21" or events[1]["value"] != "none":
        raise ValueError("keys cadence needs the space-bar press and release")
    key_sent = False
    while len(red.fields) < 450:
        v = g.value("g_vbiCount")
        while events and v >= v0 + events[0]["n"]:
            event = events.pop(0)
            t.apply(event)
            key_sent = True
            t.log(f"applied {event['control']} {event['value']} vblank={v}")
        before = sample(g, ALLEY_COUNTERS)
        fields = 1 if key_sent else max(1, min(40, v0 + events[0]["n"] - v))
        if capture_fields(g, red, capture, fields, pause_pc):
            t.log(f"reached pause vblank={g.value('g_vbiCount')}")
            return deltas(initial, before), v
    raise ValueError("keys cadence did not reach pause within 450 emulated fields")


def capture_walk_centre(g, t, red, capture):
    """Profile until the guest's walk-in has ended at the centre and the list on show puts
    sprite 0 there: 10 fields a capture, then 1 from X 100 on. Returns the fields of the
    first alley list (its 25 DLI requests, the walk-in flag set), of the guest's arrival and of
    the displayed arrival, counted from the capture's start."""
    shown = "g_presentStats.shown"
    counters = {
        "x": "*(unsigned char *)(rt_guest + 0x9987)",
        "walk": "*(unsigned char *)(rt_guest + 0x990F)",
        "dlis": f"((unsigned char *)&'(anonymous namespace)::s_listDlis')[{shown}]",
        "sprpos": f"g_present.sprites[{shown}][0]",
        "sprctl": f"g_present.sprites[{shown}][1]",
    }
    marks = dict(first=None, guest=None, shown=None)
    while len(red.fields) < WALK_LIMIT:
        now = sample(g, counters)
        # present.cpp: HSTART = 2*HPOS + 40, its low bit in SPRxCTL
        hstart = (now["sprpos"] & 255) * 2 + (now["sprctl"] & 1)
        shown_x = (hstart - 40) // 2 if hstart else -1
        n = len(red.fields)
        if marks["first"] is None and now["dlis"] == 25 and now["walk"] == 1:
            marks["first"] = n
        if marks["guest"] is None and not now["walk"] and now["x"] == WALK_CENTRE:
            marks["guest"] = n
        if marks["shown"] is None and shown_x == WALK_CENTRE and now["x"] == WALK_CENTRE:
            marks["shown"] = n
        if marks["guest"] is not None and marks["shown"] is not None:
            t.log("walk-centre " + " ".join(f"{k}={v}" for k, v in marks.items()))
            return marks
        capture_fields(g, red, capture, 1 if now["x"] >= 100 else 10)
    raise ValueError(f"alley-walk-centre: the walk-in did not end within {WALK_LIMIT} fields")


def guest_checkpoint(g):
    from alley_scanout import CHECKPOINT
    expressions = {addr: f"*(unsigned char *)(rt_guest + {addr})" for addr in CHECKPOINT}
    return tuple(sample(g, expressions).values())


def capture_scanout(g, t, red, capture, scene, fields):
    from alley_scanout import schedule
    checkpoints, applied = [], []
    events = {offset: (control, value) for offset, control, value in schedule(scene)}
    for offset in range(1, fields + 1):
        if offset in events:
            control, value = events[offset]
            t.apply(dict(control=control, value=value))
            applied.append((offset, control, value))
        capture_fields(g, red, capture, 1)
        checkpoints.append(guest_checkpoint(g))
    return checkpoints, applied


def close_scanout(g, red, capture):
    from amigaxdev import barto
    for accepted in (True, False):
        try:
            g.cmd(f'monitor profile 1 "" "{capture}"', timeout=60)
            field, = barto.load(str(capture)).fields
            red.scanout(field, accepted)
        finally:
            capture.unlink(missing_ok=True)


def drive(scene: str, out: Path) -> int:
    import a500_tape as A
    from alley_scanout import SCENES as scanout_scenes, START_INPUT
    optical = scene in scanout_scenes
    if optical:
        fields, _ = scanout_scenes[scene]
        tape, stops, state, after = START_INPUT, "game-entry,title,play", "play", 0
    else:
        tape, stops, state, after, fields = SCENES[scene]
    st = A.states()
    events = []
    for ev in filter(None, (e.strip() for e in tape.split(";"))):
        when, control, value = ev.split()
        st_, n = when.split("+")
        events.append({"state": st_, "n": int(n), "control": control, "value": value})
    if scene == "alley-joystick":
        events.extend(e for e in A.script(REPO / "reference/input/joystick.txt", set())
                      if e["state"] == "play")
    run = Path(os.environ["ALLEYCAT_RUN"])
    if not run.is_absolute():
        run = REPO / "amiga" / run
    elf = Path(os.environ["ALLEYCAT_ELF"])
    if not elf.is_absolute():
        elf = REPO / "amiga" / elf
    g = A.Gdb(int(os.environ["DEBUG_PORT"]), str(run), str(elf),
              os.environ.get("GDB", "m68k-amiga-elf-gdb"))
    alley = scene.startswith("alley")
    A.require_harness(g, "key", "input", "fields", "exact-fields", "gapless-profile")
    syms, by, prog = symbols(elf)
    log = out.with_suffix("").with_suffix(".txt")
    capture = out.with_suffix("").with_suffix(".bin")
    with open(log, "w") as o:
        t = A.Tape(g, st, events, stops.split(","), o)
        # Advance with the tape to its state-relative VBI. For the short alley
        # window stop one VBI earlier to align the counter reads at a sync.
        limit = max(0, after - 1) if alley else after
        v = t.run(limit, (state, limit - 1), 6000)
        if v < 0 or state not in t.reached:
            t.log(f"missed {state}")
            return 1
        v0 = t.reached[state]
        if alley and not optical and ("key", f"{A.CONSOLE['start']:02x}") in t.held:
            t.apply({"control": "start", "value": "up"})
        if scene.startswith("alley-fence"):
            import a500_steer
            if not a500_steer.steer(t, g, ["room"], v0 + 1800, o, until_approach=True):
                return 1
        if optical:
            # A profile started at the play PC starts at the next sync. No
            # fields command here, as that would consume a whole source field.
            g.cmd("delete")
            if not all(event.get("done") for event in events):
                raise ValueError("play reached before the title input script finished")
        elif alley:
            # A state/VBI breakpoint may be mid-field. Cross a sync and take the
            # next snapshot at a known field boundary for counters and instruction marks.
            g.cmd("delete")
            g.cmd("monitor fields 1", timeout=60)
            v = g.value("g_vbiCount")
            # The alignment field may have missed its VBI. Reach the scene's
            # requested guest VBI at a field boundary before measuring it.
            for _ in range(after):
                if v >= v0 + after:
                    break
                g.cmd("monitor fields 1", timeout=60)
                v = g.value("g_vbiCount")
            if v != v0 + after and after:
                raise ValueError(f"{scene}: cannot align to {state}+{after}, reached {state}+{v - v0}")
        t.log(f"start vblank={v} ({state}+{1 if optical else v - v0})")
        if not alley:
            g.cmd("delete")
        base = (g.value("(long)&rt_vbi_service") & 0xFFFFFFFF) - by["rt_vbi_service"]
        dli_cache = (g.value("(long)&rt_dli_cache") & 0xFFFFFFFF, g.value("sizeof(rt_dli_cache)"))
        counters = ALLEY_COUNTERS if alley else TITLE_COUNTERS if scene == "title" else {}
        before = sample(g, counters)
        t0 = time.time()
        red = Profile()
        if alley:
            red.marks = alley_marks(elf, by, base)
            red.build_probes = build_probes(elf, by, base)
            red.display_probes = display_probes(elf, by, base)
            emit = next(addr for name, addr in by.items() if "10emitCopperE" in name)
            red.work_probes = (base + by["rt_vbi_present"], base + by["rt_level3"],
                               base + emit, base + by["_Z14presentConvertv"],
                               Attr(syms, base, prog, dli_cache))
        if optical:
            # alley_marks verifies the COP1LC instruction uses d0, sampled at the store.
            red.copper_bases = tuple(sample(g, {
                i: f"g_present.copperChip[{i}]" for i in range(3)}).values())
            if 0 in red.copper_bases or len(set(red.copper_bases)) != 3:
                raise ValueError("invalid Copper list bases")
            anchor = guest_checkpoint(g)
        if scene == "alley-keys":
            counts, v1 = capture_keys(g, t, v0, red, capture, base + by["g_72C2"], before)
        else:
            if optical:
                checkpoints, applied = capture_scanout(g, t, red, capture, scene, fields)
            elif scene == "alley-walk-centre":
                walk = capture_walk_centre(g, t, red, capture)
            else:
                chunk = 40 if alley else fields
                for start in range(0, fields, chunk):
                    capture_fields(g, red, capture, min(chunk, fields - start))
            v1 = g.value("g_vbiCount")
            counts = deltas(before, sample(g, counters))
            if optical:
                close_scanout(g, red, capture)
        t.log(f"profiled fields={len(red.fields)} vblank={v1} seconds={time.time() - t0:.0f}")
        meta = dict(scene=scene, state=state, after=1 if optical else v - v0, vblank=(v, v1), base=base,
                    syms=syms, prog=prog, dli_cache=dli_cache, elf_size=elf.stat().st_size,
                    setup=os.environ.get("AMIGA_SETUP", "a500"),
                    deterministic=os.environ.get("DETERMINISTIC", "0") == "1")
        if alley:
            rows = alley_fields(red)
            if not rows or not sum(r["passes"] for r in rows):
                raise ValueError("the alley capture contains no main-loop passes")
            meta["alley_counters"] = counts
            meta["replay_scope"] = "append"
            if optical:
                meta.update(scanout_states=checkpoints, scanout_events=applied, scanout_anchor=anchor)
            if scene == "alley-walk-centre":
                meta["walk_centre"] = walk
        elif scene == "title":
            meta["title_counters"] = counts
        t.quit(run)
        quit_txt = run / "dh1/quit.txt"
        if not quit_txt.exists() or quit_txt.read_text().split()[-1:] != ["0"]:
            raise ValueError(f"{scene}: profile run did not quit cleanly")
        if alley:
            with log.with_suffix(".fields.csv").open("w", newline="") as fp:
                ledger = csv.DictWriter(fp, (*FIELD_COLUMNS, *WORK_COLUMNS))
                ledger.writeheader()
                ledger.writerows(row | stages | field_work(work)
                                 for row, stages, work in zip(rows, presenter_fields(red), red.field_work))
        red.work_probes = None
        red._work_cache.clear()
        with gzip.open(out, "wb") as f:
            pickle.dump(dict(meta=meta, red=red.__dict__), f)
        t.log(f"saved {out.name}")
    return 0


def load(path: Path) -> tuple[dict, Profile, Attr]:
    with gzip.open(path, "rb") as f:
        d = pickle.load(f)
    red = Profile.__new__(Profile)
    red.__dict__.update(d["red"])
    m = d["meta"]
    return m, red, Attr(m["syms"], m["base"], m["prog"], m.get("dli_cache"))


def execution_cycles(red: Profile):
    """Inclusive work below each call, excluding interrupts that preempt that call."""
    totals = collections.Counter()
    for stack, cycles in red.stacks.items():
        calls = set()
        for frame in reversed(stack):
            if isinstance(frame, tuple):
                break
            calls.add(frame)
        for call in calls:
            totals[call] += cycles
    return totals


def display_costs(red: Profile, meta: dict) -> list[str]:
    if not (probes := getattr(red, "display_probes", None)):
        return []
    copies, widths, stores, selection, source_stores = probes
    inclusive = execution_cycles(red)
    out = []
    for name in ("buildSprites", "patchSpriteRows", "presentConvert"):
        pcs = [pc + meta["base"] for pc, symbol, _ in meta["syms"] if name in symbol]
        calls = sum(red.counts[pc] for pc in pcs)
        if not calls:
            continue
        cycles = sum(inclusive[pc] for pc in pcs)
        line = f"  {name}: {calls} calls, {cycles / calls:,.1f} inclusive cycles each"
        if name == "patchSpriteRows" and (rows := sum(red.counts[pc] for pc in stores)):
            line += f", {rows} sprite rows changed, {cycles / rows:,.1f} cycles per changed row"
        out.append(line)
    selected_cycles = sum(red.self[pc] for pc in selection)
    rows = sum(red.counts[pc] for pc in source_stores)
    line = f"  PM source selection: {selected_cycles:,} attributed cycles, {rows} page rows changed"
    if rows:
        line += f", {selected_cycles / rows:,.1f} cycles per changed page row"
    out.append(line)
    cycles = sum(red.self[pc] for pc in copies)
    copied = sum(red.counts[pc] * width for pc, width in widths.items())
    line = f"  copyPlanes: {cycles:,} attributed cycles, {copied:,} bytes"
    if copied:
        line += f", {cycles * 126 / copied:,.1f} cycles per 3-plane row"
    out.append(line)
    if samples := red.publish_cycles:
        out.append(f"  build to COP1LC: {len(samples)} complete publications, "
                   f"{sum(samples) / len(samples):,.0f} cycles mean, {max(samples):,} longest (elapsed)")
    for phase, (cycles, first, last) in longest_presenter_phases(red).items():
        out.append(f"  longest {phase}: {cycles:,} elapsed cycles (fields {first}–{last})")
    return out


def progress(red: Profile, m: dict) -> list[str]:
    """The guest's passes and attract steps in the window, and the frames: the vertical blanks
    the delivery served (rt_vbi_service), the frames handed to the presenter (presentSwap), those
    skipped while the presenter was busy, and the lists published, emitted and patched."""
    n = max(1, len(red.fields))
    at = {nm: a + m["base"] for a, nm, _ in m["syms"]}

    def entries(name):
        return red.counts.get(at[name], 0) if name in at else 0

    out = []
    heads = []
    for ln in (REPO / "reference" / "budget.tsv").read_text().splitlines():
        f = ln.split("\t")
        if len(f) >= 3 and f[0] == "pass":
            heads.append((f[2], int(f[1][1:], 16)))
    for name, addr in heads + [(k, a) for k, a in MARKS]:
        k = entries(f"g_{addr:04X}")
        if k:
            out.append(f"  {name} (${addr:04X}): {k} ({k / n:.2f} a field)")
    v, s = entries("rt_vbi_service"), entries("_Z11presentSwapv")
    out.append(f"  frames: {v} vertical blanks served, {s} sent to the presenter, {v - s} dropped, "
               f"{entries('_Z11displayShowi')} published, "
               f"{entries('_ZN12_GLOBAL__N_1L10emitCopperEib')} Copper lists emitted")
    if counts := m.get("title_counters"):
        out.append(f"  title: {counts['built']} built, {counts['unchanged']} unchanged, "
                   f"{counts['spins']}/{counts['waits']} waits spun, "
                   f"{counts['dropped_cycles']} guest cycles dropped")
    if counts := m.get("alley_counters"):
        rows = alley_fields(red)
        totals = {key: sum(row[key] for row in rows) for key in FIELD_COUNTS if key != "field"}
        missing = sum(row["vbi"] == 0 for row in rows)
        out.append(f"  cadence: {len(rows)} complete fields, {totals['vbi']} VBIs served, "
                   f"{missing} fields without a VBI, {totals['accepted']} accepted, "
                   f"{totals['dropped']} dropped")
        out.append(f"  cadence: {totals['built']} builds, {totals['changed']} changed, "
                   f"{totals['unchanged']} unchanged, "
                   f"{totals['pending']} pending, {totals['published']} published, "
                   f"{totals['late']} late, {totals['carried']} from before the window")
        longest_miss = max((sum(1 for _ in run) for missed, run in groupby(rows, lambda row: row["missed"])
                            if missed), default=0)
        out.append(f"  cadence: {totals['missed']} field deadlines missed, longest run {longest_miss} fields")
        out.append(f"  longest runs without progress: {longest_no_event(rows, 'passes')} fields "
                   f"without a pass, {longest_no_event(rows, 'published')} without a publication")
        if getattr(red, "presenter_events", None):
            phases = collections.Counter(p["presenter_at_start"] for r, p in zip(rows, presenter_fields(red))
                                         if not r["vbi"])
            if phases:
                out.append("  fields without a VBI by presenter phase at their start: " +
                           ", ".join(f"{k} {n}" for k, n in sorted(phases.items())))
        out.append(f"  alley: {totals['passes']} passes, {totals['calls66ba']} $66BA calls, "
                   f"{totals['delay_calls']} delay calls, {counts['spins']}/{counts['waits']} waits spun, "
                   f"{counts['dropped_cycles']} guest cycles dropped")
        out.append(f"  workload: {counts['dlis']} DLIs ({counts['replayed']} replays, "
                   f"{counts.get('tabled', 0)} from tables, {counts.get('refilled', 0)} records "
                   f"filled), "
                   f"{counts['converted']} slots converted, {counts['recoloured']} recoloured, "
                   f"{counts['sprites_kept']} sprite builds kept")
        if turns := getattr(red, "delay_turns", None):
            out.append("  delay turns per completed call: " +
                       ", ".join(f"{n} × {k}" for k, n in sorted(turns.items())))
        if samples := getattr(red, "replay_samples", None):
            for label, condition in (("hits", lambda s, code: s >= 0 and not code),
                                     ("hits with encoding", lambda s, code: s >= 0 and code),
                                     ("misses", lambda s, code: s < 0)):
                work = [(n, c) for (_, s, code), (n, c) in samples.items() if condition(s, code)]
                calls = sum(n for n, _ in work)
                cost = f", {sum(c for _, c in work) / calls:,.1f} cycles each" if calls else ""
                out.append(f"  $76E3 batch {label}: {calls}{cost}")
        if evaluated := entries("g_76E3"):
            cycles = red.inclusive()[at["g_76E3"]]
            out.append(f"  $76E3 handler evaluations: {evaluated}, {cycles / evaluated:,.1f} cycles each")
        inclusive = red.inclusive()
        for label, symbol in (
            ("frame scan", "_ZN12_GLOBAL__N_1L9frameScanERK12PresentInput"),
            ("candidate selection", "_ZN12_GLOBAL__N_1L11choosePairsEv"),
            ("walk", "_ZN12_GLOBAL__N_1L4walkEi"),
            ("read", "_Z11collideReadhiiRPKc"),
        ):
            if calls := entries(symbol):
                cycles = inclusive[at[symbol]]
                out.append(f"  collision {label}: {calls} calls, {cycles / calls:,.1f} inclusive cycles each")
        walk = at.get("_ZN12_GLOBAL__N_1L4walkEi")
        for label, symbol in (("read", "_Z11collideReadhiiRPKc"), ("VBI", "_Z12collideFramev")):
            caller = at.get(symbol)
            if walk is not None and caller is not None:
                calls = sum(n for (stack, pc), n in red.nat.items() if pc == walk and caller in stack)
                if calls:
                    cycles = sum(c for stack, c in red.stacks.items() if walk in stack and caller in stack)
                    out.append(f"  collision walk at {label}: {calls} calls, {cycles / calls:,.1f} cycles each")
        # The clock tail-calls collideClear, so the trace has no separate call frame for it.
        if calls := entries("_Z12collideClearii"):
            start = at["_Z12collideClearii"]
            end = min(pc for pc in at.values() if pc > start)
            cycles = sum(c for pc, c in red.self.items() if start <= pc < end)
            out.append(f"  collision HITCLR: {calls} calls, {cycles / calls:,.1f} self cycles each")
        for kind, row in sorted(getattr(red, "build_samples", {}).items()):
            builds, place_calls, place_cycles, copper_calls, copper_cycles = row
            details = [f"{func} {cycles / calls:,.1f} cycles/call ({calls})" for func, calls, cycles in
                       (("placeDlis", place_calls, place_cycles), ("buildCopper", copper_calls, copper_cycles))
                       if calls]
            out.append(f"  {kind}: {builds} complete builds, " + ", ".join(details))
        out.extend(display_costs(red, m))
    inclusive = execution_cycles(red)
    for label in ("buildCopper", "templateMatches", "patchPalette", "patchCopper", "copyCopperTemplate", "emitCopper"):
        funcs = [pc for name, pc in at.items() if label in name]
        calls = sum(red.counts[pc] for pc in funcs)
        if calls:
            cycles = sum(inclusive[pc] for pc in funcs)
            out.append(f"  {label}: {calls} calls, {cycles / calls:,.1f} inclusive cycles each")
    if "_ZN12_GLOBAL__N_1L11patchCopperEi" in at:
        out.append(f"  Copper lists patched: {entries('_ZN12_GLOBAL__N_1L11patchCopperEi')}")
    return out


def report(path: Path, top: int) -> int:
    m, red, at = load(path)
    n = len(red.fields)
    tot = red.total()
    print(f"a500_profile: {m['scene']} at {m['state']}+{m['after']}, {n} fields, "
          f"vblanks {m['vblank'][0]}-{m['vblank'][1]}, {tot} cycles ({tot // max(1, n)} a field)")
    b = buckets(red, at)
    print("surface        cycles/field  share")
    for s in SURFACES:
        if b.get(s):
            print(f"  {s:12} {b[s] // n:12}  {100.0 * b[s] / tot:5.1f}%")
    for line in progress(red, m):
        print(line)
    fn = collections.Counter()
    calls = collections.Counter()
    for pc, c in red.self.items():
        fn[at.func(pc)] += c
    for pc, k in red.counts.items():
        if at.func(pc)[1] != "program.o":
            nm = at.func(pc)
            i = bisect.bisect_right(at.addrs, pc) - 1
            if i >= 0 and at.addrs[i] == pc:
                calls[nm] += k
    incl = red.inclusive()
    finc = collections.Counter()
    for fr, c in incl.items():
        if isinstance(fr, int):
            finc[at.func(fr)] += c
    print(f"top {top} by self cycles (a field; inclusive a field; entries a field):")
    for (nm, o), c in fn.most_common(top):
        print(f"  {100.0 * c / tot:5.1f}% {c // n:8} {finc.get((nm, o), 0) // n:8} "
              f"{calls.get((nm, o), 0) / n:7.1f}  {o:12} {nm[:70]}")
    return 0


def compare(a: Path, b: Path) -> int:
    ma, ra, aa = load(a)
    mb, rb, ab = load(b)
    context = ("scene", "state", "setup", "deterministic")
    if (any(ma.get(k) != mb.get(k) for k in context)
            or (not ma["scene"].startswith("alley-fence") and ma["after"] != mb["after"])):
        print("a500_profile: compare: capture scenes, boundaries or emulator setups differ")
        return 1
    na, nb = len(ra.fields), len(rb.fields)
    ba, bb = buckets(ra, aa), buckets(rb, ab)
    print(f"a500_profile: {ma['scene']} {a.name} ({na} fields) against {b.name} ({nb} fields), "
          "cycles a field")
    for s in SURFACES:
        x, y = ba.get(s, 0) // max(1, na), bb.get(s, 0) // max(1, nb)
        if x or y:
            d = f"{100.0 * (y - x) / x:+.1f}%" if x else ""
            print(f"  {s:12} {x:10} {y:10} {y - x:+10} {d}")
    x, y = ra.total() // max(1, na), rb.total() // max(1, nb)
    print(f"  {'total':12} {x:10} {y:10} {y - x:+10}")
    if ma.get("alley_counters") and mb.get("alley_counters"):
        for meta, red in ((ma, ra), (mb, rb)):
            print(" ", "before" if meta is ma else "after")
            for ln in progress(red, meta):
                print(ln)
        print("  cycles per call excluding preempting interrupts (before, after)")
        executions = execution_cycles(ra), execution_cycles(rb)
        for symbol in ("rt_clock_alley", "g_66BA", "rt_dli_run", "_Z12presentBuildi", "_Z14presentConvertv"):
            results = []
            for meta, red, cycles in ((ma, ra, executions[0]), (mb, rb, executions[1])):
                pc = next((p + meta["base"] for p, nm, _ in meta["syms"] if nm == symbol), None)
                count = red.counts.get(pc, 0)
                results.append(f"{cycles[pc] / count:,.0f} ({count} calls)" if count else "unreached")
            print(f"    {symbol:22} {results[0]:>20} {results[1]:>20}")
        if hasattr(ra, "nat") and hasattr(rb, "nat"):
            rates = [completed_alley_passes(p) for p in (a, b)]
            if all(rates):
                main = [counts.get("main", 0) / (fields * rate)
                        for counts, fields, rate in ((ba, na, rates[0]), (bb, nb, rates[1]))]
                print(f"  translated main code per completed pass: {main[0]:,.0f} vs {main[1]:,.0f} cycles")
                calls = [main_calls(p, alley_pacing=True)[1] for p in (a, b)]
                print("  main code calls per completed pass × cycles per call (before, after)")
                for name in (*ALLEY_PACING, "rt_keep", "rt_pm_store", "pokey_r_random",
                             "gtia_w_hposp0", "gtia_w_hposp1", "gtia_r_p0pl", "gtia_r_p1pl",
                             "gtia_w_hitclr"):
                    prices = []
                    for rate, sample in zip(rates, calls):
                        n, c = sample.get(name, (0, 0))
                        prices.append(f"{n / rate:.2f} × {c / n:,.0f}" if n else "unreached")
                    print(f"    {name:22} {prices[0]:>20} {prices[1]:>20}")
        before, after = (getattr(r, "delay_samples", {}) for r in (ra, rb))
        if keys := before.keys() & after.keys():
            print("  rt_clock_alley cycles per call at matched turn counts (before, after)")
            for turns, hit in sorted(keys):
                n0, c0 = before[turns, hit]
                n1, c1 = after[turns, hit]
                print(f"    {turns:3} turns, {'hit $41' if hit else 'no hit ':7}  "
                      f"{c0 / n0:>9,.1f} ({n0} calls), {c1 / n1:>9,.1f} ({n1} calls)")
        before, after = (getattr(r, "replay_samples", {}) for r in (ra, rb))
        if before and after and ma.get("replay_scope") != mb.get("replay_scope"):
            print("  $76E3 replay comparison needs captures with the same measurement scope")
            return 0
        # Match warm hits by DLI index and step count, weighting each shape equally in both runs.
        calls, ca, cb = 0, 0.0, 0.0
        for key in before.keys() & after.keys():
            if key[1] < 0 or key[2]:
                continue
            n0, c0 = before[key]
            n1, c1 = after[key]
            paired = min(n0, n1)
            calls += paired
            ca += paired * c0 / n0
            cb += paired * c1 / n1
        if calls:
            print(f"  $76E3 matched warm batched replays: {ca / calls:,.1f} vs {cb / calls:,.1f} "
                  f"cycles per replay ({calls} paired by DLI index and step count)")
    return 0


def same(a: Path, b: Path) -> int:
    ma, ra, aa = load(a)
    mb, rb, ab = load(b)
    sa = collections.Counter({pc - ma["base"]: c for pc, c in ra.self.items()})
    sb = collections.Counter({pc - mb["base"]: c for pc, c in rb.self.items()})
    diff = [k for k in set(sa) | set(sb) if sa.get(k) != sb.get(k)]
    if ma["syms"] != mb["syms"]:
        print("a500_profile: same: the builds differ")
        return 1
    print(f"a500_profile: same {ma['scene']}: {len(sa)} PCs, {sum(sa.values())} and "
          f"{sum(sb.values())} cycles, {len(diff)} PCs differ")
    return 1 if diff or not sa else 0


# The automatic walk-in's reference rate: 1,200 alley passes over 56 NTSC frames (MEASURED,
# docs/design.md "Automatic alley walk-in"), which O6 runs in 56 PAL fields.
WALK_PASSES_PER_FIELD = 1200 / 56
FIELD_CYCLES = 141876


def demand(path: Path, per_field: float) -> int:
    """An alley profile's work priced at the reference's pass rate: the translated main code
    and the bodies of its runtime calls a completed pass (main_calls), the rest of the runtime
    a served VBI, and the presenter a completed call by kind. The projection charges one VBI
    and one changed picture to every field, as 50 complete pictures a second need."""
    m, red, at = load(path)
    rows = alley_fields(red)
    passes = sum(r["passes"] for r in rows)
    vbis = sum(r["vbi"] for r in rows)
    if not passes or not vbis:
        raise ValueError(f"{path}: no completed passes or VBIs to price")
    n = len(red.fields)
    _, calls, surf = main_calls(path, alley_pacing=True)
    total = buckets(red, at)
    translated = total["main"] / passes
    bodies = sum(b for _, b in calls.values()) * n / passes
    field = collections.Counter({k: v - surf.get(k, 0) * n for k, v in total.items()
                                 if k not in ("main", "present")})
    kinds = collections.defaultdict(list)
    for p in red.picture_work:
        kinds[p["kind"]].append(p["cycles"])
    print(f"a500_profile: {m['scene']}, {n} fields, {passes} passes, {vbis} VBIs served")
    print(f"  translated main code     {translated:9,.0f} cycles a pass")
    print(f"  runtime calls from it    {bodies:9,.0f} cycles a pass")
    for name, (cf, bf) in sorted(calls.items(), key=lambda kv: -kv[1][1]):
        if cf and bf * n / passes >= 20:
            print(f"    {name:26s} {cf * n / passes:5.2f} a pass, {bf / cf:7,.0f} cycles a call")
    print(f"  the rest but the presenter {sum(field.values()) / vbis:7,.0f} cycles a VBI")
    for name, c in field.most_common():
        if c / vbis >= 200:
            print(f"    {name:26s} {c / vbis:7,.0f}")
    for kind in ("unchanged", "changed", "startup"):
        if kinds[kind]:
            print(f"  presenter, {kind:9s} picture {sum(kinds[kind]) / len(kinds[kind]):9,.0f} "
                  f"cycles a call ({len(kinds[kind])} calls)")
    changed = kinds["changed"] and sum(kinds["changed"]) / len(kinds["changed"])
    need = per_field * (translated + bodies) + sum(field.values()) / vbis + (changed or 0)
    print(f"  at {per_field:.2f} passes a field, with a changed picture each field: "
          f"{need:,.0f} cycles, {100 * need / FIELD_CYCLES:.0f}% of the A500's {FIELD_CYCLES:,}")
    return 0


def main(argv=None) -> int:
    from alley_scanout import SCENES as scanout_scenes
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("drive")
    p.add_argument("scene", choices=sorted(SCENES.keys() | scanout_scenes.keys()))
    p.add_argument("out", type=Path, nargs="?")
    p = sub.add_parser("report")
    p.add_argument("profile", type=Path)
    p.add_argument("--top", type=int, default=30)
    for c in ("compare", "same"):
        p = sub.add_parser(c)
        p.add_argument("a", type=Path)
        p.add_argument("b", type=Path)
    p = sub.add_parser("demand")
    p.add_argument("profile", type=Path)
    p.add_argument("--passes", type=float, default=WALK_PASSES_PER_FIELD)
    a = ap.parse_args(argv)
    if a.cmd == "demand":
        return demand(a.profile, a.passes)
    if a.cmd == "drive":
        out = a.out or (Path(os.environ["PROFILE_OUT"]) if os.environ.get("PROFILE_OUT") else None)
        if out is None:
            ap.error("drive: no OUT and no PROFILE_OUT")
        return drive(a.scene, out.resolve())
    if a.cmd == "report":
        return report(a.profile, a.top)
    if a.cmd == "compare":
        return compare(a.a, a.b)
    return same(a.a, a.b)


if __name__ == "__main__":
    sys.exit(main())
