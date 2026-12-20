// Guest time and the timing surfaces (docs/translator-design.md T16, docs/runtime.md "Pacing").
//
// Translated main code counts its 6502 cycles in a5 (translator/clock.py). Guest time is NTSC
// machine cycles, as an integer and a 16-bit fraction:
//     time = g_guest + (a5 - d6) x K
// where K is the current screen's machine cycles per counted cycle (MEASURED by
// `make feasibility --clock`, as K x 65536) and d6 the cycles the access's block counts after
// it. Each fold moves a5's count into g_guest and a5 to 0: at a wait, with the row's K, and at
// every VBI with the current K. Every function here runs with the VBI masked, since the VBI's
// fold writes g_guest (entries.s masks around the calls; paceWait unmasks only to spin).
//
// - VCOUNT: the line of the guest time in its NTSC frame (29,868 cycles of 114), halved.
// - WSYNC: guest time moves to the start of the next line; in the deferred VBI, nothing.
// - RANDOM: POKEY's 17-bit polynomial at the guest time, as atari800 reads it (the reference's
//   POKEY_poly17_lookup and its RANDOM read in pokey.c); in the deferred VBI, the time is the
//   interrupted guest time plus the real time since the delivery.
// - The waits: real time (the platform's realNow) against guest time. Guest time ahead: spin
//   until real time reaches it. Behind by more than one NTSC frame: the lag past one frame is
//   dropped (O10).
// - pace_alley's turns and pace_room's loop (translator/hle.py).

#include <stddef.h>

#include "runtime.h"

extern "C" uint8_t rt_chip_latch[0x50];

namespace {

const uint32_t kFrame = 29868;      // an NTSC frame: 262 lines of 114 machine cycles
const uint32_t kLine = 114;
const uint32_t kPoly17 = 131071;
const uint16_t kLineReciprocal = ((1u << 22) + kLine - 1) / kLine;

constexpr bool exactLineReciprocal()
{
    for (uint32_t phase = 0; phase < kFrame; phase++)
        if ((phase * kLineReciprocal >> 22) != phase / kLine)
            return false;
    return true;
}
static_assert(exactLineReciprocal(), "a word product finds the guest line throughout its frame");

uint32_t s_frameStart;

__attribute__((noinline)) uint16_t framePhasePast(uint32_t cycles, uint32_t phase)
{
    if (phase >= kFrame && phase < 2 * kFrame && cycles >= s_frameStart) {
        s_frameStart += kFrame;
        return (uint16_t)(phase - kFrame);
    }
    // The high word's residue contributes at most 65,535 * 5,800. The
    // quotient therefore fits DIVU's word even at the end of the cycle counter.
    const uint16_t highWeight = 0x10000u % kFrame;
    uint32_t reduced = mul16((uint16_t)(cycles >> 16), highWeight) + (uint16_t)cycles;
#if defined(__mc68000__)
    __asm__("divu.w %1,%0" : "+d"(reduced) : "d"((uint16_t)kFrame));
    uint16_t result = (uint16_t)(reduced >> 16);
#else
    uint16_t result = (uint16_t)(reduced % kFrame);
#endif
    s_frameStart = cycles - result;
    return result;
}

inline uint16_t framePhase(uint32_t cycles)
{
    uint32_t phase = cycles - s_frameStart;
    if (phase < kFrame && cycles >= s_frameStart)
        return (uint16_t)phase;
    return framePhasePast(cycles, phase);
}

uint16_t lineOfPhase(uint16_t phase)
{
    return (uint16_t)(mul16(phase, kLineReciprocal) >> 22);
}

// K x 65536 per pacing row, MEASURED by make feasibility --clock (docs/translator-design.md
// T16): alley, rooms, title, fishbowl; and "other", the screens without a row, until the first
// wait.
const uint32_t kKAlley = 158196, kKRoom = 142513, kKTitle = 109220, kKFishbowl = 167947,
               kKOther = 120448;
// 2^32 / K x 65536, rounded down: the limit's lag / K as a 16-bit product
const uint16_t kRAlley = 27149, kRRoom = 30137, kRTitle = 39324, kRFishbowl = 25573;

bool s_polyBuilt = false;
uint32_t s_polyEpoch;
// VBIs since the last wait: past kPaced, no pacing row runs, and guest time follows real time
const uint16_t kPaced = 4;
uint16_t s_vbisSinceWait = kPaced;
// The last wait, for the rates (T16 point 7): its row (-1 for none), real and guest time, the
// row's passes and the $66BA calls then.
int16_t s_rateRow = -1;
GuestTime s_rateReal = {0, 0}, s_rateGuest = {0, 0};
uint32_t s_ratePasses = 0, s_rate66ba = 0;

}  // namespace

