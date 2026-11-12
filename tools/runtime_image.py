#!/usr/bin/env python3
"""Prove the runtime image: rebuild the game's RAM at its entry from the ATR alone, then
compare it with the reference dumps (docs/runtime-image.md).

Usage: tools/runtime_image.py ATR REFDIR [--sabotage NAME]

REFDIR holds refrun dumps of the states boot-loader, mover and game-entry
(reference/states.txt). The model starts from the boot-loader RAM (the OS has cold-started and
loaded the three boot sectors to $0700) and applies, independently of atari800:

  stage 1  the boot loader at $0706-$087F: its binary-load parse, its byte count, its sector
           reads through SIO (DCB, sector data, DSTATS), its variables and its exit;
           compared with the mover dump (the first execution of $0400);
  stage 2  the RUNAD routine at $0400: the page move, the low-memory stores and its registers;
           compared with the game-entry dump (the first execution of $932D).

Every differing byte must lie in a named range of OS_RANGES and have been last written by OS
ROM code or an interrupt entry push (the dump's writer.bin); otherwise the check fails.
--sabotage applies one deliberate model error, so the check's control fails.
"""
import hashlib
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

WRITER_NMI, WRITER_IRQ, WRITER_EMULATOR, WRITER_NONE = 0x1FFFA, 0x1FFFE, 0x20000, 0xFFFFFFFF

# RAM the OS writes while the loader and the mover run, each with its reason. A difference is
# accepted only inside one of these and only if the OS (ROM code or an interrupt push) wrote it.
OS_RANGES = [
    (0x0013, 0x0014, 'RTCLOK+1, +2: the frame counter the VBI advances'),
    (0x0031, 0x0035, 'CHKSUM, BUFRLO/HI, BFENLO/HI: SIO\'s checksum and buffer pointers'),
    (0x004D, 0x004D, 'ATRACT: the attract-mode counter the VBI advances'),
    (0x0100, 0x01FB, 'the stack at and below S ($FB at $0706, $0400 and $932D): the frames '
                     'of SIO\'s calls and of the VBI and serial interrupts'),
    (0x0218, 0x0219, 'CDTMV1: SIO\'s timeout, set by SIO and counted down by the VBI'),
    (0x023C, 0x023D, 'CAUX1-2: the sector number in SIO\'s command frame'),
    (0x0318, 0x0318, 'STACKP: the stack pointer SIO saves'),
]


# The controls: each makes the model wrong in one place, and the check must then fail.
# no-push leaves out the loader's return addresses: they lie in the named stack range, so it
# fails only because their writer is guest code.
SABOTAGES = ('count+1', 'sector-off-by-one', 'no-move', 'no-push')


class Stop(Exception):
    """A named loud stop: the model met something it does not implement."""


def manifest_hash(name):
    for line in (ROOT / 'manifest/originals.sha256').read_text().splitlines():
        if line.strip() and not line.startswith('#'):
            digest, n = line.split('  ', 1)
            if n == name:
                return digest
    raise Stop(f'{name} is not in manifest/originals.sha256')


def read_dump(refdir, state):
    d = Path(refdir) / state
    ram = bytearray((d / 'ram.bin').read_bytes())
    raw = (d / 'writer.bin').read_bytes()
    writer = struct.unpack(f'<{len(raw) // 4}I', raw)
    cpu = {}
    for line in (d / 'cpu.txt').read_text().splitlines():
        k, v = line.split()
        cpu[k] = int(v.lstrip('$'), 16)
    if len(ram) != 0x10000 or len(writer) != 0x10000:
        raise Stop(f'{d}: ram.bin or writer.bin is not 64 KB of addresses')
    return ram, writer, cpu


