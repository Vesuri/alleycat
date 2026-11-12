#!/usr/bin/env python3
"""The external-surface survey report (docs/external-surface.md).

usage: survey.py OUTDIR [--check reference/surface.tsv]

Reads OUTDIR/<run>/<tape>/survey.txt (written by refrun --survey, tools/survey.sh) and prints
what the original uses outside its own code and RAM, merged over the runs: the OS ROM code it
enters and the OS RAM it touches, every chip register with its values, sites, contexts and
scanlines, the display lists ANTIC fetched, decimal mode, undocumented opcodes and writes to
code. Phase 0 is the boot (before the game's entry at $932D), phase 1 the game.

--check FILE: every surface item seen (chip register, OS ROM entry, OS RAM variable, game code
run in OS RAM, ROM data block, interrupt source) must have
a row in FILE whose owner is a runtime surface of docs/architecture.md, or the owner
"question" with a note; and the survey's self-checks (operand decoding against the chip hooks
and the RAM writer, interrupt-context matching) must be clean. Exit 1 otherwise.
"""
import collections
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CHIP_NAMES = {
    0xD000: ('HPOSP0', 'M0PF'), 0xD001: ('HPOSP1', 'M1PF'), 0xD002: ('HPOSP2', 'M2PF'),
    0xD003: ('HPOSP3', 'M3PF'), 0xD004: ('HPOSM0', 'P0PF'), 0xD005: ('HPOSM1', 'P1PF'),
    0xD006: ('HPOSM2', 'P2PF'), 0xD007: ('HPOSM3', 'P3PF'), 0xD008: ('SIZEP0', 'M0PL'),
    0xD009: ('SIZEP1', 'M1PL'), 0xD00A: ('SIZEP2', 'M2PL'), 0xD00B: ('SIZEP3', 'M3PL'),
    0xD00C: ('SIZEM', 'P0PL'), 0xD00D: ('GRAFP0', 'P1PL'), 0xD00E: ('GRAFP1', 'P2PL'),
    0xD00F: ('GRAFP2', 'P3PL'), 0xD010: ('GRAFP3', 'TRIG0'), 0xD011: ('GRAFM', 'TRIG1'),
    0xD012: ('COLPM0', 'TRIG2'), 0xD013: ('COLPM1', 'TRIG3'), 0xD014: ('COLPM2', 'PAL'),
    0xD015: ('COLPM3', '-'), 0xD016: ('COLPF0', '-'), 0xD017: ('COLPF1', '-'),
    0xD018: ('COLPF2', '-'), 0xD019: ('COLPF3', '-'), 0xD01A: ('COLBK', '-'),
    0xD01B: ('PRIOR', '-'), 0xD01C: ('VDELAY', '-'), 0xD01D: ('GRACTL', '-'),
    0xD01E: ('HITCLR', '-'), 0xD01F: ('CONSOL', 'CONSOL'),
    0xD200: ('AUDF1', 'POT0'), 0xD201: ('AUDC1', 'POT1'), 0xD202: ('AUDF2', 'POT2'),
    0xD203: ('AUDC2', 'POT3'), 0xD204: ('AUDF3', 'POT4'), 0xD205: ('AUDC3', 'POT5'),
    0xD206: ('AUDF4', 'POT6'), 0xD207: ('AUDC4', 'POT7'), 0xD208: ('AUDCTL', 'ALLPOT'),
    0xD209: ('STIMER', 'KBCODE'), 0xD20A: ('SKREST', 'RANDOM'), 0xD20B: ('POTGO', '-'),
    0xD20C: ('-', '-'), 0xD20D: ('SEROUT', 'SERIN'), 0xD20E: ('IRQEN', 'IRQST'),
    0xD20F: ('SKCTL', 'SKSTAT'),
    0xD300: ('PORTA', 'PORTA'), 0xD301: ('PORTB', 'PORTB'), 0xD302: ('PACTL', 'PACTL'),
    0xD303: ('PBCTL', 'PBCTL'),
    0xD400: ('DMACTL', '-'), 0xD401: ('CHACTL', '-'), 0xD402: ('DLISTL', '-'),
    0xD403: ('DLISTH', '-'), 0xD404: ('HSCROL', '-'), 0xD405: ('VSCROL', '-'),
    0xD406: ('-', '-'), 0xD407: ('PMBASE', '-'), 0xD408: ('-', '-'), 0xD409: ('CHBASE', '-'),
    0xD40A: ('WSYNC', '-'), 0xD40B: ('-', 'VCOUNT'), 0xD40C: ('-', 'PENH'),
    0xD40D: ('-', 'PENV'), 0xD40E: ('NMIEN', '-'), 0xD40F: ('NMIRES', 'NMIST'),
}

