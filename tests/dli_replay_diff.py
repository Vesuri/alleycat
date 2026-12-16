#!/usr/bin/env python3
"""entries.s's rt_dli_replay on the host 68000 core against the cache's contract (make
test-present, docs/translator-design.md T17 point 5, docs/runtime.md "The cache").

rt_dli_replay(e, c) replays a cached DLI, dlieval.cpp's CacheEntry e, into the collecting frame's
PresentInput c, by e's code (src/runtime/dlicode.cpp) and the noted steps. It is cut from
entries.s and assembled alone (tests/m68k_core.py's vasm -m68000), with rt_chip_latch, an entry, a
PresentInput and 64 KB of guest memory at fixed addresses; dlicode.cpp is built for the host
(clang++) and writes each entry's code, half of them later: the code fill leaves
(dliCodeLater), which runs entries.s's rt_dli_code, whose call of dlieval.cpp's rt_dli_encode is a
stub here that writes the code by dlicode.cpp from the entry's fields and changes d0, d1, a0 and
a1 as C may; clock.cpp's rt_dli_random is a stub that returns the case's next RANDOM byte and
changes d1, a0 and a1 as C may. Each case sets them at random: the entry's reads (their bytes
found in memory, or one not), its stores (a sixth of them RANDOM's: alone, or by AND, ORA or EOR
with the store's byte), steps, the registers its writes leave and its noted steps, near their
limits too; the input's steps and noted steps, near their ends too. The reference is the
contract, modelled here:

- every read finds its byte and the steps fit (the input's steps plus the entry's at most
  1,536): d0 1, the steps appended after the input's, each register and value into the latch
  and the input's registers, each noted step's index (from the first appended) into the noted
  list until it holds 255, then the overflow marked; the input's cycles the entry's; the stores
  made in order, one of RANDOM's with the next byte rt_dli_random returns (alone, or AND, ORA
  or EOR the store's byte);
- else d0 0 and nothing changed;
- an entry whose code comes later has it written when every read finds its byte, else not;

and every register but d0, d1, a0 and a1 kept, the stack balanced, nothing else written (the
input's 256 bytes after it too).

--plant NAME: rt_dli_replay or dlicode.cpp with one deliberate error; the run must then fail
(--expect-fail), and stops at the first case that does.

usage: dli_replay_diff.py [--cases N] [--seed S] [--plant NAME] [--expect-fail] [--tmp DIR]
Last line "dli-replay: ok (...)" or "dli-replay: FAIL ...".
"""
from __future__ import annotations

import argparse
import ctypes
import random
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import m68k_core as M  # noqa: E402

ENTRIES = REPO / "src/runtime/entries.s"
DLICODE = REPO / "src/runtime/dlicode.cpp"

LATCH, ENTRY, PI, GUEST = 0x20000, 0x21000, 0x22000, 0x30000
CODE, STACK = 0x1000, 0x1F000
# the cells and tables rt_dli_run reads (tests/dli_run_diff.py): rt_guest and rt_present_cur hold
# GUEST and PI; the counters; dlieval.cpp's rt_dli_state and rt_dli_cache
P_GUEST, P_CUR, C_REPLAYED, C_EVALUATED, STATE, CACHE = 0x25000, 0x25004, 0x25008, 0x2500C, 0x25100, 0x40000
ENCODE, MAP = 0x25010, 0x51000      # rt_dli_encode's stub (an rts); the memory mapped
RANDOM = 0x25014                    # rt_dli_random's stub (an rts)
# present.cpp's PresentInput and dlieval.cpp's CacheEntry (their static_asserts hold the offsets)
SIZE = 0x1C6C + 2 * 255
GUARD = 256                 # bytes after the input, compared too: nothing else written
O_REGS, O_STEP, O_NSTEPS, O_AT = 0x50, 0x160, 0x1960, 0x1962
O_NNOTED, O_NOTEDOVER, O_NOTED, NOTED, STEPS = 0x1C6A, 0x1C6B, 0x1C6C, 255, 1536
E_SIZE, E_CODEMAX, E_LATER = 2174, 1610, 14
E_NREADS, E_NSTORES, E_NSTEPS, E_NWRITES, E_NNOTED, E_AT = 4, 5, 6, 7, 8, 10
E_RP, E_RV, E_SP, E_SV, E_STEP, E_WRITE, E_NOTED, E_CODE = 12, 140, 172, 204, 212, 404, 500, 548
E_SK = E_CODE + E_CODEMAX
E_TIMING = E_SK + 8
KINDS = {1: lambda r, v: r, 2: lambda r, v: r & v, 3: lambda r, v: r | v, 4: lambda r, v: r ^ v}
LOG, STORES, CSTEPS = 32, 8, 48

