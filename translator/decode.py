"""Table-driven NMOS 6502 decoder (docs/translator-design.md, T14).

The 151 documented opcodes, plus the two undocumented ones the survey found in executed code:
LAX abs ($AF) and LAX abs,Y ($BF). Any other byte at an instruction start raises DecodeError,
so generation fails instead of guessing (G-rules, AGENTS.md).

An Insn's `target` is the transfer target of a branch, JMP abs or JSR; `operand` is the raw
operand value (byte or little-endian word).
"""

from __future__ import annotations

from dataclasses import dataclass

# mode: operand size in bytes
SIZE = {'imp': 0, 'acc': 0, 'imm': 1, 'zp': 1, 'zpx': 1, 'zpy': 1, 'izx': 1, 'izy': 1,
        'rel': 1, 'abs': 2, 'abx': 2, 'aby': 2, 'ind': 2}

_ROWS = """
00 BRK imp  01 ORA izx  05 ORA zp   06 ASL zp   08 PHP imp  09 ORA imm  0A ASL acc  0D ORA abs
0E ASL abs  10 BPL rel  11 ORA izy  15 ORA zpx  16 ASL zpx  18 CLC imp  19 ORA aby  1D ORA abx
1E ASL abx  20 JSR abs  21 AND izx  24 BIT zp   25 AND zp   26 ROL zp   28 PLP imp  29 AND imm
2A ROL acc  2C BIT abs  2D AND abs  2E ROL abs  30 BMI rel  31 AND izy  35 AND zpx  36 ROL zpx
38 SEC imp  39 AND aby  3D AND abx  3E ROL abx  40 RTI imp  41 EOR izx  45 EOR zp   46 LSR zp
48 PHA imp  49 EOR imm  4A LSR acc  4C JMP abs  4D EOR abs  4E LSR abs  50 BVC rel  51 EOR izy
55 EOR zpx  56 LSR zpx  58 CLI imp  59 EOR aby  5D EOR abx  5E LSR abx  60 RTS imp  61 ADC izx
65 ADC zp   66 ROR zp   68 PLA imp  69 ADC imm  6A ROR acc  6C JMP ind  6D ADC abs  6E ROR abs
70 BVS rel  71 ADC izy  75 ADC zpx  76 ROR zpx  78 SEI imp  79 ADC aby  7D ADC abx  7E ROR abx
81 STA izx  84 STY zp   85 STA zp   86 STX zp   88 DEY imp  8A TXA imp  8C STY abs  8D STA abs
8E STX abs  90 BCC rel  91 STA izy  94 STY zpx  95 STA zpx  96 STX zpy  98 TYA imp  99 STA aby
9A TXS imp  9D STA abx  A0 LDY imm  A1 LDA izx  A2 LDX imm  A4 LDY zp   A5 LDA zp   A6 LDX zp
A8 TAY imp  A9 LDA imm  AA TAX imp  AC LDY abs  AD LDA abs  AE LDX abs  B0 BCS rel  B1 LDA izy
B4 LDY zpx  B5 LDA zpx  B6 LDX zpy  B8 CLV imp  B9 LDA aby  BA TSX imp  BC LDY abx  BD LDA abx
BE LDX aby  C0 CPY imm  C1 CMP izx  C4 CPY zp   C5 CMP zp   C6 DEC zp   C8 INY imp  C9 CMP imm
CA DEX imp  CC CPY abs  CD CMP abs  CE DEC abs  D0 BNE rel  D1 CMP izy  D5 CMP zpx  D6 DEC zpx
D8 CLD imp  D9 CMP aby  DD CMP abx  DE DEC abx  E0 CPX imm  E1 SBC izx  E4 CPX zp   E5 SBC zp
E6 INC zp   E8 INX imp  E9 SBC imm  EA NOP imp  EC CPX abs  ED SBC abs  EE INC abs  F0 BEQ rel
F1 SBC izy  F5 SBC zpx  F6 INC zpx  F8 SED imp  F9 SBC aby  FD SBC abx  FE INC abx
"""
DOCUMENTED: dict[int, tuple[str, str]] = {}
_t = _ROWS.split()
for _i in range(0, len(_t), 3):
    DOCUMENTED[int(_t[_i], 16)] = (_t[_i + 1], _t[_i + 2])
# T14: the undocumented opcodes executed by the game (docs/external-surface.md, "CPU")
UNDOCUMENTED = {0xAF: ('LAX', 'abs'), 0xBF: ('LAX', 'aby')}
OPCODES = {**DOCUMENTED, **UNDOCUMENTED}
assert len(DOCUMENTED) == 151

BRANCHES = {'BPL', 'BMI', 'BVC', 'BVS', 'BCC', 'BCS', 'BNE', 'BEQ'}
# instructions after which flow does not fall through
ENDS = {'RTS', 'RTI', 'JMP', 'BRK'}
STORES = {'STA', 'STX', 'STY'}
RMW = {'ASL', 'LSR', 'ROL', 'ROR', 'INC', 'DEC'}


class DecodeError(Exception):
    pass


@dataclass(frozen=True)
class Insn:
    addr: int
    op: int
    mnem: str
    mode: str
    size: int
    operand: int | None
    target: int | None      # branch, JMP abs, JSR

    def writes_memory(self) -> bool:
        return self.mnem in STORES or (self.mnem in RMW and self.mode != 'acc')

    def text(self) -> str:
        m, v = self.mode, self.operand
        if m == 'imp':
            return self.mnem
        if m == 'acc':
            return f'{self.mnem} A'
        if m == 'rel':
            return f'{self.mnem} ${self.target:04X}'
        w = f'${v:02X}' if SIZE[m] == 1 else f'${v:04X}'
        form = {'imm': '#{}', 'zp': '{}', 'zpx': '{},X', 'zpy': '{},Y', 'izx': '({},X)',
                'izy': '({}),Y', 'abs': '{}', 'abx': '{},X', 'aby': '{},Y', 'ind': '({})'}[m]
        return f'{self.mnem} {form.format(w)}'


def decode(mem: bytes, addr: int) -> Insn:
    """The instruction at addr in a 64 KB image. Operand bytes wrap at $FFFF as the 6502's
    program counter does."""
    op = mem[addr & 0xFFFF]
    if op not in OPCODES:
        raise DecodeError(f'${addr:04X}: opcode ${op:02X} is not decoded (T14)')
    mnem, mode = OPCODES[op]
    n = SIZE[mode]
    lo = mem[(addr + 1) & 0xFFFF]
    hi = mem[(addr + 2) & 0xFFFF]
    operand = None if n == 0 else lo if n == 1 else lo | hi << 8
    target = None
    if mode == 'rel':
        target = (addr + 2 + (lo - 256 if lo & 0x80 else lo)) & 0xFFFF
    elif mnem in ('JMP', 'JSR') and mode == 'abs':
        target = operand
    return Insn(addr, op, mnem, mode, 1 + n, operand, target)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description='The decoder table (docs/cpu-oracle.md).')
    ap.add_argument('--table', action='store_true', help='print "XX MNEM mode" per opcode')
    a = ap.parse_args(argv)
    if a.table:
        for op, (mnem, mode) in sorted(OPCODES.items()):
            print(f'{op:02X} {mnem} {mode}')


if __name__ == '__main__':
    main()