// RANDOM's table (polyInit), which entries.s's pokey_r_random reads too
uint8_t rt_poly17[16385];
GuestTime g_guest = {0, 0};
uint32_t g_vbiFold = 0;
uint32_t g_k16 = kKOther;
GuestTime g_realAtDelivery = {0, 0};
PaceStats g_pace = {};
uint32_t rt_passes[kPaceRows] = {0, 0, 0, 0};
static_assert(offsetof(PaceStats, calls66ba) == 64 && offsetof(PaceStats, randoms) == 72,
              "entries.s counts calls66ba at g_pace+64 and randoms at g_pace+72");
static_assert(offsetof(GuestTime, frac) == 4, "entries.s reads g_guest's fraction at +4");

// The alley hook's frame (entries.s, rt_hle_pace_alley's turns without C): in a5's counts,
// signed, the window [lo, hi) of counts whose guest time is in VCOUNT $41's two lines, the next
// for every count from `from` to hi; c0, the first count of the NTSC frame of the count it was
// filled at; r0, the guest time at c0 past the frame's start (16.16, under K). Filled at the
// alley's K by rt_clock_alley (its turn's reads), and from guest time at a5 = 0 by a wait or
// VBI that sets guest time anew (the wait's drop or entry, an unpaced VBI) or finds the window
// passed; moved by the other waits' and VBIs' folds; dropped by WSYNC and at any other K. hi
// kNoFrame: none, every count at or past it.
const int32_t kNoFrame = -0x7FFFFFFF - 1;
AlleyFrame rt_alley_frame = {0, kNoFrame, 0, 0, 0};

static void alleyFrameDrop() { rt_alley_frame.hi = kNoFrame; }
// After a fold of a5's count at the frame's K: whether the frame's window is still ahead, and
// the frame moved into the new a5's counts.
static bool alleyFrameKept(uint32_t a5)
{
    return a5 < 0x40000000 && rt_alley_frame.hi > (int32_t)a5;
}
static void alleyFrameMove(uint32_t a5)
{
    rt_alley_frame.lo -= (int32_t)a5;
    rt_alley_frame.hi -= (int32_t)a5;
    rt_alley_frame.from -= (int32_t)a5;
    rt_alley_frame.c0 -= (int32_t)a5;
}
// The frame from guest time at a5 = 0, at the alley's K, else none (after the alley's namespace).
static void alleyFrameAtFold();

GuestTime timeScale(int32_t c, uint32_t k16)
{
    uint32_t u = (uint32_t)c;
    uint16_t ki = (uint16_t)(k16 >> 16), kf = (uint16_t)k16;
    uint16_t uh = (uint16_t)(u >> 16), ul = (uint16_t)u;
    uint32_t lo = mul16(ul, kf);
    uint32_t cycles = mul16(ul, ki) + (lo >> 16);
    if (uh) {            // most counts are below 2^16
        cycles += (mul16(uh, ki) << 16) + mul16(uh, kf);
        // The unsigned representation of a negative count adds 2^32. Only
        // the fractional coefficient contributes to that correction modulo 2^48.
        if (c < 0)
            cycles -= k16 << 16;
    }
    return {cycles, (uint16_t)lo};
}

GuestTime timeAdd(GuestTime a, GuestTime b)
{
    uint32_t f = (uint32_t)a.frac + b.frac;
    a.cyc += b.cyc + (f >> 16);
    a.frac = (uint16_t)f;
    return a;
}

// a - b in whole cycles, rounded down
static int32_t timeDiff(GuestTime a, GuestTime b)
{
    return (int32_t)(a.cyc - b.cyc) - (a.frac < b.frac ? 1 : 0);
}

// Keep signed and wide counts out of the path used between regular clock folds.
__attribute__((noinline)) static GuestTime guestAtWide(uint32_t count, uint32_t k16)
{
    return timeAdd(g_guest, timeScale((int32_t)count, k16));
}

