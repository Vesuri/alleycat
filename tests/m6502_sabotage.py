#!/usr/bin/env python3
"""Sabotage the 6502 differential (lesson 41): each plant puts one fault into the semantics,
the interpreter or the decoder, and the differential must fail on the corpus named with it.
Exit 1 if any plant passes unnoticed (`make test-6502`, docs/cpu-oracle.md).
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m6502_diff as X  # noqa: E402
from translator import decode as D, image, interp as I, sem as S  # noqa: E402
from translator.ir import Op  # noqa: E402

real = {n: getattr(I, n) for n in ("status", "lift", "decode", "_decimal_add", "decimal_sub",
                                   "decimal_add_flags")}
real_b = {n: getattr(S._B, n) for n in ("ind_pointer", "zp_index", "abs_index", "zp_pointer",
                                        "brk_return", "pull", "ret_target")}


def status_patch(fn):
    def patched(kind, a, b, c, r):
        return fn(real["status"], kind, a, b, c, r)
    return ("status", patched)


def lift_patch(mnems, fn):
    """Rewrite the IR of the named instructions."""
    def patched(i):
        ops = real["lift"](i)
        return fn(i, ops) if i.mnem in mnems else ops
    return ("lift", patched)


def sbc_v_from_c(st, kind, a, b, c, r):
    f = st(kind, a, b, c, r)
    if kind == "sub":
        f["V"] = f["C"]
    return f


def bit_v_bit5(st, kind, a, b, c, r):
    f = st(kind, a, b, c, r)
    if kind == "bit":
        f["V"] = b >> 5 & 1
    return f


def cmp_equal_clears_c(st, kind, a, b, c, r):
    f = st(kind, a, b, c, r)
    if kind == "cmp":
        f["C"] = int(a > b)
    return f


def dadd_no_low_adjust(a, b, c):
    lo = (a & 0x0F) + (b & 0x0F) + c
    return lo, (a & 0xF0) + (b & 0xF0) + lo


def dsub_no_high_adjust(a, b, c):
    lo = (a & 0x0F) - (b & 0x0F) + c - 1
    if lo < 0:
        lo = ((lo - 0x06) & 0x0F) - 0x10
    return ((a & 0xF0) - (b & 0xF0) + lo) & 0xFF


def dadd_nv_adjusted(a, b, c):
    f = real["decimal_add_flags"](a, b, c)
    r = I.decimal_add(a, b, c)
    f["N"] = r >> 7 & 1
    f["V"] = ((a ^ r) & (b ^ r)) >> 7 & 1
    return f


def ind_carries(self, a):
    lo = self.v("load", 8, a)
    hi = self.v("load", 8, (a + 1) & 0xFFFF)
    return self.word(hi, lo)


def zp_index_16(self, base, r):
    return self.v("add", 16, base, self.v("zext", 16, self.get(r)))


def abs_index_in_page(self, base, r):
    idx = self.get(r) if isinstance(r, str) else r
    full = self.v("add", 16, base, self.v("zext", 16, idx))
    page = self.v("and", 16, base, 0xFF00)
    return self.v("or", 16, page, self.v("and", 16, full, 0xFF))


def abs_index_dummy_read(self, base, r):
    """A read of the uncorrected address on every indexed access, as the 6502's bus does on a
    page crossing; atari800's core makes none, and only the access probes can see it."""
    idx = self.get(r) if isinstance(r, str) else r
    full = self.v("add", 16, base, self.v("zext", 16, idx))
    page = self.v("and", 16, base, 0xFF00)
    self.v("load", 8, self.v("or", 16, page, self.v("and", 16, full, 0xFF)))
    return full


def zp_pointer_unwrapped(self, p):
    """The core's own behaviour: the pointer's high byte at $00FF from $0100."""
    if isinstance(p, int):
        lo = self.v("load", 8, p & 0xFF)
        hi = self.v("load", 8, (p & 0xFF) + 1)
    else:
        q = self.v("zext", 16, p)
        lo = self.v("load", 8, q)
        hi = self.v("load", 8, self.v("add", 16, q, 1))
    return self.word(hi, lo)


def brk_plus_1(self):
    return (self.i.addr + 1) & 0xFFFF


def pull_no_wrap(self):
    s = self.v("zext", 16, self.get("S"))
    self.e("put", "S", self.v("trunc", 8, self.v("add", 16, s, 1)))
    return self.v("load", 8, self.v("add", 16, s, 0x101))


def rts_no_plus_1(self, pulled):
    return pulled


def no_carry(i, ops):
    return [Op("const", o.dst, (0,)) if o.op == "flag" and o.args == ("C",) else o for o in ops]


def lax_keeps_x(i, ops):
    return [o for o in ops if not (o.op == "put" and o.args[0] == "X")]


def php_b_clear(i, ops):
    return [Op("const", o.dst, (0x20,)) if o.op == "const" and o.args == (0x30,) else o
            for o in ops]