# a plant in entries.s's replay text ("s") or in dlicode.cpp ("c")
PLANTS = {
    "miss": ("s", "\tbeq.w\t\\2\n", "\tnop\n\tnop\n"),
    "noted-full": ("s", "\tcmp.w\t#PI_NOTEDMAX,d0\n", "\tcmp.w\t#PI_NOTEDMAX+1,d0\n"),
    "noted-base": ("s", "\tadd.w\td2,d0\n", "\tnop\n"),
    "noted-part": ("s", "\tsub.w\td0,d1\t", "\tnop\t"),
    "noted-count": ("s", "\tadd.w\td1,d0\t\t\t; the count after", "\tadd.b\td1,d0\t\t\t; the count after"),
    "later-reads": ("s", "\tdbne\td1,.read\n", "\tdbra\td1,.read\n"),
    "later-hit": ("s", "\tbeq.s\t.hit\n\tmovem.l", "\tbra.s\t.hit\n\tmovem.l"),
    "later-keep": ("s", "\tmovem.l\t(a7)+,d1/a0-a2\n", "\tmovem.l\t(a7)+,d1/a1-a2\n\taddq.l\t#4,a7\n"),
    "later-lea": ("c", "(uint16_t)-(off + 6)", "(uint16_t)-(off + 4)"),
    "keep-d2": ("s", "\tmoveq\t#1,d0\n\tmovem.l\t(a7)+,d2-d3/a2-a4\n",
                "\tmoveq\t#1,d0\n\tmovem.l\t(a7)+,a2-a4\n\taddq.l\t#8,a7\n"),
    "reads": ("c", "p = miss(p, out, 0x66);", "p = w(p, 0x4E71);"),
    "far-miss": ("c", "(uint16_t)(op << 8)), (uint16_t)d);", "(uint16_t)(op << 8)), (uint16_t)(d + 2));"),
    "short-reach": ("c", "if (d >= -128)", "if (d >= -136)"),
    "room": ("c", "(uint16_t)(kDliCodeSteps - ns));", "(uint16_t)(kDliCodeSteps + 8 - ns));"),
    "nsteps": ("c", "0x06690000 | (uint16_t)ns);", "0x06690000 | (uint16_t)(ns - 1));"),
    "copy": ("c", "for (int k = 0; k < ns; k++) {", "for (int k = 1; k < ns; k++) {"),
    "notes-limit": ("c", "(kDliCodeNotedMax - nn)", "(kDliCodeNotedMax - nn + 1)"),
    "notes-index": ("c", "int delta = noted[k] - prior;", "int delta = noted[k] - prior + 1;"),
    "latch": ("c", "0x11400000 | r", "0x13400000 | r"),
    "regs": ("c", "(uint16_t)(kDliCodeRegs + r));", "(uint16_t)r);"),
    "at": ("c", "0x337C0000 | at);", "0x337C0000 | (uint16_t)(at + 1));"),
    "stores": ("c", "p = l(p, sp[i]);\n            continue;", "p = l(p, sp[i] + 1);\n            continue;"),
    "random-kind": ("c", "if (!sk[i]) {", "if (sk[i] != 0xFF) {"),
    "random-op": ("c", "sk[i] == kDliRandomAnd ? 0x0200 : sk[i] == kDliRandomOr ? 0x0000",
                  "sk[i] == kDliRandomAnd ? 0x0000 : sk[i] == kDliRandomOr ? 0x0200"),
    "random-keep": ("c", "p = l(p, 0x4CDF0302);", "p = l(p, 0x4CDF0102);"),
    "random-at": ("c", "p = w(p, 0x13C0);               // move.b d0,addr.l\n        p = l(p, sp[i]);",
                  "p = w(p, 0x13C0);               // move.b d0,addr.l\n        p = l(p, sp[i] ^ 1);"),
}