// GCC can widen the count even after the word range check. Keep the
// multiply a native 68000 word operation.
static inline uint32_t guestWordProduct(uint32_t count, uint16_t factor)
{
#if defined(__mc68000__)
    __asm__("mulu.w %1,%0" : "+d"(count) : "dm"(factor));
    return count;
#else
    return mul16((uint16_t)count, factor);
#endif
}

__attribute__((always_inline)) static inline GuestTime guestAt(uint32_t count, uint32_t k16)
{
    if (count > 0xFFFF)
        return guestAtWide(count, k16);
    uint32_t fraction = guestWordProduct(count, (uint16_t)k16) + g_guest.frac;
    uint16_t ki = (uint16_t)(k16 >> 16);
    uint32_t whole = ki == 2 ? count + count : guestWordProduct(count, ki);
    return {g_guest.cyc + whole + (fraction >> 16), (uint16_t)fraction};
}

GuestTime guestTime(uint32_t a5, uint16_t d6)
{
    return guestAt(a5 - d6, g_k16);
}

void clockFold(uint32_t a5, uint32_t k16)
{
    g_guest = guestAt(a5, k16);
}

void clockSetPaced(bool paced) { s_vbisSinceWait = paced ? 0 : kPaced; }
bool clockPaced() { return s_vbisSinceWait < kPaced; }

uint8_t clockVcount(GuestTime t)
{
    return (uint8_t)(lineOfPhase(framePhase(t.cyc)) >> 1);
}

void polyInit()
{
    // atari800's POKEY_Initialise: 8 steps of the 17-bit LFSR per byte
    uint32_t reg = 0x1FFFF;
    for (int i = 0; i < 16385; i++) {
        reg = ((((reg >> 5) ^ reg) & 0xFF) << 9) + (reg >> 8);
        rt_poly17[i] = (uint8_t)(reg >> 1);
    }
    s_polyBuilt = true;
}

uint8_t clockRandom(GuestTime t)
{
    if (!(rt_chip_latch[0x2F] & 0x03))     // SKCTL: POKEY held in reset
        return 0xFF;
    if (!s_polyBuilt)
        polyInit();
    // Subtracting the last period's origin adds elapsed cycles to the
    // previous sample's index. A clock rebase may enter a different period.
    uint32_t i = t.cyc - s_polyEpoch;
    if (t.cyc < s_polyEpoch || i >= kPoly17) {
        i = (t.cyc & kPoly17) + (t.cyc >> 17);
        if (i >= kPoly17)
            i -= kPoly17;
        s_polyEpoch = t.cyc - i;
    }
    const uint8_t* p = rt_poly17 + (i >> 3);
    uint16_t sample = p[0] | (uint16_t)p[1] << 8;
    return (uint8_t)(sample >> (i & 7));
}

// ---- the entries (entries.s calls these with the VBI masked) ------------------------------

extern "C" uint8_t rt_clock_vcount(uint32_t a5, uint32_t d6)
{
    g_pace.vcounts++;
    if (g_inVbi)
        rt_stop_service("VCOUNT read in the deferred VBI");
    if (g_inDli)
        rt_stop_service("VCOUNT read in a DLI");
    return clockVcount(guestAt(a5 - (uint16_t)d6, g_k16));
}

// RANDOM in the deferred VBI and in a DLI (where it only feeds POKEY's sound), at the delivery's
// guest time and the real time since: main code's a5 is not theirs
static uint8_t randomHandler()
{
    uint32_t elapsed = (uint32_t)timeDiff(realNow(), g_realAtDelivery);
    GuestTime t = g_guest;
    t.cyc += elapsed;
    return clockRandom(t);
}

static void randomRead()
{
    g_pace.randoms++;
    if (rt_chip_latch[0x28] & 0x80)         // AUDCTL: poly9, never selected (external-surface.md)
        rt_stop_service("RANDOM read with AUDCTL's poly9 selected");
}

extern "C" uint8_t rt_clock_random(uint32_t a5, uint32_t d6)
{
    randomRead();
    if (g_inVbi || g_inDli)
        return randomHandler();
    return clockRandom(guestAt(a5 - (uint16_t)d6, g_k16));
}