class Loader:
    """The boot loader at $0706: a k-file reader of an Atari DOS binary-load stream.

    Variables (guest addresses): $0709-$070B the bytes left (24-bit), $0876 the SIO error flag,
    $0877-$0878 the last sector read, $0879 the index into the sector buffer at $0880
    (negative: read the next sector), $087A the end-of-stream flag. The loader reads sector
    $0877+1 through SIOV with the DCB at $0300.
    """

    def __init__(self, mem, sectors, sabotage, s):
        self.m = mem
        self.s = s                               # S at $0706; the OS called it with JSR
        self.sectors = sectors
        self.sabotage = sabotage
        self.a = self.x = self.y = 0
        self.runs = {}                           # guest address: times the model passes it

    def at(self, addr):
        self.runs[addr] = self.runs.get(addr, 0) + 1

    def w(self, addr, value):
        self.m[addr & 0xFFFF] = value & 0xFF

    def jsr(self, site):
        """A JSR at SITE pushes SITE+2; the matching RTS pops it."""
        ret = site + 2
        if self.sabotage == 'no-push':
            self.s = (self.s - 2) & 0xFF
            return
        self.w(0x0100 + self.s, ret >> 8)
        self.w(0x0100 + ((self.s - 1) & 0xFF), ret)
        self.s = (self.s - 2) & 0xFF

    def rts(self):
        self.s = (self.s + 2) & 0xFF

    def call(self, site, routine, *args):
        self.jsr(site)
        result = routine(*args)
        self.rts()
        return result

    def count(self):
        return self.m[0x0709] | self.m[0x070A] << 8 | self.m[0x070B] << 16

    def get_byte(self):
        """$07EB: the next stream byte in A (and X), carry clear; carry set at the end."""
        self.at(0x07EB)
        if self.count() == 0:
            self.at(0x086F)
            self.y = 1
            self.w(0x087A, 1)
            self.a = 0
            return None
        if self.m[0x0879] & 0x80:
            self.at(0x0803)
            sector = (self.m[0x0877] | self.m[0x0878] << 8) + 1
            self.w(0x0877, sector)
            self.w(0x0878, sector >> 8)
            # the DCB: D1:, read, 128 bytes to $0880, timeout $1F, the sector in DAUX
            for addr, value in ((0x0300, 0x31), (0x0301, 0x01), (0x0302, 0x52),
                                (0x0303, 0x40), (0x0304, 0x80), (0x0305, 0x08),
                                (0x0306, 0x1F), (0x0308, 0x80), (0x0309, 0x00),
                                (0x030A, sector), (0x030B, sector >> 8)):
                self.w(addr, value)
            self.call(0x083C, self.sio_read, sector)   # JSR SIOV
            if self.m[0x0303] >= 2:
                raise Stop(f'SIO error {self.m[0x0303]:#04x} reading sector {sector}')
            self.y = 0
            self.w(0x0879, 0)
        self.y = self.m[0x0879]
        self.x = self.a = self.m[0x0880 + self.y]
        n = self.count() - 1
        self.w(0x0709, n)
        self.w(0x070A, n >> 8)
        self.w(0x070B, n >> 16)
        self.w(0x0879, self.m[0x0879] + 1)
        return self.a

    def sio_read(self, sector):
        """SIOV's contract for a disk read: the sector's 128 bytes into DBUF, DSTATS $01."""
        if not 1 <= sector <= len(self.sectors):
            raise Stop(f'the loader reads sector {sector}, past the disk')
        data = self.sectors[sector - 1]
        if self.sabotage == 'sector-off-by-one':
            data = self.sectors[sector]
        self.m[0x0880:0x0900] = data
        self.w(0x0303, 0x01)

    def byte(self, site):
        """JSR $07EB from SITE; A is the byte, or 0 at the end of the stream."""
        self.call(site, self.get_byte)
        return self.a

    def header(self):
        """$07AE: an optional $FFFF, then start ($80-$81) and end ($82-$83)."""
        self.w(0x80, self.byte(0x07AE))
        self.w(0x81, self.byte(0x07B3))
        if self.m[0x80] == 0xFF and self.m[0x81] == 0xFF:
            self.first_header()
        else:
            self.w(0x82, self.byte(0x07CE))
            self.w(0x83, self.byte(0x07D3))

    def first_header(self):
        """$07C4: start ($80-$81) and end ($82-$83), no $FFFF prefix."""
        self.at(0x07C4)
        self.w(0x80, self.byte(0x07C4))
        self.w(0x81, self.byte(0x07C9))
        self.w(0x82, self.byte(0x07CE))
        self.w(0x83, self.byte(0x07D3))

    def ffff(self):
        """$07D9: carry clear if the next two bytes are $FFFF."""
        return self.byte(0x07D9) == 0xFF and not self.m[0x087A] and \
            self.byte(0x07E0) == 0xFF and not self.m[0x087A]

    def run(self):
        self.y = 0
        screen = self.m[0x58] | self.m[0x59] << 8
        self.w(screen, 0x6B)                     # $0714: a mark on the screen (SAVMSC)
        if not self.call(0x071A, self.ffff):
            raise Stop('the stream does not start with $FFFF')
        self.call(0x071F, self.first_header)
        if self.m[0x087A] or self.m[0x0876]:
            raise Stop('the stream ends inside the first header')
        self.w(0x02E0, self.m[0x80])             # RUNAD defaults to the first segment
        self.w(0x02E1, self.m[0x81])
        self.w(0x02E2, 0)
        self.w(0x02E3, 0)
        segments = 0
        while True:
            start, end = self.m[0x80] | self.m[0x81] << 8, self.m[0x82] | self.m[0x83] << 8
            while True:                          # $073C: one segment
                b = self.call(0x073C, self.get_byte)
                if b is None:
                    raise Stop(f'the stream ends inside segment ${start:04X}-${end:04X}')
                self.w(self.m[0x80] | self.m[0x81] << 8, b)
                if self.m[0x80] == self.m[0x82] and self.m[0x81] == self.m[0x83]:
                    break
                ptr = (self.m[0x80] | self.m[0x81] << 8) + 1
                self.w(0x80, ptr)
                self.w(0x81, ptr >> 8)
            segments += 1
            self.at(0x075E)
            self.w(0x0770, self.m[0x02E2])       # $075E: INITAD into the JSR operand
            if self.m[0x02E2] | self.m[0x02E3]:
                raise Stop(f'segment {segments} sets INITAD ${self.m[0x02E3]:02X}'
                           f'{self.m[0x02E2]:02X}: the model does not run guest init code')
            self.w(0x02E2, 0)
            self.w(0x02E3, 0)
            self.call(0x077F, self.header)
            if self.m[0x087A]:
                break
        self.at(0x078A)
        for addr in (0x80, 0x81, 0x82, 0x83):    # $078A: the exit
            self.w(addr, 0)
        self.a = self.m[0x02E0]
        self.w(0x0A, self.a)                     # DOSVEC and DOSINI := RUNAD
        self.w(0x0C, self.a)
        self.a = self.m[0x02E1]
        self.w(0x0B, self.a)
        self.w(0x0D, self.a)
        self.w(0x09, 1)                          # BOOT?: disk boot done
        self.a = 0
        self.w(0x0244, 0)                        # COLDST: a RESET is a warm start
        return segments, self.m[0x02E0] | self.m[0x02E1] << 8