def planted(where: str, text: str, plant: str | None) -> str:
    if plant and PLANTS[plant][0] == where:
        _, old, new = PLANTS[plant]
        if text.count(old) != 1:
            raise SystemExit(f"dli: FAIL the plant's text occurs {text.count(old)} times")
        text = text.replace(old, new)
    return text


def replay_text(plant: str | None) -> str:
    src = ENTRIES.read_text()
    a = src.index("CE_NREADS\tequ")
    b = src.index("; A DLI's indexed chip store (STA abs,X", a)
    return planted("s", src[a:b], plant)


class Encoder:
    """dlicode.cpp built for the host (with a plant of its own), its dliCode."""

    def __init__(self, plant: str | None, tmp: Path):
        src = tmp / "dlicode.cpp"
        src.write_text(planted("c", DLICODE.read_text(), plant))
        lib = tmp / "libdlicode.dylib"
        subprocess.run(["clang++", "-std=c++17", "-O1", "-Wall", "-Wextra", "-Werror", "-shared",
                        "-fPIC", "-include", "stdint.h", f"-I{REPO / 'src/runtime'}", str(src), "-o", str(lib)], check=True)
        self.lib = ctypes.CDLL(str(lib))
        self.f = self.lib.dliCode
        self.f.restype = ctypes.c_int
        self.target = 0                 # rt_dli_code's address, the program's

    def code(self, rp, rv, steps, writes, at, sp, sv, sk, noted) -> bytes:
        """The code; rp and sp the bytes' 68000 addresses, writes (register, value) pairs,
        sk the stores' kinds and noted the indexes of collision-visible steps."""
        U32, U8 = ctypes.c_uint32, ctypes.c_uint8
        def arr(t, v):
            return (t * max(1, len(v)))(*v)
        out = (U8 * E_CODEMAX)()
        n = self.f(out, E_CODEMAX, arr(U32, rp), arr(U8, rv), len(rp), arr(U32, steps),
                   len(steps), arr(U8, [x for rv_ in writes for x in rv_]), len(writes), at,
                   arr(U32, sp), arr(U8, sv), arr(U8, sk), len(sp), ctypes.c_uint32(RANDOM),
                   arr(U8, noted), len(noted))
        if not n:
            raise SystemExit("dli: FAIL dliCode: the code does not fit")
        return bytes(out[:n])

    def later(self) -> bytes:
        out = (ctypes.c_uint8 * E_LATER)()
        self.lib.dliCodeLater(out, E_CODE, ctypes.c_uint32(self.target))
        return bytes(out)

    def install(self, c: M.Core) -> None:
        """rt_dli_encode's stub at ENCODE: the code from the entry's fields, d0-d1/a0-a1 C's."""
        c.write(ENCODE, b"\x4e\x75")
        def encode(core) -> bool:
            e = int.from_bytes(core.read(core.r("a7") + 4, 4), "big")
            b = bytes(core.read(e, E_CODE))
            def longs(o, k):
                return [int.from_bytes(b[o + 4 * i:o + 4 * i + 4], "big") for i in range(k)]
            nr, nst, ns, nw, nn = b[E_NREADS:E_NNOTED + 1]
            sk = bytes(core.read(e + E_SK, nst))
            code = self.code(longs(E_RP, nr), b[E_RV:E_RV + nr], longs(E_STEP, ns),
                             [(b[E_WRITE + 2 * j], b[E_WRITE + 2 * j + 1]) for j in range(nw)],
                             r16(b, E_AT), longs(E_SP, nst), b[E_SV:E_SV + nst], sk,
                             b[E_NOTED:E_NOTED + nn])
            core.write(e + E_CODE, code)
            for r in ("d0", "d1", "a0", "a1"):
                core.w(r, 0x5A5A5A5A)
            return False
        c.stubs[ENCODE] = encode

    def install_random(self, c: M.Core, values: list) -> None:
        """rt_dli_random's stub at RANDOM: d0 the next of `values`, d1/a0/a1 C's."""
        c.write(RANDOM, b"\x4e\x75")
        def random_(core) -> bool:
            core.w("d0", (core.r("d0") & 0xFFFFFF00) | (values.pop(0) if values else 0))
            for r in ("d1", "a0", "a1"):
                core.w(r, 0xA5A5A5A5)
            return False
        c.stubs[RANDOM] = random_