// A cached DLI's replay reads RANDOM as its handler's run would now (docs/runtime.md, "The
// cache"; dlicode.h).
extern "C" uint8_t rt_dli_random()
{
    randomRead();
    return randomHandler();
}

extern "C" void rt_clock_wsync(uint32_t a5, uint32_t d6)
{
    g_pace.wsyncs++;
    // the deferred VBI's (the love screen's at $4143, before its HSCROL write): the CPU held to
    // the end of a blank line, which draws nothing; the handler's time is the delivery's plus the
    // real time since (RANDOM), not guest time, so it moves nothing
    if (g_inVbi)
        return;
    if (g_inDli)
        rt_stop_service("WSYNC written in a DLI, not by its timed entry (antic_w_wsync_t)");
    accessResolved();
    GuestTime t = guestTime(a5, (uint16_t)d6);
    GuestTime next = {t.cyc - mod16(t.cyc, kLine) + kLine, 0};
    // g_guest moves by next - t, so that the same a5 - d6 gives next
    GuestTime d = {next.cyc - t.cyc - (t.frac ? 1 : 0), (uint16_t)-t.frac};
    g_guest = timeAdd(g_guest, d);
    alleyFrameDrop();
    rt_coll_next = 0;
}

// An HPOS or SIZE write: main code's at the guest time's scanline and cycle in its NTSC frame,
// that of a5 (its block's end: at most 40 counted cycles after the write, under one scanline at
// the largest K; tools/pm_write_lag.py), with the VBI masked; the deferred VBI's into the frame's
// top (presentPmVbi). A DLI's are its steps (its timed entries, or rt_chip_wx_t after this).
extern "C" void rt_present_pm(uint32_t a5, uint32_t regval)
{
    uint8_t reg = (uint8_t)(regval >> 8), value = (uint8_t)regval;
    if (g_inDli)
        return;
    if (g_inVbi) {
        presentPmVbi(reg, value);
        return;
    }
    accessResolved();
    uint16_t f = framePhase(guestAt(a5, g_k16).cyc);
    uint16_t line = lineOfPhase(f);
    presentPmWrite(line, f - line * kLine, reg, value);
}

// A colour write by main code that changes the latch (entries.s, COLLATCH), at the guest time of
// a5 as rt_present_pm's, with the VBI masked; the interrupts' only latch.
extern "C" void rt_present_col(uint32_t a5, uint32_t regval)
{
    accessResolved();
    uint16_t f = framePhase(guestAt(a5, g_k16).cyc);
    uint16_t line = lineOfPhase(f);
    presentColWrite(line, f - line * kLine, (uint8_t)(regval >> 8), (uint8_t)regval);
}

// An AUDC write into or out of volume-only (entries.s, AUDCLATCH: the new value or the latch's
// has bit 4): main code's at the guest time of a5 (its block's end, as rt_present_pm's), with
// the VBI masked, into the sound's record (O16); a handler's only latches.
extern "C" void rt_sound_audc(uint32_t a5, uint32_t regval)
{
    if (g_inVbi || g_inDli)
        return;
    soundWrite(guestTime(a5, 0).cyc, (uint8_t)(((regval >> 8) - 0x21) >> 1), (uint8_t)regval);
}

// ---- the collision model's entries (collide.cpp; entries.s, with the VBI masked) -----------
// The scanline and cycle of guest time t in its NTSC frame.
static void frameLine(GuestTime t, int& line, int& cycle)
{
    uint16_t f = framePhase(t.cyc);
    uint16_t l = lineOfPhase(f);
    line = l;
    cycle = f - l * kLine;
}

void clockLine(uint32_t a5, uint16_t d6, int& line, int& cycle)
{
    frameLine(guestAt(a5 - d6, g_k16), line, cycle);
}

void accessLines(const AccessEntry* e, int n, AccessLine* out)
{
    uint32_t k16 = g_k16;
    for (int i = 0; i < n; i++) {
        uint16_t f = framePhase(guestAt(e[i].a5, k16).cyc);
        uint16_t l = lineOfPhase(f);
        out[i].line = (uint8_t)l;
        out[i].high = (uint8_t)(l >> 8);
        out[i].cycle = (uint8_t)(f - l * kLine);
    }
}

