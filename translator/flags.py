"""Where the 6502's flags live in generated 68000 code (docs/translator-design.md T6).

N, V, Z and C are tracked statically, per instruction, as the set of places that hold each
flag's value. D and I are never here: they live in the state bytes `G_D` and `G_I`, which
every instruction that writes them keeps (T7, T13).

A place (`Loc`):
  ("x",)         C: the X bit           ("xi",)       C inverted in the X bit (SBC's borrow)
  ("cc",)        C: the CCR's C bit     ("cci",)      C inverted in the CCR's C bit (CMP)
  ("n",) ("z",) ("v",)                  N, Z, V: the CCR bit, with the 6502's meaning
  ("r", dn)      a data register's low byte: N is its bit 7; Z that it is 0; C and V that it is
                 not 0
  ("ri", dn)     C: the register's low byte is 0
  ("m", "G_V")   V: the state byte is not 0
  ("k", 0 | 1)   a constant

The canonical form, at every leader, call, return and exit, for the flags live there: C in X,
N in d3 (bit 7), Z in d4 (zero means Z), V in G_V. d3, d4 and d5 (the C carrier) hold no other
flag.

`effects(line)` names what one emitted line changes: registers, the CCR, X and the state bytes.
It knows every form the lowering emits and raises on any other, so a new form cannot silently
leave a flag claimed in a place it clobbered.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

TRACKED = ("N", "V", "Z", "C")
HOME = {"C": ("x",), "N": ("r", "d3"), "Z": ("r", "d4"), "V": ("m", "G_V")}
CARRIER = {"N": "d3", "Z": "d4", "C": "d5"}
STATE = ("G_V", "G_D", "G_I")
SCRATCH = ("d6", "d7", "a0", "a1")


class FlagError(Exception):
    pass


# ---- line effects ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Effect:
    regs: frozenset = frozenset()     # data and address registers written (d0..d7, a0..a7)
    ccr: bool = False                 # N, Z, V and C changed
    x: bool = False                   # X changed
    state: frozenset = frozenset()    # state bytes written
    calls: bool = False               # a jsr: the callee's contract applies


NONE = Effect()
REG = re.compile(r"\b([da][0-7])\b")
# instructions by their CCR and X effect
CCR_X = {"add", "addi", "addq", "addx", "sub", "subi", "subq", "subx", "neg", "negx", "lsl",
         "lsr", "asl", "asr", "roxl", "roxr"}
CCR_ONLY = {"move", "moveq", "and", "andi", "or", "ori", "eor", "eori", "not", "cmp", "cmpi",
            "tst", "rol", "ror", "btst", "clr", "ext", "swap", "cmpa"}
NO_CCR = {"movea", "lea", "adda", "suba", "exg", "pea", "nop", "bra", "jmp", "rts", "dc",
          "ds", "even", "cnop"}
SCC = {"st", "sf", "shi", "sls", "scc", "scs", "sne", "seq", "svc", "svs", "spl", "smi", "sge",
       "slt", "sgt", "sle"}
BCC = {"b" + c for c in ("hi", "ls", "cc", "cs", "ne", "eq", "vc", "vs", "pl", "mi", "ge", "lt",
                         "gt", "le")}
# what a jsr's callee may change (support.py helpers and runtime entries; docs/m68k-core.md)
CALL_CLOBBERS = {
    "default": Effect(frozenset({"d6", "d7", "a0", "a1"}), True, True, frozenset(), True),
}


def split(line: str) -> tuple[str, str, list[str]]:
    """mnemonic, size and operands of one emitted line ('' for labels and comments)."""
    s = line.split(";", 1)[0].rstrip()
    if not s or not s[0].isspace():
        return "", "", []
    parts = s.split(None, 1)
    m = parts[0].lower()
    mn, _, size = m.partition(".")
    ops = []
    if len(parts) > 1:
        depth, cur = 0, ""
        for ch in parts[1]:
            if ch == "," and depth == 0:
                ops.append(cur.strip())
                cur = ""
                continue
            depth += ch == "("
            depth -= ch == ")"
            cur += ch
        ops.append(cur.strip())
    return mn, size, ops


def _written(op: str) -> set[str]:
    """Registers an operand writes as a destination: a register, or the address register of
    a postincrement or predecrement."""
    if re.fullmatch(r"[da][0-7]", op):
        return {op}
    m = re.fullmatch(r"-\((a[0-7])\)|\((a[0-7])\)\+", op)
    if m:
        return {m.group(1) or m.group(2)}
    return set()


def _side(op: str) -> set[str]:
    """Address registers a source operand changes (postincrement, predecrement)."""
    m = re.fullmatch(r"-\((a[0-7])\)|\((a[0-7])\)\+", op)
    return {m.group(1) or m.group(2)} if m else set()


def effects(line: str, calls: dict[str, Effect] | None = None) -> Effect:
    mn, size, ops = split(line)
    if not mn:
        return NONE
    if mn in BCC or mn in NO_CCR:
        regs = set()
        if mn in ("movea", "lea", "adda", "suba") and ops:
            regs |= _written(ops[-1])
            regs |= _side(ops[0])
        if mn == "exg":
            regs |= set(ops)
        return Effect(frozenset(regs))
    if mn == "jsr":
        t = ops[0]
        table = calls or {}
        return table.get(t, CALL_CLOBBERS["default"])
    if mn in SCC:
        st = frozenset({ops[0]}) if ops[0] in STATE else frozenset()
        return Effect(frozenset(_written(ops[0])), False, False, st)
    if ops and ops[-1] == "ccr":
        if mn == "move":
            return Effect(frozenset(), True, True)
        # andi, ori, eori to the CCR: the caller says which bits; X only is the emitted form
        imm = int(ops[0].lstrip("#$"), 16)
        x_only = (mn == "andi" and imm == 0xEF) or (mn in ("ori", "eori") and imm == 0x10)
        if not x_only:
            raise FlagError(f"an unmodelled CCR operation: {line.strip()}")
        return Effect(frozenset(), False, True)
    if mn in CCR_X or mn in CCR_ONLY:
        regs = set()
        if ops:
            dst = ops[-1]
            if mn not in ("cmp", "cmpi", "tst", "btst", "cmpa"):
                regs |= _written(dst)
            for o in ops[:-1]:
                regs |= _side(o)
            if mn in ("cmp", "cmpi", "tst", "btst", "cmpa"):
                regs |= _side(dst)
        st = frozenset(o for o in ops[-1:] if o in STATE and mn not in ("cmp", "cmpi", "tst",
                                                                          "btst"))
        # subx of a register from itself is -X: it leaves X as it was
        x = mn in CCR_X and not (mn == "subx" and len(ops) == 2 and ops[0] == ops[1])
        return Effect(frozenset(regs), True, x, st)
    raise FlagError(f"an unmodelled instruction: {line.strip()}")


# ---- places ---------------------------------------------------------------------------------

def survives(loc: tuple, e: Effect) -> bool:
    k = loc[0]
    if k in ("x", "xi"):
        return not e.x
    if k in ("cc", "cci", "n", "z", "v"):
        return not e.ccr
    if k in ("r", "ri"):
        return loc[1] not in e.regs
    if k == "m":
        return loc[1] not in e.state
    return True                                       # constants


@dataclass
class State:
    loc: dict[str, set] = field(default_factory=lambda: {f: set() for f in TRACKED})

    def copy(self) -> "State":
        return State({f: set(v) for f, v in self.loc.items()})

    def apply(self, e: Effect) -> None:
        for f in TRACKED:
            self.loc[f] = {p for p in self.loc[f] if survives(p, e)}

    def set(self, f: str, *places) -> None:
        self.loc[f] = set(places)

    def add(self, f: str, *places) -> None:
        self.loc[f] |= set(places)

    def has(self, f: str) -> bool:
        return bool(self.loc[f])

    def keep_only(self, live) -> None:
        for f in TRACKED:
            if f not in live:
                self.loc[f] = set()

    def key(self) -> tuple:
        return tuple(tuple(sorted(self.loc[f])) for f in TRACKED)

    @classmethod
    def canonical(cls, live) -> "State":
        s = cls()
        for f in TRACKED:
            if f in live:
                s.loc[f] = {HOME[f]}
        return s

    def text(self) -> str:
        return " ".join(f"{f}:" + "/".join("".join(map(str, p)) for p in sorted(self.loc[f]))
                        for f in TRACKED if self.loc[f])


# ---- moving flags ---------------------------------------------------------------------------

def scc_into(f: str, loc: tuple, reg: str) -> tuple[str, tuple] | None:
    """An Scc that copies a CCR-held flag into `reg` (or the state byte) without changing the
    CCR; returns the line and the new place."""
    k = loc[0]
    if f == "N" and k == "n":
        return f"smi\t{reg}", ("r", reg)
    if f == "Z" and k == "z":
        return f"sne\t{reg}", ("r", reg)
    if f == "V" and k == "v":
        return f"svs\t{reg}", ("m", reg) if reg in STATE else ("r", reg)
    if f == "C" and k == "cc":
        return f"scs\t{reg}", ("r", reg)
    if f == "C" and k == "cci":
        return f"scc\t{reg}", ("r", reg)
    return None


class Mover:
    """Emits the lines that move flags between places, applying their effects to a State."""

    def __init__(self, st: State, emit):
        self.st = st
        self.emit = emit            # emit(line) -> applies effects to self.st

    def _best(self, f: str, kinds) -> tuple | None:
        for k in kinds:
            for p in sorted(self.st.loc[f]):
                if p[0] == k:
                    return p
        return None

    # C into X, in 6502 polarity (want=True) or inverted (want=False)
    def c_to_x(self, want: bool = True, tmp: str = "d7") -> None:
        st = self.st
        good, bad = (("x",), ("xi",)) if want else (("xi",), ("x",))
        if good in st.loc["C"]:
            return
        locs = st.loc["C"]
        if not locs:
            raise FlagError("C is needed in X and is nowhere")
        if bad in locs:
            self.emit("eori.b\t#$10,ccr")
            st.loc["C"] = {p for p in st.loc["C"] if p[0] not in ("x", "xi")}
            st.add("C", good)
            return
        k = self._best("C", ("k",))
        if k is not None:
            v = k[1] if want else 1 - k[1]
            self.emit("ori.b\t#$10,ccr" if v else "andi.b\t#$ef,ccr")
            st.add("C", good)
            return
        p = self._best("C", ("r", "ri", "cc", "cci"))
        # the register to negate holds C (want) or !C when not zero
        if p[0] in ("cc", "cci"):
            # scs leaves tmp not 0 when the CCR's C is set: C for cc, !C for cci
            positive = (p[0] == "cc") == want
            self.emit(f"{'scs' if positive else 'scc'}\t{tmp}")
            self.emit(f"neg.b\t{tmp}")
        else:
            reg = p[1]
            positive = (p[0] == "r") == want
            if positive:
                self.emit(f"neg.b\t{reg}")
            else:
                self.emit(f"tst.b\t{reg}")
                self.emit(f"seq\t{tmp}")
                self.emit(f"neg.b\t{tmp}")
        st.add("C", good)

    def save(self, f: str, survive: Effect) -> None:
        """Give `f` a place that `survive` does not clobber: its carrier (or G_V)."""
        st = self.st
        if any(survives(p, survive) for p in st.loc[f]):
            return
        if not st.loc[f]:
            raise FlagError(f"{f} is to be kept and is nowhere")
        target = "G_V" if f == "V" else CARRIER[f]
        for p in sorted(st.loc[f]):
            r = scc_into(f, p, target)
            if r:
                self.emit(r[0])
                st.add(f, r[1])
                return
        p = sorted(st.loc[f])[0]
        k = p[0]
        if k in ("r", "ri") and f != "C" or (f == "C" and k == "r"):
            self.emit(f"move.b\t{p[1]},{target}")
            st.add(f, ("m", target) if target in STATE else ("r", target))
            return
        if f == "C" and k == "ri":
            self.emit(f"tst.b\t{p[1]}")
            self.emit(f"seq\t{target}")
            st.add(f, ("r", target))
            return
        if f == "C" and k in ("x", "xi"):
            self.emit(f"subx.b\t{target},{target}")         # -X: not 0 when X is set; X kept
            st.add(f, ("r" if k == "x" else "ri", target))
            return
        raise FlagError(f"cannot save {f} from {p}")

    def canonical(self, flags) -> None:
        """Every flag of `flags` that has a place into its home (C in X, N in d3, Z in d4, V in
        G_V). Scc copies first (they keep the CCR), then register moves, X last."""
        st = self.st
        flags = [f for f in TRACKED if f in flags and st.loc[f]]
        for f in flags:
            if f == "C" or HOME[f] in st.loc[f]:
                continue
            target = "G_V" if f == "V" else CARRIER[f]
            for p in sorted(st.loc[f]):
                r = scc_into(f, p, target)
                if r:
                    self.emit(r[0])
                    st.add(f, r[1])
                    break
        if "C" in flags and ("x",) not in st.loc["C"] and not any(
                p[0] in ("x", "xi", "k", "r", "ri") for p in st.loc["C"]):
            # a CCR-held C: copy it out before the register moves clobber the CCR
            p = self._best("C", ("cc", "cci"))
            r = scc_into("C", p, "d5")
            self.emit(r[0])
            st.add("C", r[1])
        for f in flags:
            if f == "C" or HOME[f] in st.loc[f]:
                continue
            target = "G_V" if f == "V" else CARRIER[f]
            p = self._best(f, ("r", "k", "m"))
            if p is None:
                raise FlagError(f"{f}: no place to move home from ({st.text()})")
            if p[0] == "k":
                if f == "N":
                    self.emit(f"move.b\t#${0x80 if p[1] else 0:02x},{target}")
                elif f == "Z":
                    self.emit(f"move.b\t#{0 if p[1] else 1},{target}")
                else:
                    self.emit(f"{'st' if p[1] else 'sf'}\t{target}")
            else:
                self.emit(f"move.b\t{p[1]},{target}")
            st.add(f, HOME[f])
        if "C" in flags:
            self.c_to_x(True)

    def cond(self, f: str, want: int, tmp: str = "d7") -> str:
        """Lines that leave `f` testable, and the 68000 condition true when f == want. A
        constant flag returns 't' or 'f'."""
        st = self.st
        locs = st.loc[f]
        if not locs:
            raise FlagError(f"{f} is read and is nowhere")
        k = self._best(f, ("k",))
        if k is not None:
            return "t" if k[1] == want else "f"
        if f == "N":
            if ("n",) in locs:
                return "mi" if want else "pl"
            p = self._best("N", ("r",))
            self.emit(f"tst.b\t{p[1]}")
            st.add("N", ("n",))
            return "mi" if want else "pl"
        if f == "Z":
            if ("z",) in locs:
                return "eq" if want else "ne"
            p = self._best("Z", ("r",))
            self.emit(f"tst.b\t{p[1]}")
            st.add("Z", ("z",))
            return "eq" if want else "ne"
        if f == "V":
            if ("v",) in locs:
                return "vs" if want else "vc"
            p = self._best("V", ("m", "r"))
            self.emit(f"tst.b\t{p[1]}")
            return "ne" if want else "eq"
        # C
        if ("cc",) in locs:
            return "cs" if want else "cc"
        if ("cci",) in locs:
            return "cc" if want else "cs"
        p = self._best("C", ("x", "xi"))
        if p is not None:
            self.emit(f"subx.b\t{tmp},{tmp}")          # C := X, X kept
            st.add("C", ("cc",) if p[0] == "x" else ("cci",), ("r" if p[0] == "x" else "ri", tmp))
            return ("cs" if want else "cc") if p[0] == "x" else ("cc" if want else "cs")
        p = self._best("C", ("r", "ri"))
        self.emit(f"tst.b\t{p[1]}")
        set_ = (p[0] == "r") == bool(want)
        return "ne" if set_ else "eq"