# Atari OS RAM names (Atari OS manual / Mapping the Atari), for the addresses the survey reports.
OS_RAM = {
    0x00: 'LINZBS', 0x02: 'CASINI', 0x04: 'RAMLO', 0x06: 'TRAMSZ', 0x07: 'CMCMD', 0x08: 'WARMST',
    0x09: 'BOOT?', 0x0A: 'DOSVEC', 0x0C: 'DOSINI', 0x0E: 'APPMHI', 0x10: 'POKMSK', 0x11: 'BRKKEY',
    0x12: 'RTCLOK', 0x13: 'RTCLOK+1', 0x14: 'RTCLOK+2', 0x15: 'BUFADR', 0x17: 'ICCOMT',
    0x18: 'DSKFMS', 0x1A: 'DSKUTL', 0x1C: 'PTIMOT', 0x1D: 'PBPNT', 0x1E: 'PBUFSZ', 0x1F: 'PTEMP',
    0x20: 'ICHIDZ', 0x30: 'STATUS', 0x31: 'CHKSUM', 0x32: 'BUFRLO', 0x33: 'BUFRHI',
    0x34: 'BFENLO', 0x35: 'BFENHI', 0x36: 'CRETRY', 0x37: 'DRETRY', 0x38: 'BUFRFL',
    0x39: 'RECVDN', 0x3A: 'XMTDON', 0x3B: 'CHKSNT', 0x3C: 'NOCKSM', 0x3D: 'BPTR', 0x3E: 'FTYPE',
    0x3F: 'FEOF', 0x40: 'FREQ', 0x41: 'SOUNDR', 0x42: 'CRITIC', 0x43: 'FMSZPG', 0x4A: 'CKEY',
    0x4B: 'CASSBT', 0x4C: 'DSTAT', 0x4D: 'ATRACT', 0x4E: 'DRKMSK', 0x4F: 'COLRSH', 0x50: 'TEMP',
    0x51: 'HOLD1', 0x52: 'LMARGN', 0x53: 'RMARGN', 0x54: 'ROWCRS', 0x55: 'COLCRS', 0x57: 'DINDEX',
    0x58: 'SAVMSC', 0x59: 'SAVMSC+1', 0x5A: 'OLDROW', 0x5B: 'OLDCOL', 0x5D: 'OLDCHR',
    0x5E: 'OLDADR', 0x60: 'NEWROW', 0x61: 'NEWCOL', 0x63: 'LOGCOL', 0x64: 'ADRESS', 0x66: 'MLTTMP',
    0x68: 'SAVADR', 0x6A: 'RAMTOP', 0x6B: 'BUFCNT', 0x6C: 'BUFSTR', 0x6E: 'BITMSK', 0x6F: 'SHFAMT',
    0x70: 'ROWAC', 0x72: 'COLAC', 0x74: 'ENDPT', 0x76: 'DELTAR', 0x77: 'DELTAC', 0x79: 'ROWINC',
    0x7A: 'COLINC', 0x7B: 'SWPFLG', 0x7C: 'HOLDCH', 0x7D: 'INSDAT', 0x7E: 'COUNTR',
    0x200: 'VDSLST', 0x201: 'VDSLST+1', 0x202: 'VPRCED', 0x204: 'VINTER', 0x206: 'VBREAK',
    0x208: 'VKEYBD', 0x20A: 'VSERIN', 0x20C: 'VSEROR', 0x20E: 'VSEROC', 0x210: 'VTIMR1',
    0x212: 'VTIMR2', 0x214: 'VTIMR4', 0x216: 'VIMIRQ', 0x218: 'CDTMV1', 0x21A: 'CDTMV2',
    0x21C: 'CDTMV3', 0x21E: 'CDTMV4', 0x220: 'CDTMV5', 0x222: 'VVBLKI', 0x223: 'VVBLKI+1',
    0x224: 'VVBLKD', 0x225: 'VVBLKD+1', 0x226: 'CDTMA1', 0x228: 'CDTMA2', 0x22A: 'CDTMF3',
    0x22B: 'SRTIMR', 0x22C: 'CDTMF4', 0x22D: 'INTEMP', 0x22E: 'CDTMF5', 0x22F: 'SDMCTL',
    0x230: 'SDLSTL', 0x231: 'SDLSTH', 0x232: 'SSKCTL', 0x234: 'LPENH', 0x235: 'LPENV',
    0x236: 'BRKKY', 0x238: 'VPIRQ', 0x23A: 'CDEVIC', 0x23B: 'CCOMND', 0x23C: 'CAUX1',
    0x23D: 'CAUX2', 0x23E: 'TEMP', 0x23F: 'ERRFLG', 0x240: 'DFLAGS', 0x241: 'DBSECT',
    0x242: 'BOOTAD', 0x244: 'COLDST', 0x246: 'DSKTIM', 0x247: 'LINBUF', 0x26F: 'GPRIOR',
    0x270: 'PADDL0', 0x278: 'STICK0', 0x279: 'STICK1', 0x27A: 'STICK2', 0x27B: 'STICK3',
    0x27C: 'PTRIG0', 0x284: 'STRIG0', 0x285: 'STRIG1', 0x286: 'STRIG2', 0x287: 'STRIG3',
    0x288: 'CSTAT', 0x289: 'WMODE', 0x28A: 'BLIM', 0x290: 'TXTROW', 0x291: 'TXTCOL',
    0x293: 'TINDEX', 0x294: 'TXTMSC', 0x296: 'TXTOLD', 0x29C: 'TMPX1', 0x29D: 'HOLD3',
    0x29E: 'SUBTMP', 0x29F: 'HOLD2', 0x2A0: 'DMASK', 0x2A1: 'TMPLBT', 0x2A2: 'ESCFLG',
    0x2A3: 'TABMAP', 0x2B2: 'LOGMAP', 0x2B6: 'INVFLG', 0x2B7: 'FILFLG', 0x2B8: 'TMPROW',
    0x2B9: 'TMPCOL', 0x2BB: 'SCRFLG', 0x2BC: 'HOLD4', 0x2BD: 'HOLD5', 0x2BE: 'SHFLOK',
    0x2BF: 'BOTSCR', 0x2C0: 'PCOLR0', 0x2C1: 'PCOLR1', 0x2C2: 'PCOLR2', 0x2C3: 'PCOLR3',
    0x2C4: 'COLOR0', 0x2C5: 'COLOR1', 0x2C6: 'COLOR2', 0x2C7: 'COLOR3', 0x2C8: 'COLOR4',
    0x2E0: 'RUNAD', 0x2E1: 'RUNAD+1', 0x2E2: 'INITAD', 0x2E4: 'RAMSIZ', 0x2E5: 'MEMTOP',
    0x2E7: 'MEMLO', 0x2E9: 'HNDLOD', 0x2EA: 'DVSTAT', 0x2EE: 'CBAUDL', 0x2EF: 'CBAUDH',
    0x2F0: 'CRSINH', 0x2F1: 'KEYDEL', 0x2F2: 'CH1', 0x2F3: 'CHACT', 0x2F4: 'CHBAS',
    0x2FA: 'CHAR', 0x2FB: 'ATACHR', 0x2FC: 'CH', 0x2FD: 'FILDAT', 0x2FE: 'DSPFLG',
    0x2FF: 'SSFLAG', 0x300: 'DDEVIC', 0x301: 'DUNIT', 0x302: 'DCOMND', 0x303: 'DSTATS',
    0x304: 'DBUFLO', 0x305: 'DBUFHI', 0x306: 'DTIMLO', 0x308: 'DBYTLO', 0x309: 'DBYTHI',
    0x30A: 'DAUX1', 0x30B: 'DAUX2', 0x30C: 'TIMER1', 0x30E: 'ADDCOR', 0x30F: 'CASFLG',
    0x310: 'TIMER2', 0x312: 'TEMP1', 0x314: 'TEMP2', 0x315: 'TEMP3', 0x316: 'SAVIO',
    0x317: 'TIMFLG', 0x318: 'STACKP', 0x319: 'TSTAT', 0x31A: 'HATABS', 0x340: 'IOCB0',
    0x3E8: 'SCRFLG', 0x3FD: 'CASBUF',
}