// The existing rounded-up next-line threshold with the alley row's normal multiplier.
struct AlleyLineCounts {
    uint8_t count[kLine];
    constexpr AlleyLineCounts() : count{} {
        const uint16_t divisor = (uint16_t)(kKAlley >> 4);
        for (unsigned cycle = 0; cycle < kLine; cycle++)
            count[cycle] = (uint8_t)(((kLine - cycle) * 4096 + divisor - 1) / divisor);
    }
};
constexpr AlleyLineCounts kAlleyLineCounts;
static_assert(kLine * 4096 <= 255u * (kKAlley >> 4) && kAlleyLineCounts.count[kLine - 1] > 0,
              "alley line thresholds fit in a byte");

// A store into PM memory ($A300-$A7FF) at a5 (its block's end, as an HPOS write's), from the
// access log (accesses.cpp) or rt_pm_store in a handler (a stop): its marks and its keep. Past
// rt_coll_next, the scanline is found again and rt_coll_next set to where guest time reaches the
// next: (114 - cycle) / K counted cycles on, rounded up.
extern "C" void rt_collide_store(uint32_t a5, uint32_t addr)
{
    if (g_inVbi || g_inDli)
        rt_stop_service("a store into PM memory in an interrupt handler (the collision model)");
    if (a5 >= rt_coll_next) {
        int line, cycle;
        uint32_t k16 = g_k16;
        frameLine(guestAt(a5, k16), line, cycle);
        collideAt(line);
        if (k16 == kKAlley)
            rt_coll_next = a5 + kAlleyLineCounts.count[cycle];
        else {
            uint16_t k = (uint16_t)(k16 >> 4);
            uint32_t n = mul16((uint16_t)(kLine - cycle), 4096);
            uint16_t c = div16(n + k - 1, k);
            rt_coll_next = a5 + (c ? c : 1);
        }
    }
    collideMark((uint16_t)addr);
    collideKeep((uint16_t)addr);
}

// A collision register read (reg $08-$0F) and HITCLR: d6 the cycles the block counts after the
// instruction, whose 4 cycles (LDA, LDX, LDY and STA absolute) start before its guest time.
extern "C" uint8_t rt_collide_read(uint32_t reg, uint32_t a5, uint32_t d6)
{
    if (g_inVbi || g_inDli)
        rt_stop_service("a collision register read in an interrupt handler");
    accessResolved();
    int line, cycle;
    frameLine(guestAt(a5 - (uint16_t)(d6 + 4), g_k16), line, cycle);
    const char* why;
    uint8_t v = collideRead((uint8_t)reg, line, cycle, why);
    if (why)
        rt_stop_service(why);
    return v;
}

extern "C" void rt_collide_clear(uint32_t a5, uint32_t d6)
{
    if (g_inVbi || g_inDli)
        rt_stop_service("HITCLR written in an interrupt handler");
    accessResolved();
    int line, cycle;
    frameLine(guestAt(a5 - (uint16_t)(d6 + 4), g_k16), line, cycle);
    collideClear(line, cycle);
}

// The VBI's fold (entries.s, rt_level3): a5's count into g_guest with the current K, and the
// real time of the delivery, for RANDOM in the deferred VBI. Where no pacing row has waited for
// kPaced VBIs (the screens without a row, whose wait loops spin on RTCLOK at the 68000's own
// speed), guest time is set to real time, as it is on the Atari.
extern "C" void rt_clock_vbi(uint32_t a5)
{
    // the frame's stores, before a5's count moves; one whose store main code has still to make
    // lands at the new frame's start, where rt_level3 sets a5 (accesses.cpp)
    if (rt_alog_end != rt_alog) {
        accessResolve(true);
        if (rt_alog_end != rt_alog)
            rt_alog[0].a5 = 0;
    }
    clockFold(a5, g_k16);
    g_vbiFold = g_guest.cyc;
    rt_coll_next = 0;
    g_realAtDelivery = realNow();
    bool paced = s_vbisSinceWait < kPaced;
    if (paced)
        s_vbisSinceWait++;
    else {
        g_guest = g_realAtDelivery;
        g_pace.unpaced++;
    }
    // a5's counts move by the count folded. Where guest time was set anew, or the window has
    // passed (which keeps the frame's counts within a frame and a turn's reach of 0), the frame
    // is made again from the new guest time.
    if (paced && alleyFrameKept(a5))
        alleyFrameMove(a5);
    else
        alleyFrameAtFold();
}