def program(plant: str | None, tmp: Path) -> tuple[bytes, int]:
    src = ENTRIES.read_text()
    pi = "".join(ln + "\n" for ln in src.splitlines()
                 if ln.startswith("PI_") and "\tequ\t" in ln)
    head = (f"rt_chip_latch\tequ\t${LATCH:x}\nrt_guest\tequ\t${P_GUEST:x}\n"
            f"rt_present_cur\tequ\t${P_CUR:x}\ng_dliReplayed\tequ\t${C_REPLAYED:x}\n"
            f"g_dliEvaluated\tequ\t${C_EVALUATED:x}\nrt_dli_state\tequ\t${STATE:x}\n"
            f"rt_dli_cache\tequ\t${CACHE:x}\nrt_dli_encode\tequ\t${ENCODE:x}\n{pi}")
    text = (f"{head}\torg\t${CODE:x}\nstart:\tpea\t${PI:x}\n\tpea\t${ENTRY:x}\n"
            f"\tjsr\trt_dli_replay\n\taddq.l\t#8,a7\ndone:\tnop\n\tnop\n{LATER}{replay_text(plant)}")
    code = M.assemble(text, tmp / "dli_replay.bin")
    return code, code.index(b"\x4e\x71\x4e\x71")


# after done's two nops (the program's), the later code's target: rt_dli_code
LATER = "\tjmp\trt_dli_code\n"


REGS = ("d1", "d2", "d3", "d4", "d5", "d6", "d7", "a0", "a1", "a2", "a3", "a4", "a5", "a6")
KEPT = ("d2", "d3", "d4", "d5", "d6", "d7", "a2", "a3", "a4", "a5", "a6")


def w16(b: bytearray, o: int, v: int) -> None:
    b[o:o + 2] = v.to_bytes(2, "big")


def r16(b, o: int) -> int:
    return int.from_bytes(b[o:o + 2], "big")


def make_entry(rng: random.Random, mem: bytearray, empty: bool, enc: Encoder,
               differ_p: float = 0.3, max_steps: int = CSTEPS) -> tuple:
    """A random CacheEntry over guest memory mem: its bytes, what it replays (the model's), and
    whether one read differs."""
    e = bytearray(rng.getrandbits(8) for _ in range(E_TIMING))
    e.extend(e[:8])                     # distinct timing and record identities
    nst = 0 if empty else rng.choice((0, 0, 1, rng.randrange(STORES + 1)))
    nr = 0 if empty else min(rng.choice((1, rng.randrange(LOG + 1), LOG)), LOG - nst)
    ns = 0 if empty else min(rng.choice((1, rng.randrange(CSTEPS + 1), CSTEPS)), max_steps)
    nw = 0 if empty else rng.randrange(min(ns, 0x20) + 1)
    nn = 0 if empty else rng.randrange(ns + 1)
    e[E_NREADS], e[E_NSTORES], e[E_NSTEPS], e[E_NWRITES], e[E_NNOTED] = nr, nst, ns, nw, nn
    w16(e, E_AT, rng.getrandbits(16))
    addrs = [rng.randrange(0x10000) for _ in range(nr)]
    differ = nr and rng.random() < differ_p
    bad_k = rng.randrange(nr) if differ else -1
    reads = [(g, mem[g] if k != bad_k else mem[g] ^ (1 << rng.randrange(8)))
             for k, g in enumerate(addrs)]
    # a later read of a byte an earlier one compared: its byte, so only bad_k differs
    reads = [(g, reads[bad_k][1] if k != bad_k and addrs.index(g) == bad_k else v)
             for k, (g, v) in enumerate(reads)]
    for k, (g, v) in enumerate(reads):
        e[E_RP + 4 * k:E_RP + 4 * k + 4] = (GUEST + g).to_bytes(4, "big")
        e[E_RV + k] = v
    stores = [(rng.randrange(0x10000), rng.getrandbits(8),
               rng.randrange(1, 5) if rng.random() < 1 / 6 else 0) for _ in range(nst)]
    for k, (g, v, kind) in enumerate(stores):
        e[E_SP + 4 * k:E_SP + 4 * k + 4] = (GUEST + g).to_bytes(4, "big")
        e[E_SV + k] = v
        e[E_SK + k] = kind
    steps = [rng.getrandbits(32) for _ in range(ns)]
    for k, v in enumerate(steps):
        e[E_STEP + 4 * k:E_STEP + 4 * k + 4] = v.to_bytes(4, "big")
    writes = [(r, rng.getrandbits(8)) for r in rng.sample(range(0x50), nw)]
    for k, (r, v) in enumerate(writes):
        e[E_WRITE + 2 * k], e[E_WRITE + 2 * k + 1] = r, v
    rel = sorted(rng.sample(range(ns), nn)) if nn else []
    for k, r in enumerate(rel):
        e[E_NOTED + k] = r
    at = rng.getrandbits(16)
    w16(e, E_AT, at)
    code = enc.code([GUEST + g for g, _ in reads], [v for _, v in reads], steps, writes, at,
                    [GUEST + g for g, _, _ in stores], [v for _, v, _ in stores],
                    [k for _, _, k in stores], rel)
    later = rng.random() < 0.5
    if later:
        e[E_CODE:E_CODE + E_LATER] = enc.later()
    else:
        e[E_CODE:E_CODE + len(code)] = code
    rec = {"reads": reads, "stores": stores, "steps": steps, "writes": writes, "noted": rel,
           "at": at, "code": code, "later": later}
    return e, rec, bool(differ)