def mover(m, sabotage):
    """$0400: move pages $1F-$A3 down to $1B-$9F, set up low memory, enter $932D."""
    src, dst = 0x1F00, 0x1B00
    moved = 0
    while dst < 0xA000 and sabotage != 'no-move':  # byte by byte, ascending, as $0410 does
        moved += m[dst] != m[src]
        m[dst] = m[src]
        src += 1
        dst += 1
    m[0x80], m[0x81], m[0x82], m[0x83] = 0x00, 0xA0, 0x00, 0xA4
    m[0x54] = 0x60                               # ROWCRS
    for addr in range(0x0300, 0x0380):           # STA $0280,X for X = $80-$FF, A = $80
        m[addr] = 0x80
    m[0x022F] = 0x3E                             # SDMCTL
    m[0x0207] = 0xE0                             # VTIMR1 high
    return {'A': 0xE0, 'X': 0x00, 'Y': 0x00, 'PC': 0x932D}, moved


# Loader sites whose execution counts the model predicts: the stream-byte reads, the sector
# reads, the end-of-stream returns, the segment ends, the headers without $FFFF, the exit, and
# the paths the model refuses (the failure loop, the INITAD call, the SIO error).
COUNTED = (0x07EB, 0x0803, 0x086F, 0x075E, 0x07C4, 0x078A, 0x070D, 0x076F, 0x0868)


def check_counts(loader, coverage):
    bad = 0
    for addr in COUNTED:
        want, got = loader.runs.get(addr, 0), coverage[addr]
        if want != got:
            bad += 1
            print(f'stage 1: UNEXPLAINED ${addr:04X} runs {got} times, the model {want}')
    print(f'stage 1: execution counts at {len(COUNTED)} loader sites '
          f'{"equal" if not bad else "differ from"} coverage.bin: '
          + ' '.join(f'${a:04X}={coverage[a]}' for a in COUNTED))
    return bad


def os_writer(w):
    return w >= 0xD800 and w <= 0xFFFF or w in (WRITER_NMI, WRITER_IRQ)


def fmt_writer(w):
    return {WRITER_NMI: 'NMI push', WRITER_IRQ: 'IRQ push', WRITER_EMULATOR: 'emulator',
            WRITER_NONE: 'never'}.get(w, f'${w:04X}')