namespace {

const uint8_t kAlleyVcount = 0x41;
const uint16_t kVcountCycles = 2 * kLine;
const uint16_t kAlleyHit = kAlleyVcount * kVcountCycles;
const uint16_t kAlleyPast = kAlleyHit + kVcountCycles;
const uint16_t kAlleyTurn = 12;     // translator/hle.py's base cycles per turn
const uint32_t kAlleyStride = kAlleyTurn * kKAlley;
static_assert(0x100000000ULL % kFrame < kAlleyHit, "cycle wrap does not truncate the hit interval");
static_assert((kAlleyStride >> 16) >= 1 && (kAlleyStride >> 16) < kFrame / 255,
              "the alley stride fits the interval search");

struct AlleyOffsets {
    uint32_t fixed[256];
    constexpr AlleyOffsets() : fixed{} {
        for (unsigned j = 0; j < 256; j++)
            fixed[j] = j * kAlleyStride;
    }
};
constexpr AlleyOffsets kAlleyOffsets;

// Whole cycles advanced after j turns, including the carry from the initial fraction.
// Keep the operands narrow at the call boundary so GCC emits word multiplies.
__attribute__((noinline)) uint32_t turnOffset(uint16_t cycles, uint16_t fraction,
                                             uint16_t frac, uint16_t j)
{
    return mul16(j, cycles) + ((mul16(j, fraction) + frac) >> 16);
}

template <bool Regular>
uint32_t alleyOffset(GuestTime t, GuestTime step, uint16_t j)
{
    if constexpr (Regular)
        return (kAlleyOffsets.fixed[j] + t.frac) >> 16;
    else
        return turnOffset((uint16_t)step.cyc, step.frac, t.frac, j);
}

template <bool Regular>
uint32_t alleyTurn(GuestTime t, GuestTime step, uint16_t last)
{
    // T16: restrict the interval search to strides that fit one frame over
    // 255 advances and fit within the width of the VCOUNT interval.
    if (!Regular && (!step.cyc || step.cyc >= kFrame / 255)) {
        for (uint16_t j = 0;; j++) {
            uint8_t v = clockVcount(t);
            if (v == kAlleyVcount || j == last)
                return (uint32_t)j << 8 | v;
            t = timeAdd(t, step);
        }
    }

    uint16_t phase = framePhase(t.cyc);
    if (phase >= kAlleyHit && phase < kAlleyPast)
        return kAlleyVcount;
    uint32_t span = alleyOffset<Regular>(t, step, last);
    uint32_t end = t.cyc + span;
    uint32_t distance = phase < kAlleyHit ? kAlleyHit - phase : kFrame - phase + kAlleyHit;
    if (end < t.cyc) {
        uint32_t toWrap = 0u - t.cyc;
        if (distance >= toWrap)
            distance = toWrap + kAlleyHit;
    }
    if (distance <= span) {
        // The divisor's top 16 bits keep the quotient at the exact floor
        // or ceiling (T16). Test the turn with all 16 fractional bits.
        uint32_t remaining = (distance << 16) - t.frac;
        uint16_t stride = (uint16_t)((step.cyc << 8) | (step.frac >> 8));
        uint16_t j = div16(remaining >> 8, stride);
        if (alleyOffset<Regular>(t, step, j) < distance)
            j++;
        return (uint32_t)j << 8 | kAlleyVcount;
    }
    uint32_t endPhase = end < t.cyc ? end : phase + span;
    if (endPhase >= kFrame)
        endPhase -= kFrame;
    return (uint32_t)last << 8 | (lineOfPhase((uint16_t)endPhase) >> 1);
}

// The fast path's arithmetic (entries.s): K's whole part 2 and its fraction by MULU, VCOUNT
// from a phase by MULU and a shift, the turns to the window by MULU.
const uint16_t kAlleyFraction = 27124, kVcountReciprocal = 36793, kTwelfthReciprocal = 5462;
static_assert(kKAlley == 2 * 65536 + kAlleyFraction, "the alley's K by its parts");
constexpr bool exactFastVcount()
{
    for (uint32_t phase = 0; phase < kFrame; phase++)
        if ((phase * kVcountReciprocal >> 23) != phase / kVcountCycles)
            return false;
    return true;
}
static_assert(exactFastVcount(), "VCOUNT from the phase by one MULU");
constexpr bool exactFastTurns()
{
    for (uint32_t d = 1; d <= 255 * kAlleyTurn; d++)
        if (((d + kAlleyTurn - 1) * kTwelfthReciprocal >> 16) != (d + kAlleyTurn - 1) / kAlleyTurn)
            return false;
    return true;
}
static_assert(exactFastTurns(), "the turns to the window by one MULU");

// q counts' guest time at the alley's K, 16.16, by word products (q a word).
inline uint32_t alleyProduct(uint16_t q)
{
    return ((uint32_t)q << 17) + mul16(q, kAlleyFraction);
}

// The fewest counts whose guest time at the alley's K reaches d (16.16, under 2^31): from below
// by the reciprocal kRAlley, which is under 2^32 / K, then up to it.
uint16_t countsTo(uint32_t d)
{
    uint16_t q = (uint16_t)(mul16((uint16_t)(d >> 16), kRAlley) >> 16);
    while (alleyProduct(q) < d)
        q++;
    return q;
}

// The counts from c0 to a fixed time T past the frame's start, ceil((T - r0) / K) for r0 in
// [0, K): with T = m K + s, m and one more while r0 < s.
struct CountsTo {
    uint16_t m;
    uint32_t s;
    constexpr CountsTo(uint32_t t) : m((uint16_t)(t / kKAlley)), s(t % kKAlley) {}
    int32_t operator()(uint32_t r0) const { return m + (r0 < s ? 1 : 0); }
};
constexpr CountsTo kToHit((uint32_t)kAlleyHit << 16), kToPast((uint32_t)kAlleyPast << 16),
    kToNextHit((uint32_t)(kAlleyHit + kFrame) << 16),
    kToNextPast((uint32_t)(kAlleyPast + kFrame) << 16);

// rt_alley_frame for a read at `count` (guest time t), the alley's K: its frame, and the
// window in it or, past it, in the next. Not near the cycle counter's wrap, where frames do
// not follow one another by kFrame (framePhasePast), nor where the signed counts could wrap.
void alleyFill(int32_t count, GuestTime t)
{
    alleyFrameDrop();
    if (t.cyc > 0xFFFFFFFFu - 4 * kFrame || count < -0x40000000 || count > 0x40000000)
        return;
    uint16_t phase = framePhase(t.cyc);
    uint32_t p = ((uint32_t)phase << 16) + t.frac;      // t past the frame's start, 16.16
    uint16_t back = countsTo(p + 1) - 1;                // counts from c0 to count
    int32_t c0 = count - back;
    uint32_t r0 = p - alleyProduct(back);
    if (p < (uint32_t)kAlleyPast << 16) {
        rt_alley_frame.lo = c0 + kToHit(r0);
        rt_alley_frame.from = c0;
        rt_alley_frame.hi = c0 + kToPast(r0);
    } else {
        rt_alley_frame.lo = c0 + kToNextHit(r0);
        rt_alley_frame.from = c0 + kToPast(r0);
        rt_alley_frame.hi = c0 + kToNextPast(r0);
    }
    rt_alley_frame.c0 = c0;
    rt_alley_frame.r0 = r0;
}

}  // namespace