def model(mem: bytearray, latch: bytearray, inp: bytearray, rec: dict, e: bytearray,
          randoms: list) -> int:
    """The contract: entry rec replayed into mem, latch and inp in place when every read finds
    its byte and the steps fit, its code into entry e when it comes later and the reads find
    their bytes, RANDOM's bytes taken from the front of `randoms` in order; d0."""
    hit = all(mem[g] == v for g, v in rec["reads"])
    if hit and rec["later"]:
        e[E_CODE:E_CODE + len(rec["code"])] = rec["code"]
    nsteps, ns = r16(inp, O_NSTEPS), len(rec["steps"])
    if not (hit and nsteps + ns <= STEPS):
        return 0
    inp[O_STEP + 4 * nsteps:O_STEP + 4 * (nsteps + ns)] = b"".join(
        v.to_bytes(4, "big") for v in rec["steps"])
    w16(inp, O_NSTEPS, nsteps + ns)
    for r, v in rec["writes"]:
        latch[r] = v
        inp[O_REGS + r] = v
    nno = inp[O_NNOTED]
    for k in rec["noted"]:
        if nno == NOTED:
            inp[O_NOTEDOVER] = 1
            break
        w16(inp, O_NOTED + 2 * nno, nsteps + k)
        nno += 1
    inp[O_NNOTED] = nno
    w16(inp, O_AT, rec["at"])
    for g, v, kind in rec["stores"]:
        mem[g] = KINDS[kind](randoms.pop(0), v) if kind else v
    return 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=4000)
    ap.add_argument("--seed", type=int, default=29)
    ap.add_argument("--plant")
    ap.add_argument("--expect-fail", action="store_true")
    ap.add_argument("--tmp")
    a = ap.parse_args(argv)
    if a.plant and a.plant not in PLANTS:
        raise SystemExit(f"dli-replay: FAIL unknown plant {a.plant}")
    rng = random.Random(a.seed)
    with tempfile.TemporaryDirectory(dir=a.tmp) as td:
        code, done = program(a.plant, Path(td))
        enc = Encoder(a.plant, Path(td))
    enc.target = CODE + done + 4
    c = M.Core()
    c.map(0, MAP)
    c.write(CODE, code)
    c.stubs[CODE + done] = lambda core: True
    enc.install(c)
    randoms: list = []
    enc.install_random(c, randoms)

    bad: list[str] = []
    n = {"cases": 0, "replayed": 0, "a read differs": 0, "no room": 0, "noted full": 0,
         "stores": 0, "RANDOM stores": 0, "empty": 0, "written later": 0}
    for case in range(a.cases):
        mem = bytearray(rng.getrandbits(8) for _ in range(0x10000))
        latch = bytearray(rng.getrandbits(8) for _ in range(0x50))
        inp = bytearray(rng.getrandbits(8) for _ in range(SIZE + GUARD))
        nsteps = rng.choice((0, rng.randrange(STEPS), rng.randrange(STEPS - 60, STEPS + 1)))
        w16(inp, O_NSTEPS, nsteps)
        nnoted = rng.choice((0, rng.randrange(NOTED), rng.randrange(NOTED - 8, NOTED + 1)))
        inp[O_NNOTED] = nnoted
        inp[O_NOTEDOVER] = 0
        # the entry
        empty = rng.random() < 0.05
        e, rec, differ = make_entry(rng, mem, empty, enc)
        nr, nst, ns = len(rec["reads"]), len(rec["stores"]), len(rec["steps"])
        nw, nn = len(rec["writes"]), len(rec["noted"])

        # the contract
        values = [rng.getrandbits(8) for _ in range(STORES)]
        w_mem, w_latch, w_inp, w_e = bytearray(mem), bytearray(latch), bytearray(inp), bytearray(e)
        want_d0 = model(w_mem, w_latch, w_inp, rec, w_e, list(values))
        randoms[:] = values
        hit = not differ
        fits = nsteps + ns <= STEPS

        # the core
        c.write(GUEST, bytes(mem))
        c.write(LATCH, bytes(latch))
        c.write(PI, bytes(inp))
        c.write(ENTRY, bytes(e))
        regs = {r: rng.getrandbits(32) for r in REGS}
        for r, v in regs.items():
            c.w(r, v)
        c.w("d0", rng.getrandbits(32))
        fault = c.run(CODE, 0xFFFFF0, sr=0x2000, sp=STACK)
        got = []
        if fault:
            got.append(f"fault {fault}")
        if c.r("d0") != want_d0:
            got.append(f"d0 {c.r('d0')}, want {want_d0}")
        for r in KEPT:
            if c.r(r) != regs[r]:
                got.append(f"{r} ${c.r(r):08X}, was ${regs[r]:08X}")
        if c.r("a7") != STACK:
            got.append(f"a7 ${c.r('a7'):X}")
        for name, at_, want in (("the input", PI, w_inp), ("the latch", LATCH, w_latch),
                                ("guest memory", GUEST, w_mem), ("the entry", ENTRY, w_e)):
            g = c.read(at_, len(want))
            if bytes(g) != bytes(want):
                diff = [o for o in range(len(want)) if g[o] != want[o]]
                got.append(f"{name} differs at {len(diff)} bytes, first ${diff[0]:X}")
        if got:
            n["bad"] = n.get("bad", 0) + 1
            if len(bad) < 8:
                bad.append(f"case {case}: reads {nr} stores {nst} steps {ns} writes {nw} noted "
                           f"{nn}, input steps {nsteps} noted {nnoted}: " + "; ".join(got))
            if a.expect_fail:   # a plant: its first failing case is the finding
                break
        n["cases"] += 1
        n["replayed"] += want_d0
        n["a read differs"] += int(not hit)
        n["no room"] += int(hit and not fits)
        n["noted full"] += int(want_d0 and w_inp[O_NOTEDOVER] == 1)
        n["stores"] += int(want_d0 and nst > 0)
        n["RANDOM stores"] += int(want_d0 and any(k for _, _, k in rec["stores"]))
        n["empty"] += int(empty)
        n["written later"] += int(rec["later"] and hit)

    summary = ", ".join(f"{v} {k}" for k, v in n.items())
    for b in bad:
        print(f"dli-replay: {b}")
    print(f"dli-replay: {summary}")
    nbad = n.get("bad", 0)
    if a.expect_fail:
        print(f"dli-replay: {'ok, the plant fails' if nbad else 'FAIL nothing differs'} "
              f"(at case {n['cases']})")
        return 0 if nbad else 1
    short = [k for k in ("replayed", "a read differs", "no room", "noted full", "stores",
                         "RANDOM stores", "empty", "written later")
             if n[k] < 20]
    if nbad or short:
        print(f"dli-replay: FAIL ({nbad} cases differ"
              f"{'; too few: ' + ', '.join(short) if short else ''})")
        return 1
    print(f"dli-replay: ok ({n['cases']} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
