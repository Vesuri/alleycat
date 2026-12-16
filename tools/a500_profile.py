#!/usr/bin/env python3
"""The A500's cycles by surface, from FS-UAE instruction profiles of named scenes (make profile,
docs/open-work.md item 25).

usage: a500_profile.py drive SCENE [OUT.pkl.gz]         (amiga/diag_run.sh's DRIVER; OUT
                                                         defaults to $PROFILE_OUT)
       a500_profile.py report PROFILE.pkl.gz [--top N]
       a500_profile.py compare A.pkl.gz B.pkl.gz
       a500_profile.py same A.pkl.gz B.pkl.gz           (exit 1 unless every PC's cycles match)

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
- **Deterministic.** The A500 model is cycle-exact and the input comes at vertical blanks, so two
  runs of one build give the same cycles at every PC (`same`); that makes a scene a fixed-work
  bench for the runtime, and `compare` gives a step's change by surface.
"""
from __future__ import annotations

import argparse
import bisect
import collections
import gzip
import json
import os
import pickle
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, os.environ.get("AMIGA_PYLIB", os.path.expanduser("~/.local/share/amiga/pylib")))
from amigaxdev.callprofile import Reduction  # noqa: E402

# name: (input, stops, start state, VBIs after it, fields). The input is the scene's own, in
# reference/input's form: START held 70 frames, since the title misses a press of 4 (item 22),
# and the stick right from play+20.
PLAY = "title+90 start down; title+160 start up; play+20 joy0 right; play+590 joy0 centre"
SCENES = {
    "title": ("", "game-entry,title", "title", 120, 100),
    "convert": ("", "game-entry,title", "title", 0, 40),
    "alley": (PLAY, "game-entry,title,play", "play", 60, 20),
}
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


class Attr:
    def __init__(self, syms, base, prog, dli_cache=None):
        self.addrs = [a + base for a, _, _ in syms]
        self.syms = syms
        self.prog = (prog[0] + base, prog[1] + base)
        self.dli_cache = dli_cache      # (address, size) of the run's rt_dli_cache: code runs there
        self.cache = {}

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

    def feed(self, trace):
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
        for f in t.fields:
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
                selfc[pc] += c
                counts[pc] += 1
                stacks[stack] += c
                at[(stack, pc)] += c
                nat[(stack, pc)] += 1
                pend = _opkind(t, pc, cache)
            self.fields.append(dict(cycles=f.cycles, idle=f.idle, total=tot, nopc=nopc, gap=gap))
        self._stack, self._sps, self._pend, self.pos = stack, sps, pend, pos
        self._sup, self._mode = sup, mode
        return t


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
        return "guest vbi" if own == "delivery" else (own or "main")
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
        if not isinstance(fr, int):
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
    return at.owner(fr) == "delivery" or (obj == "collide.o" and "walk" in name) or \
        "dliEvalTo" in name


def main_calls(path: Path) -> tuple[dict, dict, dict]:
    """The runtime calls main code makes in a profile (tools/feasibility.py --runtime): per
    entry, its calls a field and their bodies' cycles a field, and those cycles by surface. A
    body is every instruction under the call's frame but main code's, the guest VBI's and the
    waits' (NOT_RUNTIME), and but those under or in a function for_the_frame; a call is an
    execution of the entry's first instruction in its frame."""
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
            memo[st] = (fr, fr is not None and any(
                for_the_frame(at, f) for f in st[st.index(fr):]))
        fr, frame_work = memo[st]
        if fr is None:
            continue
        name = at.func(fr)[0]
        if pc == fr and st[-1] == fr:
            calls[name] += red.nat[(st, pc)]
        own = owner(at, st, pc)
        if own in NOT_RUNTIME or frame_work or for_the_frame(at, pc):
            continue
        body[name] += c
        surf[own] += c
    names = set(calls) | set(body)
    return (m, {k: (calls[k] / n, body[k] / n) for k in names},
            {k: v / n for k, v in surf.items()})


def drive(scene: str, out: Path) -> int:
    import a500_tape as A
    tape, stops, state, after, fields = SCENES[scene]
    st = A.states()
    events = []
    for ev in filter(None, (e.strip() for e in tape.split(";"))):
        when, control, value = ev.split()
        st_, n = when.split("+")
        events.append({"state": st_, "n": int(n), "control": control, "value": value})
    run = Path(os.environ["ALLEYCAT_RUN"])
    if not run.is_absolute():
        run = REPO / "amiga" / run
    elf = Path(os.environ["ALLEYCAT_ELF"])
    if not elf.is_absolute():
        elf = REPO / "amiga" / elf
    g = A.Gdb(int(os.environ["DEBUG_PORT"]), str(run), str(elf),
              os.environ.get("GDB", "m68k-amiga-elf-gdb"))
    A.require_harness(g, "key", "input", "fields")
    syms, by, prog = symbols(elf)
    log = out.with_suffix("").with_suffix(".txt")
    capture = out.with_suffix("").with_suffix(".bin")
    with open(log, "w") as o:
        t = A.Tape(g, st, events, stops.split(","), o)
        t.stops = stops.split(",")
        # run to the state, then AFTER more VBIs (the input's events applied on the way; the
        # tape's limit ends the run at the state's VBI + AFTER, events still to come or not)
        v = t.run(after, (state, after - 1), 6000)
        if v < 0 or state not in t.reached:
            t.log(f"missed {state}")
            return 1
        v0 = t.reached[state]
        t.log(f"start vblank={v} ({state}+{v - v0})")
        g.cmd("delete")
        base = (g.value("(long)&rt_vbi_service") & 0xFFFFFFFF) - by["rt_vbi_service"]
        dli_cache = (g.value("(long)&rt_dli_cache") & 0xFFFFFFFF, g.value("sizeof(rt_dli_cache)"))
        before = {key: g.value(expr) for key, expr in TITLE_COUNTERS.items()} if scene == "title" else {}
        t0 = time.time()
        g.cmd(f'monitor profile {fields} "" "{capture}"', timeout=3600)
        v1 = g.value("g_vbiCount")
        title_counters = {key: (g.value(TITLE_COUNTERS[key]) - start) & 0xFFFFFFFF
                          for key, start in before.items()}
        t.log(f"profiled fields={fields} vblank={v1} seconds={time.time() - t0:.0f}")
        red = Profile()
        red.feed(str(capture))
        capture.unlink()
        meta = dict(scene=scene, state=state, after=v - v0, vblank=(v, v1), base=base,
                    syms=syms, prog=prog, dli_cache=dli_cache, elf_size=elf.stat().st_size,
                    title_counters=title_counters)
        with gzip.open(out, "wb") as f:
            pickle.dump(dict(meta=meta, red=red.__dict__), f)
        t.log(f"saved {out.name}")
        t.quit(run)
    return 0


def load(path: Path) -> tuple[dict, Profile, Attr]:
    with gzip.open(path, "rb") as f:
        d = pickle.load(f)
    red = Profile.__new__(Profile)
    red.__dict__.update(d["red"])
    m = d["meta"]
    return m, red, Attr(m["syms"], m["base"], m["prog"], m.get("dli_cache"))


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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("drive")
    p.add_argument("scene", choices=sorted(SCENES))
    p.add_argument("out", type=Path, nargs="?")
    p = sub.add_parser("report")
    p.add_argument("profile", type=Path)
    p.add_argument("--top", type=int, default=30)
    for c in ("compare", "same"):
        p = sub.add_parser(c)
        p.add_argument("a", type=Path)
        p.add_argument("b", type=Path)
    a = ap.parse_args(argv)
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