// out of line: the wait and the VBI call it at most once each
__attribute__((noinline)) static void alleyFrameAtFold()
{
    if (g_k16 == kKAlley)
        alleyFill(0, g_guest);
    else
        alleyFrameDrop();
}

namespace {

__attribute__((noinline)) uint32_t alleyOtherTurn(uint32_t count, uint32_t turn,
                                                 uint32_t k16, uint16_t last)
{
    return alleyTurn<false>(guestAt(count, k16), timeScale((int32_t)turn, k16), last);
}

}  // namespace

// pace_alley (translator/hle.py): the VCOUNT read at `a5 - d6`, X turns left counting this one
// (0 for 256), a turn's counted cycles. Returns the turns run in bits 8-16 and the VCOUNT
// of the turn it stops at in bits 0-7, leaving that turn to the translated code.
extern "C" uint32_t rt_clock_alley(uint32_t a5, uint32_t d6, uint32_t x, uint32_t turn)
{
    uint16_t last = (uint8_t)(x - 1);
    uint32_t k16 = g_k16;
    uint32_t count = a5 - (uint16_t)d6;
    uint32_t result;
    if (turn == kAlleyTurn && k16 == kKAlley) {
        GuestTime t = guestAt(count, kKAlley);
        result = alleyTurn<true>(t, {kAlleyStride >> 16, (uint16_t)kAlleyStride}, last);
        alleyFill((int32_t)count, t);
    } else
        result = alleyOtherTurn(count, turn, k16, last);
    if ((result >> 8) == last)
        rt_passes[0]++;
    if ((uint8_t)result == kAlleyVcount)
        g_pace.calls66ba++;
    return result;
}