def txs_sets_nz(i, ops):
    put = next(o for o in ops if o.op == "put")
    return ops + [Op("flags", None, ("nz", 0, 0, 0, put.args[1]))]


def branch_unsigned(mem, addr):
    i = real["decode"](mem, addr)
    if i.mode != "rel":
        return i
    return D.Insn(i.addr, i.op, i.mnem, i.mode, i.size, i.operand,
                  (i.addr + 2 + i.operand) & 0xFFFF)


PLANTS = [
    ("ADC ignores the carry in", "forms", lift_patch({"ADC"}, no_carry)),
    ("ADC ignores the carry in, blocks", "blocks", lift_patch({"ADC"}, no_carry)),
    ("SBC sets V from C", "forms", status_patch(sbc_v_from_c)),
    ("BIT takes V from bit 5", "forms", status_patch(bit_v_bit5)),
    ("CMP of equal values clears C", "boundary", status_patch(cmp_equal_clears_c)),
    ("decimal ADC without the low-digit adjustment", "bcd", ("_decimal_add", dadd_no_low_adjust)),
    ("decimal SBC without the high-digit adjustment", "bcd", ("decimal_sub", dsub_no_high_adjust)),
    ("decimal ADC takes N and V from the adjusted sum", "bcd",
     ("decimal_add_flags", dadd_nv_adjusted)),
    ("JMP ($xxFF) carries into the high byte", "boundary", ("B.ind_pointer", ind_carries)),
    ("zp,X and zp,Y wrap at 16 bits", "boundary", ("B.zp_index", zp_index_16)),
    ("abs,X and abs,Y wrap within the page", "forms", ("B.abs_index", abs_index_in_page)),
    ("abs,X and abs,Y wrap within the page, blocks", "blocks", ("B.abs_index", abs_index_in_page)),
    ("indexed access makes a dummy read (access probes)", "boundary",
     ("B.abs_index", abs_index_dummy_read)),
    ("the (zp) pointer follows the core's deviation", "boundary",
     ("B.zp_pointer", zp_pointer_unwrapped)),
    ("BRK pushes the address + 1", "forms", ("B.brk_return", brk_plus_1)),
    ("a pull at S = $FF reads $0200", "boundary", ("B.pull", pull_no_wrap)),
    ("RTS does not add 1", "forms", ("B.ret_target", rts_no_plus_1)),
    ("ROR ignores the carry", "forms", lift_patch({"ROR"}, no_carry)),
    ("LAX leaves X", "forms", lift_patch({"LAX"}, lax_keeps_x)),
    ("PHP pushes B clear", "forms", lift_patch({"PHP"}, php_b_clear)),
    ("TXS sets N and Z", "forms", lift_patch({"TXS"}, txs_sets_nz)),
    ("branch offsets are unsigned", "forms", ("decode", branch_unsigned)),
]


def apply(target: str, fn) -> None:
    if target.startswith("B."):
        setattr(S._B, target[2:], fn)
    else:
        setattr(I, target, fn)


def restore() -> None:
    for n, f in real.items():
        setattr(I, n, f)
    for n, f in real_b.items():
        setattr(S._B, n, f)


def run(corpus: str, images, oracle) -> tuple[bool, str]:
    h = X.Harness(oracle, random.Random(41))
    if corpus == "forms":
        X.run_forms(h, 20)
    elif corpus == "boundary":
        X.run_boundary(h, 10)
    elif corpus == "bcd":
        X.run_bcd(h, 5)
    elif corpus == "blocks":
        X.run_blocks(h, images, 1, limit=1500)
    ok, lines = X.summary(h, [corpus])
    return ok, "; ".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("images", type=Path, help="capture directory (tools/test_6502.sh)")
    a = ap.parse_args(argv)
    oracle = X.Oracle()
    images = image.load(a.images)
    failed = 0
    for corpus in ("forms", "boundary", "bcd", "blocks"):
        ok, text = run(corpus, images, oracle)
        if not ok:
            print(f"6502-sabotage: FAIL the unplanted {corpus} corpus is not clean: {text}")
            failed += 1
    caught = 0
    for name, corpus, (target, fn) in PLANTS:
        apply(target, fn)
        try:
            ok, text = run(corpus, images, oracle)
        except Exception as e:      # a broken plant is a failure, not a catch
            print(f"6502-sabotage: FAIL {name}: the plant raised {type(e).__name__}: {e}")
            failed += 1
            continue
        finally:
            restore()
        if ok:
            print(f"6502-sabotage: FAIL {name}: not caught ({corpus}: {text})")
            failed += 1
        else:
            caught += 1
            print(f"6502-sabotage: ok   {name}: caught ({corpus}: {text})")
    print(f"6502-sabotage: {caught} of {len(PLANTS)} plants caught, {failed} failures")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
