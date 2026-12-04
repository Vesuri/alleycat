"""The Atari chip registers and their runtime entries (docs/translator-design.md T8).

An absolute access to the chip page lowers to the register's entry, named by the chip and the
register (`gtia_w_hposp0`, `pokey_r_random`): read and write are named separately, since most
registers read back something other than what was written. GTIA decodes every 32 bytes of
$D000-$D0FF, POKEY and ANTIC every 16, PIA every 4 (the survey's decoding, tools/survey.py).
Any other chip-page address, and a direction a register does not have, fails generation.

Entry contract (the runtime, src/runtime/): a write takes the value in d7.b, a read returns it
in d7.b; an indexed or pointer access takes the guest address in d6.w. Every entry keeps the
registers other than d6, d7, a0 and a1; the CCR and X are not kept. A DLI's timed entry
(`<entry>_t`, DLI_TIMED) takes the same and in d6.w the cycles its block counts after the
instruction (rt_chip_wx_t: in d6's upper word), for the presenter (translator/clock.py, T16).
"""

from __future__ import annotations

CHIP_PAGE = (0xD000, 0xD7FF)
ROM = ((0xC000, 0xCFFF), (0xD800, 0xFFFF))

# canonical register -> (write name, read name); '-' where the direction does not exist
NAMES = {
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
CHIP = {0xD0: ('gtia', 0x1F), 0xD2: ('pokey', 0x0F), 0xD3: ('pia', 0x03), 0xD4: ('antic', 0x0F)}

# entries of the indexed and pointer paths
INDEXED_R, INDEXED_W = "rt_chip_rx", "rt_chip_wx"
POINTER_R, POINTER_W = "rt_ind_r8", "rt_ind_w8"

# a DLI's stores the presenter places (src/runtime/present.cpp, presentTimeDli): HPOS, SIZE, the
# colours, PRIOR, GRACTL, and ANTIC's display registers and WSYNC; those it does not (POKEY's
# sound, which the sound model takes as it comes)
DLI_TIMED = ("gtia_w_hposp0", "gtia_w_hposp1", "gtia_w_hposp2", "gtia_w_hposp3",
             "gtia_w_hposm0", "gtia_w_hposm1", "gtia_w_hposm2", "gtia_w_hposm3",
             "gtia_w_sizep0", "gtia_w_sizep1", "gtia_w_sizep2", "gtia_w_sizep3", "gtia_w_sizem",
             "gtia_w_colpm0", "gtia_w_colpm1", "gtia_w_colpm2", "gtia_w_colpm3",
             "gtia_w_colpf0", "gtia_w_colpf1", "gtia_w_colpf2", "gtia_w_colpf3", "gtia_w_colbk",
             "gtia_w_prior", "gtia_w_gractl", "antic_w_dmactl", "antic_w_chactl",
             "antic_w_hscrol", "antic_w_vscrol", "antic_w_pmbase", "antic_w_chbase",
             "antic_w_wsync")
DLI_UNTIMED = ("pokey_w_audf1", "pokey_w_audc1", "pokey_w_audf2", "pokey_w_audc2",
               "pokey_w_audf3", "pokey_w_audc3", "pokey_w_audf4", "pokey_w_audc4",
               "pokey_w_audctl")
# POKEY's sound registers a cacheable DLI handler may store to by constant address (T17 point 5):
# each entry moves the byte into the runtime's latch at its index (src/runtime/entries.s, LATCH),
# where a replay makes the store; RANDOM, the read whose value may reach them
DLI_SOUND = {"pokey_w_audf1": 0x20, "pokey_w_audc1": 0x21, "pokey_w_audf2": 0x22,
             "pokey_w_audc2": 0x23, "pokey_w_audf3": 0x24, "pokey_w_audc3": 0x25,
             "pokey_w_audf4": 0x26, "pokey_w_audc4": 0x27}
RANDOM = "pokey_r_random"
TIMED_SUFFIX = "_t"

# registers whose entry only moves one byte: a constant-address access at the register's own
# address, outside DLI code, lowers to that move instead (T8, "Inline registers"). The entry ->
# the runtime's byte (src/runtime/entries.s, src/runtime/chips.cpp)
INLINE = {"gtia_w_consol": "rt_latch_consol", "gtia_r_consol": "rt_in_consol"}
INDEXED_WT = "rt_chip_wx_t"


def timed(name: str) -> str:
    """A DLI's entry for a write the presenter places (translator/clock.py, T16)."""
    return name + TIMED_SUFFIX


def untimed(name: str) -> str:
    """The entry a timed one wraps."""
    return name[:-len(TIMED_SUFFIX)] if name.endswith(TIMED_SUFFIX) else name


class ChipError(Exception):
    pass


def in_chips(a: int) -> bool:
    return CHIP_PAGE[0] <= a <= CHIP_PAGE[1]


def in_rom(a: int) -> bool:
    return any(lo <= a <= hi for lo, hi in ROM)


def meets(lo: int, hi: int, ranges) -> bool:
    return any(lo <= b and a <= hi for a, b in ranges)


def entry(addr: int, rw: str) -> str:
    """The runtime entry of a constant chip-page access ('r' or 'w')."""
    c = CHIP.get(addr >> 8)
    if c is None:
        raise ChipError(f"${addr:04X} is no chip register (T8)")
    chip, m = c
    base = (addr & 0xFF00) | (addr & m)
    name = NAMES[base][0 if rw == 'w' else 1]
    if name == '-':
        raise ChipError(f"${addr:04X} ({chip}) has no {'write' if rw == 'w' else 'read'} "
                        f"register (T8)")
    return f"{chip}_{rw}_{name.lower()}"


def inline(addr: int, rw: str) -> str | None:
    """The runtime byte an access lowers to instead of its entry (INLINE), or None."""
    c = CHIP.get(addr >> 8)
    if c is None or addr != (addr & 0xFF00) | (addr & c[1]):
        return None
    try:
        return INLINE.get(entry(addr, rw))
    except ChipError:
        return None


def inline_at() -> dict[str, int]:
    """Each INLINE symbol's register address (the host harnesses put the symbol there)."""
    out = {}
    for base in NAMES:
        for rw in "wr":
            sym = inline(base, rw)
            if sym:
                out[sym] = base
    return out


def all_entries() -> list[str]:
    out = set()
    for base, (w, r) in NAMES.items():
        chip = CHIP[base >> 8][0]
        for rw, n in (('w', w), ('r', r)):
            if n != '-':
                out.add(f"{chip}_{rw}_{n.lower()}")
    out.update(timed(n) for n in DLI_TIMED)
    return sorted(out)