// The spin of a wait that found guest time ahead: 1 while real time has not reached g_spinTo.
// The wait entry (entries.s) calls it with the VBI masked and enables the VBI between calls,
// where the registers are the guest's: an interrupt inside C code would take C's a3 and a5 for
// the guest's.
GuestTime g_spinTo = {0, 0};
uint8_t g_spinning = 0;
extern "C" uint32_t rt_clock_spin()
{
    if (!g_spinning)
        return 0;
    GuestTime now = realNow();
    if ((int32_t)(now.cyc - g_spinTo.cyc) > 0 ||
        (now.cyc == g_spinTo.cyc && now.frac >= g_spinTo.frac)) {
        g_spinning = 0;
        return 0;
    }
    return 1;
}

// A pacing row's wait: fold a5's count with the row's K, which becomes the current one; when
// guest time is ahead of real time, the spin to it (rt_clock_spin); drop the lag past one NTSC
// frame. Returns the limit for a3: the count from a5 = 0 at which guest time can next be ahead.
extern "C" uint32_t rt_clock_wait(uint32_t a5, uint32_t row)
{
    static const uint32_t ks[kPaceRows] = {kKAlley, kKRoom, kKTitle, kKFishbowl};
    static const uint16_t rs[kPaceRows] = {kRAlley, kRRoom, kRTitle, kRFishbowl};
    uint32_t k16 = ks[row];
    accessResolved();
    if (row == 2)
        collideTitleWait();
    presentPmWait();
    clockFold(a5, k16);
    rt_coll_next = 0;
    // the frame (at the alley's K only) stays while the fold is the only change to guest time
    bool frameKept = k16 == g_k16 && alleyFrameKept(a5);
    g_k16 = k16;
    g_pace.waits[row]++;
    GuestTime real = realNow();
    // the rate: the stretch since this row's last wait, if no other row or unpaced VBI came between
    if (s_rateRow == (int16_t)row && s_vbisSinceWait < kPaced) {
        g_pace.rateReal[row] += (uint32_t)timeDiff(real, s_rateReal);
        g_pace.rateGuest[row] += (uint32_t)timeDiff(g_guest, s_rateGuest);
        g_pace.ratePasses[row] += rt_passes[row] - s_ratePasses;
        if (row == 0)
            g_pace.rate66ba += g_pace.calls66ba - s_rate66ba;
    }
    if (s_vbisSinceWait >= kPaced) {    // into a paced screen: guest time starts at real time
        g_guest = real;
        g_pace.entered[row]++;
        frameKept = false;
    }
    s_vbisSinceWait = 0;
    g_pace.lastWait = real.cyc;
    int32_t lag = timeDiff(real, g_guest);
    uint32_t limit = 0;
    if (lag < 0) {
        g_pace.spins[row]++;
        g_spinTo = g_guest;
        g_spinning = 1;
    } else {
        if (lag > (int32_t)kFrame) {
            g_guest = {real.cyc - kFrame, real.frac};
            frameKept = false;
            g_pace.dropped[row] += (uint32_t)(lag - (int32_t)kFrame);
            lag = (int32_t)kFrame;
        }
        limit = guestWordProduct((uint16_t)lag, rs[row]) >> 16;
    }
    if (frameKept)
        alleyFrameMove(a5);
    else
        alleyFrameAtFold();         // from guest time as the wait leaves it, a5 0
    s_rateRow = (int16_t)row;
    s_rateReal = real;
    s_rateGuest = g_guest;
    s_ratePasses = rt_passes[row];
    s_rate66ba = g_pace.calls66ba;
    return limit;
}