# The Atari OS ROM's published entry points (the jump vectors at $E450 and the hardware
# vectors), which every OS revision and AltirraOS keep.
OS_VECTORS = {
    0xE450: 'DISKIV', 0xE453: 'DSKINV', 0xE456: 'CIOV', 0xE459: 'SIOV', 0xE45C: 'SETVBV',
    0xE45F: 'SYSVBV', 0xE462: 'XITVBV', 0xE465: 'SIOINV', 0xE468: 'SENDEV', 0xE46B: 'INTINV',
    0xE46E: 'CIOINV', 0xE471: 'BLKBDV', 0xE474: 'WARMSV', 0xE477: 'COLDSV', 0xE47A: 'RBLOKV',
    0xE47D: 'CSOPIV',
}

MNEMONIC = (
    'BRK ORA KIL SLO NOP ORA ASL SLO PHP ORA ASL ANC NOP ORA ASL SLO '
    'BPL ORA KIL SLO NOP ORA ASL SLO CLC ORA NOP SLO NOP ORA ASL SLO '
    'JSR AND KIL RLA BIT AND ROL RLA PLP AND ROL ANC BIT AND ROL RLA '
    'BMI AND KIL RLA NOP AND ROL RLA SEC AND NOP RLA NOP AND ROL RLA '
    'RTI EOR KIL SRE NOP EOR LSR SRE PHA EOR LSR ALR JMP EOR LSR SRE '
    'BVC EOR KIL SRE NOP EOR LSR SRE CLI EOR NOP SRE NOP EOR LSR SRE '
    'RTS ADC KIL RRA NOP ADC ROR RRA PLA ADC ROR ARR JMP ADC ROR RRA '
    'BVS ADC KIL RRA NOP ADC ROR RRA SEI ADC NOP RRA NOP ADC ROR RRA '
    'NOP STA NOP SAX STY STA STX SAX DEY NOP TXA XAA STY STA STX SAX '
    'BCC STA KIL SHA STY STA STX SAX TYA STA TXS TAS SHY STA SHX SHA '
    'LDY LDA LDX LAX LDY LDA LDX LAX TAY LDA TAX LXA LDY LDA LDX LAX '
    'BCS LDA KIL LAX LDY LDA LDX LAX CLV LDA TSX LAS LDY LDA LDX LAX '
    'CPY CMP NOP DCP CPY CMP DEC DCP INY CMP DEX AXS CPY CMP DEC DCP '
    'BNE CMP KIL DCP NOP CMP DEC DCP CLD CMP NOP DCP NOP CMP DEC DCP '
    'CPX SBC NOP ISC CPX SBC INC ISC INX SBC NOP SBC CPX SBC INC ISC '
    'BEQ SBC KIL ISC NOP SBC INC ISC SED SBC NOP ISC NOP SBC INC ISC').split()
# the 151 documented opcodes
DOCUMENTED = set(int(x, 16) for x in (
    '00 01 05 06 08 09 0A 0D 0E 10 11 15 16 18 19 1D 1E 20 21 24 25 26 28 29 2A 2C 2D 2E 30 31 '
    '35 36 38 39 3D 3E 40 41 45 46 48 49 4A 4C 4D 4E 50 51 55 56 58 59 5D 5E 60 61 65 66 68 69 '
    '6A 6C 6D 6E 70 71 75 76 78 79 7D 7E 81 84 85 86 88 8A 8C 8D 8E 90 91 94 95 96 98 99 9A 9D '
    'A0 A1 A2 A4 A5 A6 A8 A9 AA AC AD AE B0 B1 B4 B5 B6 B8 B9 BA BC BD BE C0 C1 C4 C5 C6 C8 C9 '
    'CA CC CD CE D0 D1 D5 D6 D8 D9 DD DE E0 E1 E4 E5 E6 E8 E9 EA EC ED EE F0 F1 F5 F6 F8 F9 FD '
    'FE').split())
assert len(DOCUMENTED) == 151

PHASE = ('boot', 'game')


def _mode(op):
    cc, aaa, bbb = op & 3, op >> 5, (op >> 2) & 7
    if cc in (1, 3):
        m = ('izx', 'zp', 'imm', 'abs', 'izy', 'zpx', 'aby', 'abx')[bbb]
        if cc == 3 and aaa in (4, 5) and bbb in (5, 7):
            m = 'zpy' if bbb == 5 else 'aby'
        return m
    if cc == 2:
        return {0: 'imm' if aaa >= 4 else 'imp', 1: 'zp', 3: 'abs', 5: 'zpy' if aaa in (4, 5) else 'zpx',
                7: 'aby' if aaa in (4, 5) else 'abx'}.get(bbb, 'imp')
    return {0: 'abs' if aaa == 1 else 'imm' if aaa >= 4 else 'imp', 1: 'zp', 3: 'ind' if aaa == 3 else 'abs',
            4: 'rel', 5: 'zpx', 7: 'abx'}.get(bbb, 'imp')


