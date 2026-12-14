// The Atari OS's interrupt services (docs/runtime.md, "The VBI", "Input"): the NMI dispatch of a
// VBI, VBI stages 1 and 2, SETVBV, and the IRQ dispatch of a keyboard IRQ with the keyboard
// handler. They do what AltirraOS's (O7) do at $E891-$E8AB, $E71D-$E865, $E866-$E886, $E8AE,
// $E8D9-$E933 with $E948-$E950, and $FED4-$FF07, on the guest memory and the chip registers, and
// leave the registers and flags the ROM leaves. tests/os_diff.py holds them against that ROM on
// the host 6502 core (make test-os).
//
// Not modelled: SETVBV's WSYNC write and VCOUNT read. On the Atari they wait out the line before
// the VBI so that the VBI never sees half a vector; the Amiga entry masks the VBI instead
// (entries.s, os_setvbv), and the beam is the timing model's.

#include "runtime.h"

// The chip accesses: on the Amiga runtime.h's inline chipRead and chipWrite, so that each folds
// to one move of its latch or input byte (MEASURED: 19 calls of chipWrite and 18 of chipRead a
// field at about 180 and 110 A500 cycles, before); OS_SHIM, the host build of make test-os, calls
// tests/os_shim.cpp's, which log every access in order and read the test's values.
#ifdef OS_SHIM
#define CHIP_W chipWrite
#define CHIP_R chipRead
#else
#define CHIP_W chipWriteInline
#define CHIP_R chipReadInline
#endif

enum : uint16_t {
    RTCLOK = 0x0012, CRITIC = 0x0042, ATRACT = 0x004D, DRKMSK = 0x004E, COLRSH = 0x004F,
    CDTMV1 = 0x0218, CDTMV2 = 0x021A, VVBLKI = 0x0222, VVBLKD = 0x0224, CDTMA1 = 0x0226,
    SRTIMR = 0x022B, INTEMP = 0x022D, SDMCTL = 0x022F, SDLSTL = 0x0230, LPENH = 0x0234,
    LPENV = 0x0235, GPRIOR = 0x026F, PADDL0 = 0x0270, STICK0 = 0x0278, PTRIG0 = 0x027C,
    STRIG0 = 0x0284, PCOLR0 = 0x02C0, COLOR1 = 0x02C5, KEYDEL = 0x02F1, CHACT = 0x02F3,
    CHBAS = 0x02F4, CH = 0x02FC, TIMFLG = 0x0317, POKMSK = 0x0010, VKEYBD = 0x0208,
    VIMIRQ = 0x0216, CH1 = 0x02F2, SSFLAG = 0x02FF,
};
enum : uint16_t {
    TRIG0 = 0xD010, COLPM0 = 0xD012, COLPF1 = 0xD017, PRIOR = 0xD01B, CONSOL = 0xD01F,
    POT0 = 0xD200, KBCODE = 0xD209, POTGO = 0xD20B, IRQEN = 0xD20E, IRQST = 0xD20E,
    SKSTAT = 0xD20F, PORTA = 0xD300, PORTB = 0xD301, DMACTL = 0xD400, CHACTL = 0xD401,
    DLISTL = 0xD402, DLISTH = 0xD403, CHBASE = 0xD409, PENH = 0xD40C, PENV = 0xD40D,
    NMIST = 0xD40F, NMIRES = 0xD40F,
};
// The ROM's own addresses the vectors hold: SYSVBV's entry and body, XITVBV's entry and body,
// and the timeout routine SIO puts in CDTMA1.
enum : uint16_t {
    kSysvbv = 0xE45F, kSysvbvBody = 0xE71D, kXitvbv = 0xE462, kXitvbvBody = 0xE761,
    kSioTimeout = 0xEC3D, kImirq = 0xE8D9, kKeybd = 0xFED4,
};
enum : uint8_t { kN = 0x80, kV = 0x40, kD = 0x08, kI = 0x04, kZ = 0x02, kC = 0x01 };

enum Tick : uint8_t { kIdle, kCounting, kExpired };

// A countdown timer's tick ($E743 for timer 1, $E84E for timers 2-5): a word at `at` that
// stops at zero. Idle when it is already zero; expired when this tick makes it zero.
// Inline: five a VBI, most of them idle.
static inline __attribute__((always_inline)) Tick tick(uint16_t at)
{
    uint8_t lo = guestRead(at);
    uint8_t hi = guestRead((uint16_t)(at + 1));
    if ((lo | hi) == 0)
        return kIdle;
    if (lo == 0)
        guestWrite((uint16_t)(at + 1), (uint8_t)(hi - 1));
    lo = (uint8_t)(lo - 1);
    guestWrite(at, lo);
    if (lo != 0)
        return kCounting;
    return guestRead((uint16_t)(at + 1)) == 0 ? kExpired : kCounting;
}