def compare(stage, model, ram, writer, regs, cpu):
    """Print the differences; return the number not accounted for by OS_RANGES."""
    bad = 0
    named = {}
    for addr in range(0x0000, 0xC000):           # the 48 KB of RAM
        if model[addr] == ram[addr]:
            continue
        rng = next((r for r in OS_RANGES if r[0] <= addr <= r[1]), None)
        if rng and os_writer(writer[addr]):
            named.setdefault(rng, []).append(addr)
            continue
        bad += 1
        if bad <= 40:
            print(f'{stage}: UNEXPLAINED ${addr:04X} model ${model[addr]:02X} reference '
                  f'${ram[addr]:02X} writer {fmt_writer(writer[addr])}'
                  f'{"" if rng else " (in no named range)"}')
    for reg, value in regs.items():
        if cpu[reg] != value:
            bad += 1
            print(f'{stage}: UNEXPLAINED {reg} model ${value:02X} reference ${cpu[reg]:02X}')
    for (lo, hi, why), addrs in sorted(named.items()):
        writers = sorted({fmt_writer(writer[a]) for a in addrs})
        where = ' '.join(f'${a:04X}' for a in addrs[:8]) + (' ...' if len(addrs) > 8 else '')
        print(f'{stage}: os ${lo:04X}-${hi:04X} ({why}): {len(addrs)} differ ({where}), '
              f'written by {" ".join(writers[:6])}{" ..." if len(writers) > 6 else ""}')
    if bad > 40:
        print(f'{stage}: ... {bad - 40} more')
    return bad


def main(argv):
    args = argv[1:]
    sabotage = None
    if '--sabotage' in args:
        i = args.index('--sabotage')
        sabotage = args[i + 1] if i + 1 < len(args) else None
        del args[i:i + 2]
        if sabotage not in SABOTAGES:
            print(f'runtime_image: --sabotage takes one of {", ".join(SABOTAGES)}', file=sys.stderr)
            return 3
    if len(args) != 2:
        print(__doc__, file=sys.stderr)
        return 3
    atr, refdir = Path(args[0]), Path(args[1])
    data = atr.read_bytes()
    if hashlib.sha256(data).hexdigest() != manifest_hash(atr.name):
        print(f'runtime_image: {atr} does not match manifest/originals.sha256', file=sys.stderr)
        return 1
    body = data[16:]
    sectors = [body[i:i + 128] for i in range(0, len(body), 128)]
    flags, nboot, load, init = struct.unpack_from('<BBHH', body, 0)

    try:
        base, _, cpu0 = read_dump(refdir, 'boot-loader')
        ram1, writer1, cpu1 = read_dump(refdir, 'mover')
        ram2, writer2, cpu2 = read_dump(refdir, 'game-entry')

        # the OS's boot: the boot sectors at the boot record's load address, entered at +6
        boot = b''.join(sectors[:nboot])
        if base[load:load + len(boot)] != boot:
            raise Stop(f'the boot-loader RAM at ${load:04X} is not the {nboot} boot sectors')
        print(f'boot: {nboot} boot sectors at ${load:04X}-${load + len(boot) - 1:04X} '
              f'equal the ATR; init ${init:04X}, entered at ${load + 6:04X}')

        model = bytearray(base)
        loader = Loader(model, sectors, sabotage, cpu0['S'])
        count = loader.count()
        if sabotage == 'count+1':
            model[0x0709] += 1
        segments, runad = loader.run()
        last = model[0x0877] | model[0x0878] << 8
        print(f'stage 1: the loader reads {count} stream bytes (sectors {nboot + 1}-{last}), '
              f'{segments} segments, RUNAD ${runad:04X}')
        raw = (refdir / 'coverage.bin').read_bytes()
        bad = check_counts(loader, struct.unpack(f'<{len(raw) // 4}I', raw))
        bad += compare('stage 1', model, ram1, writer1,
                      {'A': loader.a, 'X': loader.x, 'Y': loader.y, 'PC': runad}, cpu1)

        regs, moved = mover(model, sabotage)
        print(f'stage 2: the mover copies $1F00-$A3FF to $1B00-$9FFF, changing {moved} bytes')
        bad += compare('stage 2', model, ram2, writer2, regs, cpu2)
    except Stop as e:
        print(f'runtime_image: STOP {e}')
        return 1
    if bad:
        print(f'runtime_image: FAIL, {bad} differences not accounted for')
        return 1
    print('runtime_image: ok, the model equals the reference outside the named OS ranges')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