# operand mode per opcode (NMOS 6502, undocumented included), as survey.c decodes it
MODES = [_mode(op) for op in range(256)]


def chip_name(addr, rw):
    base = {0xD0: 0xD000 + (addr & 0x1F), 0xD2: 0xD200 + (addr & 0x0F),
            0xD3: 0xD300 + (addr & 0x03), 0xD4: 0xD400 + (addr & 0x0F)}.get(addr >> 8)
    if base is None:
        return None, '?'
    n = CHIP_NAMES[base][0 if rw == 'w' else 1]
    return base, n


def os_ram_name(a):
    if a in OS_RAM:
        return OS_RAM[a]
    for b in range(a - 1, max(a - 16, -1), -1):
        if b in OS_RAM:
            return '%s+%d' % (OS_RAM[b], a - b)
    return '-'


def h(v, w=4):
    return '$%0*X' % (w, v)


def ranges(addrs):
    """Collapse sorted addresses into $A-$B strings."""
    out, start, last = [], None, None
    for a in sorted(addrs):
        if start is None:
            start = last = a
        elif a == last + 1:
            last = a
        else:
            out.append((start, last))
            start = last = a
    if start is not None:
        out.append((start, last))
    return out


class Survey:
    def __init__(self):
        self.runs = []
        self.exec = collections.Counter()      # (phase, ctx, pc) -> count
        self.op = {}                            # pc -> opcode
        self.pairs = collections.Counter()      # (kind, phase, ctx, pc, addr, extra) -> count
        self.hwval = collections.Counter()      # (phase, rw, reg, value)
        self.hwline = collections.Counter()     # (phase, rw, reg, ctx, line)
        self.hwmax = collections.Counter()      # (phase, reg) -> max
        self.entries = collections.Counter()    # (phase, ctx, line, status)
        self.interrupts = collections.Counter()  # (run, phase, ctx)
        self.intmax = collections.Counter()     # (run, phase, ctx) -> most in one frame
        self.frames = collections.Counter()     # (run, phase)
        self.dls = []                           # (run, phase, first, last, count, sig)
        self.readfirst = set()                  # (first, last) RAM ranges
        self.outdir = ''

    def load(self, run, path):
        self.runs.append(run)
        with open(path) as f:
            for line in f:
                if line.startswith('#'):
                    continue
                t = line.split()
                k = t[0]
                if k == 'exec':
                    pc = int(t[3][1:], 16)
                    self.exec[(int(t[1]), t[2], pc)] += int(t[5])
                    self.op[pc] = int(t[4][1:], 16)
                elif k == 'codewrite':
                    self.pairs[(k, int(t[1]), t[2], int(t[3][1:], 16), int(t[4][1:], 16),
                                int(t[6][1:], 16))] += int(t[7])
                elif k in ('read', 'write', 'opvar', 'decimal', 'dset', 'ind',
                           'rti-unmatched', 'ea-mismatch', 'edge'):
                    self.pairs[(k, int(t[1]), t[2], int(t[3][1:], 16), int(t[4][1:], 16),
                                int(t[5][1:], 16))] += int(t[6])
                elif k == 'xfer':
                    via = t[5]
                    self.pairs[('xfer', int(t[1]), t[2], int(t[3][1:], 16), int(t[4][1:], 16),
                                via)] += int(t[6])
                elif k == 'entry':
                    self.entries[(int(t[1]), t[2], int(t[3].split('=')[1]),
                                  int(t[4].split('=')[1][1:], 16))] += int(t[5])
                elif k == 'hwval':
                    self.hwval[(int(t[1]), t[2], int(t[3][1:], 16), int(t[4][1:], 16))] += int(t[5])
                elif k == 'hwline':
                    self.hwline[(int(t[1]), t[2], int(t[3][1:], 16), t[4], int(t[5]))] += int(t[6])
                elif k == 'hwmax':
                    key = (int(t[1]), int(t[2][1:], 16))
                    self.hwmax[key] = max(self.hwmax[key], int(t[3]))
                elif k == 'interrupts':
                    self.interrupts[(run, int(t[1]), t[2])] += int(t[3])
                    self.intmax[(run, int(t[1]), t[2])] = int(t[4].split('=')[1])
                elif k == 'frames':
                    self.frames[(run, int(t[1]))] += int(t[2])
                elif k == 'dl':
                    first, last, count = int(t[2]), int(t[3]), int(t[4])
                    self.dls.append((run, int(t[1]), first, last, count, line.split(None, 5)[5].strip()))
                elif k == 'readfirst':
                    self.readfirst.add((int(t[1][1:], 16), int(t[2][1:], 16)))
                elif k == 'split':
                    pass
                else:
                    raise SystemExit('survey.py: %s: unknown record %s' % (path, k))

    def kind(self, k):
        return [(key, n) for key, n in self.pairs.items() if key[0] == k]


def load_all(outdir):
    s = Survey()
    s.outdir = outdir
    for run in sorted(os.listdir(outdir)):
        d = os.path.join(outdir, run)
        if not os.path.isdir(d):
            continue
        for tape in sorted(os.listdir(d)):
            p = os.path.join(d, tape, 'survey.txt')
            if os.path.isfile(p):
                s.load('%s/%s' % (run, tape), p)
    if not s.runs:
        raise SystemExit('survey.py: no survey.txt under %s' % outdir)
    return s