// A joystick port's nibbles ($E82F): the stick into STICK0 + y and STICK0 + y + 1, and the paddle
// triggers (the direction bits 2 and 3 of each stick) rotated into PTRIG0 + x, which stage 2
// has just cleared: each becomes its bit. Plain stores: osVbi marks the controllers' granules.
static inline void sticks(uint8_t* g, uint8_t v, uint16_t x, uint16_t y)
{
    g[STICK0 + y] = (uint8_t)(v & 0x0F);
    g[PTRIG0 + x] = (uint8_t)(v >> 2 & 1);
    g[PTRIG0 + x + 1] = (uint8_t)(v >> 3 & 1);
    g[PTRIG0 + x + 2] = (uint8_t)(v >> 6 & 1);
    g[PTRIG0 + x + 3] = (uint8_t)(v >> 7);
    g[STICK0 + y + 1] = (uint8_t)(v >> 4);
}

void osVbi(const OsRegs& in, VbiResult& out)
{
    out.handler = 0;
    out.stop = 0;
    out.regs = in;

    // The NMI dispatch ($E891): NMIST says which NMI. Only the VBI is delivered here.
    uint8_t st = CHIP_R(NMIST);
    if (st & 0x80) {
        out.stop = "the VBI service: NMIST says DLI";
        return;
    }
    if (st & 0x20) {
        out.stop = "the VBI service: NMIST says RESET";
        return;
    }
    CHIP_W(NMIRES, in.y);
    uint16_t vbi = guestRead16(VVBLKI);
    if (vbi != kSysvbv && vbi != kSysvbvBody) {
        out.stop = "the VBI service: VVBLKI is not the OS's SYSVBV";
        return;
    }

    // Stage 1 ($E71D): the clock, the attract mode's colour mask, timer 1.
    uint8_t t = (uint8_t)(guestRead(RTCLOK + 2) + 1);
    guestWrite(RTCLOK + 2, t);
    if (t == 0) {
        guestWrite(ATRACT, (uint8_t)(guestRead(ATRACT) + 1));
        t = (uint8_t)(guestRead(RTCLOK + 1) + 1);
        guestWrite(RTCLOK + 1, t);
        if (t == 0)
            guestWrite(RTCLOK, (uint8_t)(guestRead(RTCLOK) + 1));
    }
    uint8_t mask = 0xFE, shift = 0;
    if (guestRead(ATRACT) & 0x80) {
        guestWrite(ATRACT, 0xFE);
        mask = 0xF6;
        shift = guestRead(RTCLOK + 1);
    }
    guestWrite(DRKMSK, mask);
    guestWrite(COLRSH, shift);
    CHIP_W(COLPF1, (uint8_t)((shift ^ guestRead(COLOR1)) & mask));
    if (tick(CDTMV1) == kExpired) {
        if (guestRead16(CDTMA1) != kSioTimeout) {
            out.stop = "the VBI service: CDTMA1 is not SIO's timeout";
            return;
        }
        guestWrite(TIMFLG, 0);
    }
    // XITVBV when the interrupted code is critical: CRITIC, or I set in the interrupt's frame.
    if (guestRead(CRITIC) || (in.p & kI))
        return;

    // Stage 2 ($E772): CLI, the shadows into the chips.
    CHIP_W(DLISTH, guestRead(SDLSTL + 1));
    CHIP_W(DLISTL, guestRead(SDLSTL));
    CHIP_W(DMACTL, guestRead(SDMCTL));
    CHIP_W(CHBASE, guestRead(CHBAS));
    CHIP_W(CHACTL, guestRead(CHACT));
    CHIP_W(PRIOR, guestRead(GPRIOR));
    CHIP_W(CONSOL, 0x08);
    for (int k = 8; k >= 0; k--)
        CHIP_W((uint16_t)(COLPM0 + k),
                  (uint8_t)((guestRead((uint16_t)(PCOLR0 + k)) ^ guestRead(COLRSH)) &
                            guestRead(DRKMSK)));
    // Timer 2 calls CDTMA2; timers 3-5 keep their flags: $FF while counting, 0 when expired.
    if (tick(CDTMV2) == kExpired) {
        out.stop = "the VBI service: timer 2 expired (CDTMA2)";
        return;
    }
    for (uint16_t k = 9; k >= 5; k -= 2) {
        Tick r = tick((uint16_t)(0x0217 + k));
        if (r != kIdle)
            guestWrite((uint16_t)(0x0225 + k), r == kExpired ? 0x00 : 0xFF);
    }
    // The keyboard's auto-repeat while a key is held (SKSTAT bit 2 clear), else KEYDEL.
    if (!(CHIP_R(SKSTAT) & 0x04)) {
        uint8_t s = (uint8_t)(guestRead(SRTIMR) - 1);
        guestWrite(SRTIMR, s);
        if (s == 0) {
            guestWrite(CH, CHIP_R(KBCODE));
            guestWrite(SRTIMR, 0x06);
        }
    } else {
        uint8_t d = guestRead(KEYDEL);
        if (d)
            guestWrite(KEYDEL, (uint8_t)(d - 1));
        guestWrite(SRTIMR, 0x00);
    }
    // The controllers' shadows, PADDL0 to STRIG3 ($0270-$0287): plain stores, and their three
    // granules marked once (T9), as each store's guestWrite would.
    uint8_t* g = rt_guest;
    for (int k = 7; k >= 0; k--)
        g[PADDL0 + k] = CHIP_R((uint16_t)(POT0 + k));
    for (int k = 3; k >= 0; k--)
        g[STRIG0 + k] = CHIP_R((uint16_t)(TRIG0 + k));
    sticks(g, CHIP_R(PORTA), 0, 0);
    sticks(g, CHIP_R(PORTB), 4, 2);
    CHIP_W(POTGO, 0);
    rt_dirty[PADDL0 >> 3] = rt_dirty[(PADDL0 >> 3) + 1] = rt_dirty[(PADDL0 >> 3) + 2] = 0xFF;
    static_assert((PADDL0 & 7) == 0 && STRIG0 + 3 == PADDL0 + 23, "three granules");
    guestWrite(LPENH, CHIP_R(PENH));
    uint8_t a = CHIP_R(PENV);
    guestWrite(LPENV, a);

    // JMP (VVBLKD): XITVBV, or the deferred VBI. The handler starts with A = LPENV, X = 4,
    // Y = 2, N and Z from A, V from NMIST bit 6, the interrupted D, I clear (the CLI) and C
    // clear: the last ROL before the jump ($E84A) rotates a byte stage 2 cleared at $E7F5.
    uint16_t d = guestRead16(VVBLKD);
    if (d == kXitvbv || d == kXitvbvBody)
        return;
    if (d >= 0xC000) {
        out.stop = "the VBI service: VVBLKD is in ROM but is not XITVBV";
        return;
    }
    out.handler = d;
    out.regs.a = a;
    out.regs.x = 4;
    out.regs.y = 2;
    out.regs.p = (uint8_t)((a & kN) | (a ? 0 : kZ) | (st & kV) | (in.p & kD) | 0x20);
}

