"""The forms of self-modifying code (docs/translator-design.md T12), from the classified code
writes of `annotations/self-modifying.csv` (`make map`).

- An operand patch: the patched instruction reads its operand bytes from guest memory at run
  time (translator/lower.py `Ctx.operand_bytes`), both bytes of the operand. Its address is then
  a run-time value, checked before the access (T8), and its store takes a computed mark (T9).
  The writers are plain stores.
- An opcode write: each writer's store is followed by a compare with the opcode the translation
  was made from (`Ctx.opcode_check`); any other value is a loud code-write stop. A writer must
  be a constant-address store, so the compare knows its address.

Anything else (a written byte of another class, a writer that is not a constant store, an
operand patch of an instruction whose mode has no run-time form) fails generation.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import image
from .decode import SIZE, decode

RUNTIME_MODES = ("abs", "abx", "aby")


def operand_word(lo: int, hi: int) -> bool:
    return lo % 2 == 0 and hi == lo + 1


class SmcError(Exception):
    pass


@dataclass
class Forms:
    operand: dict[tuple[str, int], tuple[int, int]] = field(default_factory=dict)
    opcode: dict[tuple[str, int], tuple[int, int]] = field(default_factory=dict)  # writer
    rows: list[dict] = field(default_factory=list)


def load(images: dict[str, image.Image], root=image.ANNOTATIONS) -> Forms:
    f = Forms()
    a = image.addr
    for r in image.rows("self-modifying.csv", root):
        f.rows.append(r)
        name, site, byte = r["image"], a(r["instruction"]), a(r["byte"])
        mem = images[name].mem
        i = decode(mem, site)
        if r["class"] == "operand":
            if i.mode not in RUNTIME_MODES or not site < byte < site + i.size \
                    or SIZE[i.mode] != 2:
                raise SmcError(f"{name} ${site:04X} {i.text()}: an operand patch of a form "
                               f"with no run-time operand (T12)")
            f.operand[(name, site)] = (site + 1, site + 2)
        elif r["class"] == "opcode":
            if byte != site:
                raise SmcError(f"{name} ${site:04X}: an opcode write to ${byte:04X}")
            for w in r["writers"].split():
                wa = a(w)
                wi = decode(mem, wa)
                if wi.mnem not in ("STA", "STX", "STY") or wi.mode not in ("zp", "abs") \
                        or wi.operand != byte:
                    raise SmcError(f"{name} ${wa:04X} {wi.text()}: an opcode writer that is no "
                                   f"constant store to ${byte:04X} (T12)")
                f.opcode[(name, wa)] = (byte, mem[byte])
        else:
            raise SmcError(f"{name} ${site:04X}: code-write class {r['class']!r} (T12)")
    return f