def section(title):
    print()
    print('== %s' % title)


def report(s):
    print('# survey over %d runs: %s' % (len(s.runs), ' '.join(s.runs)))

    section('runs: frames and interrupts per phase (0 boot, 1 game)')
    for run in s.runs:
        parts = []
        for p in (0, 1):
            ints = ' '.join('%s=%d (max %d/frame)' % (c, s.interrupts[(run, p, c)], s.intmax[(run, p, c)])
                            for c in ('vbi', 'dli', 'irq', 'nmi') if s.interrupts[(run, p, c)])
            parts.append('%s %d frames %s' % (PHASE[p], s.frames[(run, p)], ints))
        print('%-22s %s' % (run, ' | '.join(parts)))

    section('interrupt entries: phase ctx line-range status count (status: NMIST, or ~IRQST)')
    groups = collections.defaultdict(list)
    for (p, c, line, st), n in s.entries.items():
        groups[(p, c, st)].append((line, n))
    for (p, c, st), v in sorted(groups.items()):
        lines = collections.Counter()
        for line, n in v:
            lines[line] += n
        print('%s %-4s status=$%02X entries=%d lines=%s' % (
            PHASE[p], c, st, sum(lines.values()),
            ','.join('%d' % l if a == l else '%d-%d' % (a, l) for a, l in ranges(lines))))

    section('self-checks (must be empty)')
    bad = s.kind('ea-mismatch') + s.kind('rti-unmatched') + s.kind('opvar')
    for key, n in sorted(bad):
        print(key, n)
    print('self-check records: %d' % len(bad))

    section('code outside the OS ROM: opcodes executed (game phase, all contexts)')
    for p in (0, 1):
        ops = collections.Counter()
        for (ph, c, pc), n in s.exec.items():
            if ph == p and pc < 0xC000:
                ops[s.op[pc]] += n
        undoc = sorted(o for o in ops if o not in DOCUMENTED)
        print('%s: %d distinct opcodes, %d undocumented: %s' % (
            PHASE[p], len(ops), len(undoc), ' '.join('$%02X %s' % (o, MNEMONIC[o]) for o in undoc)))
        for o in undoc:
            sites = sorted(pc for (ph, c, pc) in s.exec if ph == p and pc < 0xC000 and s.op[pc] == o)
            print('  $%02X %s at %s' % (o, MNEMONIC[o], ' '.join(h(x) for x in sites)))
        for o in (0xF8, 0xD8, 0x78, 0x58, 0x00, 0x40):
            sites = sorted(set((c, pc) for (ph, c, pc) in s.exec if ph == p and pc < 0xC000 and s.op[pc] == o))
            if sites:
                print('  %s at %s' % (MNEMONIC[o], ' '.join('%s(%s)' % (h(pc), c) for c, pc in sites)))

    section('decimal mode: ADC/SBC executed with D set, and code run with D set, per context')
    for (k, p, c, pc, a, x), n in sorted(s.kind('decimal')):
        print('decimal %s %-4s %s %s %d' % (PHASE[p], c, h(pc), MNEMONIC[x], n))
    dset = collections.defaultdict(set)
    for (k, p, c, pc, a, x), n in s.kind('dset'):
        dset[(p, c, pc >= 0xC000)].add(pc)
    for (p, c, rom), pcs in sorted(dset.items()):
        print('D set: %s %-4s %s: %d PCs %s' % (PHASE[p], c, 'OS ROM' if rom else 'game',
              len(pcs), ' '.join('%s-%s' % (h(a), h(b)) if a != b else h(a) for a, b in ranges(pcs))))

    section('writes to executed code')
    for (k, p, c, pc, a, x), n in sorted(s.kind('codewrite')):
        print('codewrite %s %s %s -> %s = %s %d' % (PHASE[p], c, h(pc), h(a), h(x, 2), n))

    section('indirect jumps JMP (abs): site -> target')
    for (k, p, c, pc, a, x), n in sorted(s.kind('ind'), key=lambda t: (t[0][1], t[0][3], t[0][4])):
        print('ind %s %-4s %s -> %s %d' % (PHASE[p], c, h(pc), h(a), n))

    section('OS ROM: transfers between the OS ROM and RAM code (returns summed per ROM site)')
    rets = collections.Counter()
    for key, n in sorted(s.kind('xfer'), key=lambda t: (t[0][1], t[0][3], t[0][4])):
        k, p, c, frm, to, via = key
        if via.startswith('int'):
            continue
        viaop = int(via[1:], 16)
        if MNEMONIC[viaop] in ('RTI', 'RTS') and frm >= 0xC000:
            rets[(p, c, frm, MNEMONIC[viaop])] += n
            continue
        name = OS_VECTORS.get(to, '') if to >= 0xC000 else ''
        print('xfer %s %-4s %s -> %s via %s %s %d' % (PHASE[p], c, h(frm), h(to), MNEMONIC[viaop], name, n))
    for (p, c, frm, m), n in sorted(rets.items()):
        print('return %s %-4s %s %s to RAM code %d' % (PHASE[p], c, h(frm), m, n))

    section('OS ROM: code executed, per phase and context')
    for p in (0, 1):
        for c in ('main', 'vbi', 'dli', 'irq'):
            pcs = [pc for (ph, cx, pc) in s.exec if ph == p and cx == c and pc >= 0xC000]
            if pcs:
                n = sum(s.exec[(p, c, pc)] for pc in pcs)
                spans, cur = [], None
                for pc in sorted(pcs):  # instruction starts: gaps under 16 bytes join a span
                    if cur and pc - cur[1] < 16:
                        cur[1] = pc
                    else:
                        cur = [pc, pc]
                        spans.append(cur)
                print('%s %-4s %d PCs, %d instructions: %s' % (
                    PHASE[p], c, len(pcs), n, ' '.join('%s-%s' % (h(a), h(b)) for a, b in spans)))

    section('OS RAM ($0000-$007F, $0200-$047F), the stack page and ROM, as operands of code outside '
            'the OS ROM; runs of addresses with the same sites are joined')
    acc = collections.defaultdict(lambda: collections.defaultdict(set))
    for (k, p, c, pc, a, x), n in s.pairs.items():
        if k in ('read', 'write') and pc < 0xC000 and not (0xD000 <= a < 0xD800) and not (0x80 <= a < 0x100):
            acc[(p, a)][k].add((pc, c))

    def fmt(v):
        if not v:
            return '-'
        pcs = sorted(v)
        ctxs = sorted(set(c for _, c in pcs))
        sites = sorted(set(pc for pc, _ in pcs))
        return '%d sites (%s) %s' % (len(sites), ','.join(ctxs),
                                     ' '.join(h(pc) for pc in sites[:8]) + (' ...' if len(sites) > 8 else ''))
    rows = []
    for (p, a), kinds in sorted(acc.items()):
        key = (p, fmt(kinds['read']), fmt(kinds['write']))
        if rows and rows[-1][0] == key and rows[-1][2] == a - 1:
            rows[-1][2] = a
        else:
            rows.append([key, a, a])
    for (p, r, w), a, b2 in rows:
        nm = os_ram_name(a) if a < 0x480 else 'ROM'
        if 0x100 <= a < 0x200:
            nm = 'stack page'
        span = h(a) if a == b2 else '%s-%s' % (h(a), h(b2))
        print('%-11s %-10s %s  R: %s  W: %s' % (span, nm, PHASE[p], r, w))

    section('RAM the game read before writing it (game phase, outside the OS ROM), by who wrote it '
            'last before the game\'s entry (boot tape dump)')
    rf = set()
    for a, b2 in s.readfirst:
        rf.update(range(a, b2 + 1))
    wpath = os.path.join(s.outdir, 'ntsc', 'boot', 'game-entry', 'writer.bin')
    writer = open(wpath, 'rb').read() if os.path.exists(wpath) else None
    classes = collections.defaultdict(set)
    for a in rf:
        if writer is None:
            classes['unknown'].add(a)
            continue
        w = int.from_bytes(writer[4 * a:4 * a + 4], 'little')
        if w == 0xFFFFFFFF:
            cl = 'never written (power-on RAM)'
        elif w in (0x1FFFA, 0x1FFFE):
            cl = 'interrupt entry push'
        elif w == 0x20000:
            cl = 'the emulator'
        elif w >= 0xC000:
            cl = 'OS ROM'
        elif 0x700 <= w < 0x880:
            cl = 'the boot loader (the load stream)'
        elif 0x400 <= w < 0x44A:
            cl = 'the $0400 mover'
        else:
            cl = 'other code at %s' % h(w)
        classes[cl].add(a)
    for cl, addrs in sorted(classes.items()):
        rs = ranges(addrs)
        print('%s: %d bytes in %d runs' % (cl, len(addrs), len(rs)))
        for a, b2 in rs:
            if not cl.startswith('the $0400') and not cl.startswith('the boot loader') or a < 0x480:
                print('  %s %s' % (h(a) if a == b2 else '%s-%s' % (h(a), h(b2)),
                                   os_ram_name(a) if a < 0x80 or 0x200 <= a < 0x480 else ''))

    section('chip registers reached through an indirect or indexed operand whose base is not a chip '
            'address (sites outside the OS ROM; operands from the boot tape play dump)')
    mpath = os.path.join(s.outdir, 'ntsc', 'boot', 'play', 'ram.bin')
    mem = open(mpath, 'rb').read() if os.path.exists(mpath) else None
    for (k, p, c, pc, a, x), n in sorted(s.pairs.items(), key=lambda t: (t[0][3], t[0][4])):
        if k not in ('read', 'write') or not 0xD000 <= a < 0xD800 or pc >= 0xC000 or mem is None:
            continue
        op = s.op.get(pc)
        mode = MODES[op]
        if mode in ('izx', 'izy'):
            why = '(%s) indirect via $%02X' % (mode, mem[pc + 1])
        elif mode in ('abx', 'aby'):
            base = mem[pc + 1] | (mem[pc + 2] << 8)
            if 0xD000 <= base < 0xD800:
                continue
            why = 'indexed from %s' % h(base)
        else:
            continue
        print('%s %s %s %s %s -> %s %s %s n=%d' % (PHASE[p], c, h(pc), MNEMONIC[op], why, h(a),
                                                  chip_name(a, k[0])[1], k, n))

    section('chip registers: per register and phase, reads (r) and writes (w)')
    regs = collections.defaultdict(lambda: collections.defaultdict(set))
    for (k, p, c, pc, a, x), n in s.pairs.items():
        if k in ('read', 'write') and 0xD000 <= a < 0xD800:
            regs[(a, k[0], p)]['sites'].add((pc, c))
    for (a, rw, p), d in sorted(regs.items()):
        base, name = chip_name(a, rw)
        vals = sorted((v, n) for (ph, r2, reg, v), n in s.hwval.items() if ph == p and r2 == rw and reg == base)
        nv = sum(n for _, n in vals)
        game = sorted(set(pc for pc, c in d['sites'] if pc < 0xC000))
        osr = sorted(set(pc for pc, c in d['sites'] if pc >= 0xC000))
        ctxs = sorted(set(c for _, c in d['sites']))
        lines = collections.defaultdict(collections.Counter)
        for (ph, r2, reg, c, line), n in s.hwline.items():
            if ph == p and r2 == rw and reg == base:
                lines[c][line] += n
        lr = ' '.join('%s:%s' % (c, ','.join('%d' % x if x == y else '%d-%d' % (x, y) for x, y in ranges(l)))
                      for c, l in sorted(lines.items()))
        vtxt = ' '.join('$%02X' % v for v, _ in vals) if len(vals) <= 24 else \
            '%d values $%02X-$%02X' % (len(vals), vals[0][0], vals[-1][0])
        mx = s.hwmax[(p, base)] if rw == 'w' else 0
        print('%s %s %-7s %s n=%d ctx=%s game=[%s] os=[%s]%s' % (
            h(a), rw, name, PHASE[p], nv, ','.join(ctxs),
            ' '.join(h(x) for x in game[:12]) + (' ...%d' % len(game) if len(game) > 12 else ''),
            ' '.join(h(x) for x in osr[:6]) + (' ...%d' % len(osr) if len(osr) > 6 else ''),
            ' max/frame=%d' % mx if mx else ''))
        print('      values: %s' % vtxt)
        print('      lines:  %s' % lr)

    section('display lists (signature with LMS addresses kept): run phase first last frames')
    for run, p, first, last, count, sig in sorted(s.dls, key=lambda t: (t[0], t[2])):
        print('%-22s %s %6d %6d %6d  %s' % (run, PHASE[p], first, last, count, sig))

    section('display-list structures: the instruction list with LMS and jump operands masked; '
            'frames per run, and the register values at the first fetch')
    struct = collections.defaultdict(lambda: {'frames': collections.Counter(), 'regs': collections.defaultdict(set),
                                              'lms': set()})
    for run, p, first, last, count, sig in s.dls:
        if sig == 'none':
            regs, insns = '', 'none (no display-list DMA)'
        else:
            regs, insns = sig.split(' | ', 1)
        key = (p, re.sub(r':[0-9A-F]{4}', ':....', insns))
        e = struct[key]
        e['frames'][run] += count
        e['lms'].add(insns)
        for kv in regs.split():
            k2, v = kv.split('=')
            e['regs'][k2].add(v)
    for (p, insns), e in sorted(struct.items(), key=lambda t: -sum(t[1]['frames'].values())):
        print('%s %7d frames, %d operand sets: %s' % (PHASE[p], sum(e['frames'].values()), len(e['lms']), insns))
        print('      runs: %s' % ' '.join('%s=%d' % kv for kv in sorted(e['frames'].items())))
        if e['regs']:
            print('      regs: %s' % ' '.join('%s=%s' % (k2, ','.join(sorted(v))) for k2, v in sorted(e['regs'].items())))

    section('display memory (game phase): the display lists, the screen memory ANTIC fetches '
            '(normal width; HSCROL lines fetch the wide width), the character sets and PM memory')
    widths = {2: 40, 3: 40, 4: 40, 5: 40, 6: 20, 7: 20, 8: 10, 9: 10, 10: 20, 11: 20, 12: 20, 13: 40, 14: 40, 15: 40}
    scr = set()
    for run, p, first, last, count, sig in s.dls:
        if p != 1 or sig == 'none':
            continue
        regs, insns = sig.split(' | ', 1)
        addr = None
        for tok in insns.split():
            m = re.match(r'([0-9A-F]{2})(?::([0-9A-F]{4}))?(?:x(\d+))?$', tok)
            if not m:
                continue
            ir, opnd, rep = int(m.group(1), 16), m.group(2), int(m.group(3) or 1)
            for _ in range(rep):
                mode = ir & 0x0F
                if mode >= 2:
                    if ir & 0x40:
                        addr = int(opnd, 16)
                    w = widths[mode] + (widths[mode] // 5 if ir & 0x10 else 0)
                    for i in range(w):
                        scr.add((addr & 0xF000) | ((addr + i) & 0x0FFF))
                    addr = (addr & 0xF000) | ((addr + w) & 0x0FFF)
    starts = sorted(set(int(m.group(1), 16) for run, p, f, l, c, sig in s.dls if p == 1
                        for m in [re.search(r'41:([0-9A-F]{4})', sig)] if m))
    print('display lists (JVB targets): %s' % ' '.join(h(x) for x in starts))
    print('screen memory fetched: %s' % ' '.join(h(a) if a == b2 else '%s-%s' % (h(a), h(b2)) for a, b2 in ranges(scr)))
    chb = sorted(set(v for (p, rw, reg, v), n in s.hwval.items() if p == 1 and rw == 'w' and reg == 0xD409))
    print('character sets (CHBASE): %s' % ' '.join('%s-%s' % (h(v << 8), h((v << 8) + 0x3FF)) for v in chb))
    pmb = sorted(set(v for (p, rw, reg, v), n in s.hwval.items() if rw == 'w' and reg == 0xD407 and v))
    dma = sorted(set(v for (p, rw, reg, v), n in s.hwval.items() if p == 1 and rw == 'w' and reg == 0xD400))
    for v in pmb:
        if any(d & 0x10 for d in dma):
            print('PM memory (PMBASE $%02X, single-line): missiles %s-%s, players %s-%s' % (
                v, h((v << 8) + 0x300), h((v << 8) + 0x3FF), h((v << 8) + 0x400), h((v << 8) + 0x7FF)))
        if any(d & 0x0C and not d & 0x10 for d in dma):
            print('PM memory (PMBASE $%02X, double-line): %s-%s' % (v, h((v << 8) + 0x180), h((v << 8) + 0x3FF)))

    section('POKEY audio, decoded (game phase): AUDCTL bits and AUDC distortion/volume per channel')
    bits = {0x80: 'poly9', 0x40: 'ch1 1.79MHz', 0x20: 'ch3 1.79MHz', 0x10: 'join 2+1', 0x08: 'join 4+3',
            0x04: 'high-pass 1 by 3', 0x02: 'high-pass 2 by 4', 0x01: '15kHz'}
    vals = sorted(v for (p, rw, reg, v), n in s.hwval.items() if p == 1 and rw == 'w' and reg == 0xD208)
    print('AUDCTL values: %s' % ' '.join('$%02X' % v for v in vals))
    print('AUDCTL bits set: %s' % ', '.join(n for b, n in sorted(bits.items(), reverse=True)
                                            if any(v & b for v in vals)))
    dist = {0: 'poly5+poly17/9', 1: 'poly5', 2: 'poly5+poly4', 3: 'poly5', 4: 'poly17/9', 5: 'pure tone',
            6: 'poly4', 7: 'pure tone'}
    for ch in range(4):
        reg = 0xD201 + 2 * ch
        vs = sorted(v for (p, rw, r2, v), n in s.hwval.items() if p == 1 and rw == 'w' and r2 == reg)
        ds = sorted(set(v >> 5 for v in vs if v & 0x0F))
        print('AUDC%d: distortions %s; volume-only %s; volumes %s' % (
            ch + 1, ', '.join('%X0 %s' % (d * 2, dist[d]) for d in ds),
            'yes' if any(v & 0x10 for v in vs) else 'no',
            ','.join('%d' % x for x in sorted(set(v & 0x0F for v in vs)))))
    for reg, name in ((0xD209, 'STIMER'), (0xD20E, 'IRQEN'), (0xD20F, 'SKCTL')):
        vs = sorted(set(v for (p, rw, r2, v), n in s.hwval.items() if rw == 'w' and r2 == reg and p == 1))
        print('%s writes (game): %s' % (name, ' '.join('$%02X' % v for v in vs) or 'none'))


def check(s, surface_path):
    arch = open(os.path.join(ROOT, 'docs', 'architecture.md')).read()
    owners = set(m.group(1).strip() for m in re.finditer(r'^\| ([^|]+?) \| [^|]+ \| [^|]+ \| [^|]+ \|$',
                                                         arch, re.M))
    owners.discard('Surface')
    owners.update(('question', 'guest'))
    rows, spans = {}, []
    for ln, line in enumerate(open(surface_path), 1):
        if not line.strip() or line.startswith('#'):
            continue
        t = line.rstrip('\n').split('\t')
        if len(t) < 4:
            raise SystemExit('%s:%d: expected kind, address, name, owner[, note]' % (surface_path, ln))
        kind, addr, name, owner = t[:4]
        if owner not in owners:
            raise SystemExit('%s:%d: owner %r is not a surface of docs/architecture.md' % (surface_path, ln, owner))
        if owner == 'question' and (len(t) < 5 or not t[4].strip()):
            raise SystemExit('%s:%d: a question needs a note' % (surface_path, ln))
        lo, _, hi = addr.partition('-')
        lo = int(lo[1:], 16)
        hi = int(hi[1:], 16) if hi else lo
        for a in range(lo, hi + 1):
            rows[(kind, a)] = (name, owner)
        spans.append((ln, kind, lo, hi))
    seen = set()
    for (k, p, c, pc, a, x), n in s.pairs.items():
        if k in ('read', 'write') and 0xD000 <= a < 0xD800:
            base, name = chip_name(a, k[0])
            seen.add(('chip-' + k[0], base if base is not None else a, name))
        elif k in ('read', 'write') and pc < 0xC000 and (a < 0x80 or 0x200 <= a < 0x480):
            seen.add(('os-ram', a, os_ram_name(a)))
        elif k in ('read', 'write') and pc < 0xC000 and 0x100 <= a < 0x200:
            seen.add(('stack-operand', a, 'stack page'))
        elif k == 'read' and pc < 0xC000 and a >= 0xC000:
            seen.add(('rom-data', a & 0xFC00, 'ROM block'))
        elif k == 'xfer' and not x.startswith('int') and pc < 0xC000 <= a:
            seen.add(('os-entry', a, OS_VECTORS.get(a, '-')))
    for (p, c, pc), n in s.exec.items():
        if p == 1 and pc < 0x480:
            seen.add(('os-code', pc, os_ram_name(pc)))
    for (p, c, line, st), n in s.entries.items():
        if c == 'irq':
            for bit in range(8):
                if st & (1 << bit):
                    seen.add(('interrupt', 0x100 | (1 << bit), 'IRQ, IRQST bit %d' % bit))
        else:
            seen.add(('interrupt', st, '%s, NMIST' % c.upper()))
    if '--list' in sys.argv:
        for t in sorted(seen):
            print('%s\t%s\t%s' % (t[0], h(t[1]), t[2]))
    missing = sorted(t for t in seen if (t[0], t[1]) not in rows)
    for kind, a, name in missing:
        print('survey.py: no owner: %s %s %s' % (kind, h(a), name))
    bad = s.kind('ea-mismatch') + s.kind('rti-unmatched') + s.kind('opvar')
    if bad:
        print('survey.py: %d self-check records' % len(bad))
    seen_keys = set((t[0], t[1]) for t in seen)
    unused = [sp for sp in spans if not any((sp[1], a) in seen_keys for a in range(sp[2], sp[3] + 1))]
    for ln, kind, lo, hi in unused:
        print('survey.py: %s:%d: row not seen in the survey: %s %s' % (surface_path, ln, kind, h(lo)))
    ok = not missing and not bad and not unused
    print('survey.py: check %s: %d surface items, %d owned, %d questions' % (
        'ok' if ok else 'FAILED', len(seen), len(seen) - len(missing),
        sum(1 for sp in spans if rows[(sp[1], sp[2])][1] == 'question')))
    return 0 if ok else 1


def main():
    args = sys.argv[1:]
    if not args or args[0].startswith('-'):
        raise SystemExit(__doc__)
    s = load_all(args[0])
    if len(args) >= 3 and args[1] == '--check':
        sys.exit(check(s, args[2]))
    if len(args) != 1:
        raise SystemExit(__doc__)
    report(s)


if __name__ == '__main__':
    main()