void osSetvbv(OsRegs& r)
{
    if (r.a < 1 || r.a > 7)
        rt_stop_service("SETVBV: a vector number other than 1-7");
    uint16_t at = (uint16_t)(0x0216 + 2 * r.a);
    guestWrite(INTEMP, r.y);
    guestWrite((uint16_t)(at + 1), r.x);
    guestWrite(at, r.y);
    // ASL A's carry (A < 8) and TXA's N and Z, through the PHP and PLP.
    r.p = (uint8_t)((r.p & ~(kN | kZ | kC)) | (r.x & kN) | (r.x ? 0 : kZ));
    uint8_t y = (uint8_t)(2 * r.a);
    r.a = r.y;
    r.x = 0x7C;
    r.y = y;
}

const char* osKeyboardIrq()
{
    // The IRQ vector ($E8AE) jumps through VIMIRQ.
    if (guestRead16(VIMIRQ) != kImirq)
        return "the keyboard IRQ: VIMIRQ is not the OS's";
    // The dispatch ($E8D9) tests IRQST's sources in this order; a bit clear is a request. Of
    // them only the keyboard's is delivered here.
    if (!(CHIP_R(IRQST) & 0x20))
        return "the keyboard IRQ: the serial input IRQ is pending";
    if (!(CHIP_R(IRQST) & 0x10))
        return "the keyboard IRQ: the serial output needed IRQ is pending";
    if ((guestRead(POKMSK) & 0x08) && !(CHIP_R(IRQST) & 0x08))
        return "the keyboard IRQ: the serial output complete IRQ is pending";
    uint8_t st = CHIP_R(IRQST);
    if (!(st & 0x01))
        return "the keyboard IRQ: the timer 1 IRQ is pending";
    if (!(st & 0x02))
        return "the keyboard IRQ: the timer 2 IRQ is pending";
    if (!(st & 0x04))
        return "the keyboard IRQ: the timer 4 IRQ is pending";
    st = CHIP_R(IRQST);
    if (st & 0x40)
        return (st & 0x80) ? "the keyboard IRQ: no POKEY IRQ source is pending"
                           : "the keyboard IRQ: the BREAK IRQ is pending";
    // $E92C: the request acknowledged, IRQEN with bit 6 clear and then POKMSK again.
    CHIP_W(IRQEN, 0xBF);
    CHIP_W(IRQEN, guestRead(POKMSK));
    if (guestRead16(VKEYBD) != kKeybd)
        return "the keyboard IRQ: VKEYBD is not the OS's";
    // The keyboard handler ($FED4): the repeat delay, then the key unless it is the last one
    // again within KEYDEL's debounce; CONTROL-1 ($9F) toggles SSFLAG instead of reaching CH.
    guestWrite(SRTIMR, 0x30);
    uint8_t a = CHIP_R(KBCODE);
    if (a == guestRead(CH1) && guestRead(KEYDEL))
        return 0;
    if (a == 0x9F) {
        guestWrite(SSFLAG, (uint8_t)~guestRead(SSFLAG));
    } else {
        guestWrite(CH, a);
        guestWrite(CH1, a);
        guestWrite(ATRACT, 0x00);
    }
    guestWrite(KEYDEL, 0x03);
    return 0;
}
