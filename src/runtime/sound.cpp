// The sound: POKEY's four audio channels as Paula's four (docs/runtime.md, "The sound").
//
// From Rescue on Fractalus's POKEY on Paula (docs/donor-changes.md): the divider rules
// (pokey_divider, proved against atari800's mzpokeysnd by its pokey_divider_test), one Paula
// channel per POKEY channel, a pre-rendered loop per distortion, the pure tone's volume baked into
// its two samples (AUDxVOL 64: Paula's lower volumes put a PWM raster on every edge), the
// volume table, and the per-VBI flush (the platform's, Audio.cpp). Changed: the loops follow
// atari800's mzpokeysnd exactly (its poly tables and event rules: the poly5 gate a channel event
// late, the high-pass latch), from the canonical state (POKEY reset, the registers written,
// STIMER at tick 0); the high-pass filters (AUDCTL bits 1 and 2), which the donor does not have,
// and a channel faster than Paula's fastest rate are rendered as loops of windows, each sample the
// channel's level averaged over its window, exact up to kBeat windows and a beat loop past them
// (O13); noise is statistical (O12): the poly17 sequence in one table, played at the channel's
// period, and poly5's gate in 31 tables, one per stride mod 31.
//
// Volume-only (AUDC bit 4, O16), which main code writes at a sample rate (the fishbowl's eel
// shock): main code's AUDC writes into or out of it are recorded with their guest time
// (soundWrite), and a channel volume-only at any time in the frame is a stream, the frame's levels
// in windows of kMinWindow ticks, over the frame's guest time up to its last NTSC frame.
//
// What the game never does stops: volume-only left by an interrupt handler (the AUDC entries set
// g_soundVo, which sends the frame to the check; the runtime's services write no AUDC), poly9
// noise (AUDCTL
// bit 7), an audible low half of a 16-bit pair, a filter on or by a joined channel, gated noise
// faster than Paula, a period beyond Paula's.

#include "runtime.h"

SoundTarget g_sound;
SoundStats g_soundStats;
uint8_t g_soundNtsc = 0;

namespace {

// POKEY's polynomials as mzpokeysnd builds them (build_poly4, build_poly5, build_poly17): the
// bit each position gives.
uint8_t s_poly4[15];
uint8_t s_poly5[31];
uint8_t s_poly17[16384];        // 131,071 bits, bit i of byte i >> 3
const uint32_t kPoly17 = 131071;

inline uint8_t poly17(uint32_t i) { return (uint8_t)(s_poly17[i >> 3] >> (i & 7) & 1); }

// POKEY 0-15 to Paula 0-64, the top exactly 64 (Rescue on Fractalus's kPokeyToPaulaVol).
const uint8_t kVolume[16] = {0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64};
// round(256 / sqrt(m)), 1-63 (m = 1 is 256: no scaling): the noise's in-band power at m events
// a Paula sample (O12)
const uint16_t kInvSqrt[64] = {
    0,  256, 181, 148, 128, 114, 105, 97, 91, 85, 81, 77, 74, 71, 68, 66, 64, 62, 60, 59, 57,
    56, 55,  53,  52,  51,  50,  49,  48, 48, 47, 46, 45, 45, 44, 43, 43, 42, 42, 41, 40, 40,
    40, 39,  39,  38,  38,  37,  37,  37, 36, 36, 36, 35, 35, 35, 34, 34, 34, 33, 33, 33, 33,
    32};

// The fewest machine ticks a Paula sample covers: soundPeriod(63) = 125 (126 on NTSC), Paula's
// fastest is 124.
const uint32_t kMinWindow = 63;
// The most a Paula period holds, 65535: 33,069 ticks on PAL, 32,767 on NTSC
inline uint32_t maxWindow() { return g_soundNtsc ? 32767 : 33069; }
// The events a loop settles over before its samples: a whole round of poly5's gate and more
const uint16_t kSettle = 31;
// The most windows a rendered loop holds (O13): past them, a beat loop. The A500's render time
// bounds it (docs/runtime.md, "The sound").
const uint16_t kBeat = 128;
// The most multiples of the slower train a beat loop's search tries, and how far: kBeatSpan x
// kBeat windows (its windows up to kBeatSpan times wider)
const uint16_t kBeatTries = 256;
const uint16_t kBeatSpan = 4;

// ---- 32-bit arithmetic without the helpers the link audit refuses -------------------------
uint32_t gcd32(uint32_t a, uint32_t b)
{
    if (!a)
        return b;
    if (!b)
        return a;
    int shift = 0;
    while (!((a | b) & 1)) {
        a >>= 1;
        b >>= 1;
        shift++;
    }
    while (!(a & 1))
        a >>= 1;
    do {
        while (!(b & 1))
            b >>= 1;
        if (a > b) {
            uint32_t t = a;
            a = b;
            b = t;
        }
        b -= a;
    } while (b);
    return a << shift;
}
uint32_t div32(uint32_t a, uint32_t b, uint32_t& rem)       // a / b and a mod b, b != 0
{
#if defined(__mc68000__)
    if (b <= 0xFFFF) {          // two divu.w steps, as mod16's: each quotient fits 16 bits
        uint32_t h = a >> 16;
        __asm__("divu.w %1,%0" : "+d"(h) : "d"((uint16_t)b));
        uint32_t x = (h & 0xFFFF0000u) | (a & 0xFFFF);
        __asm__("divu.w %1,%0" : "+d"(x) : "d"((uint16_t)b));
        rem = x >> 16;
        return (h << 16) | (x & 0xFFFF);
    }
#endif
    uint32_t q = 0, r = 0;
    for (int i = 31; i >= 0; i--) {
        r = r << 1 | (a >> i & 1);
        if (r >= b) {
            r -= b;
            q |= 1u << i;
        }
    }
    rem = r;
    return q;
}
uint32_t div32(uint32_t a, uint32_t b)
{
    uint32_t r;
    return div32(a, b, r);
}
// a x b, false past `limit`
bool mul32(uint32_t a, uint32_t b, uint32_t limit, uint32_t& out)
{
    if (a && b > div32(limit, a))
        return false;
    uint16_t ah = (uint16_t)(a >> 16), al = (uint16_t)a, bh = (uint16_t)(b >> 16), bl = (uint16_t)b;
    out = mul16(al, bl) + ((mul16(ah, bl) + mul16(al, bh)) << 16);
    return true;
}
inline uint32_t mul32x16(uint32_t a, uint16_t b)     // a x b, the low 32 bits
{
    return (mul16((uint16_t)(a >> 16), b) << 16) + mul16((uint16_t)a, b);
}
bool lcm32(uint32_t a, uint32_t b, uint32_t limit, uint32_t& out)
{
    return mul32(div32(a, gcd32(a, b)), b, limit, out);
}

// ---- POKEY's channels ------------------------------------------------------------------
enum Kind : uint8_t { kPure, kP5, kP4, kP17, kP4P5, kP17P5 };
// AUDC's distortion (bits 5-7) as mzpokeysnd's Update_event selects it
Kind kindOf(uint8_t audc)
{
    if (audc & 0x80)
        return (audc & 0x20) ? kPure : (audc & 0x40) ? kP4 : kP17;
    return (audc & 0x20) ? kP5 : (audc & 0x40) ? kP4P5 : kP17P5;
}
inline bool usesP4(Kind k) { return k == kP4 || k == kP4P5; }
inline bool isGated(Kind k) { return k == kP5 || k == kP4P5 || k == kP17P5; }
inline bool isNoise(Kind k) { return k == kP17 || k == kP17P5; }

// a sample: round(127 x (2 x sum - window) / window), the level's average over the window
int8_t sampleOf(uint32_t sum, uint32_t window)
{
    int32_t n = (int32_t)(sum << 1) - (int32_t)window;
    bool neg = n < 0;
    uint32_t a = (uint32_t)(neg ? -n : n);
    a = (a << 7) - a;
    uint16_t q = window <= 0xFFFF ? div16(a + (window >> 1), (uint16_t)window)
                                  : (uint16_t)div32(a + (window >> 1), window);
    return (int8_t)(neg ? -(int)q : (int)q);
}

// A channel's event process from the canonical state: its flip-flops (t1 the gate, t2 the
// output, t3 the high-pass latch), its counters in ticks to the next own, clock and window end,
// and its polys at its own events.
struct Gen {
    Kind kind;
    bool hp;
    uint32_t d, dc, w;                  // divider, the filter's clock's divider, the window
    uint32_t cdo, cdc, cdw;
    uint32_t q, r, den, err, cw;        // window widths floor((i + 1) T / N) - floor(i T / N):
                                        // q = T / N, r = T mod N, den = N; cw the current one
    uint16_t s4, s5, p4, p5;
    uint32_t s17, p17;
    uint8_t t1, t2, t3, level;
};

void genStart(Gen& g, Kind kind, uint8_t t2, uint32_t d, bool hp, uint32_t dc, uint32_t w)
{
    g.kind = kind;
    g.hp = hp;
    g.d = d;
    g.dc = dc;
    g.w = w;
    g.cdo = d;
    g.cdc = hp ? dc : 0xFFFFFFFFu;
    g.cdw = w;
    g.q = g.cw = w;
    g.r = g.err = 0;
    g.den = 1;
    g.s4 = mod16(d, 15);
    g.s5 = mod16(d, 31);
    uint32_t s = d;
    while (s >= kPoly17)
        s -= kPoly17;
    g.s17 = s;
    g.p4 = g.p5 = 0;
    g.p17 = 0;
    g.t1 = 0;
    g.t2 = t2;
    g.t3 = 0;
    g.level = t2;
}

inline void genEvent(Gen& g)
{
    uint16_t p4 = (uint16_t)(g.p4 + g.s4);
    if (p4 >= 15)
        p4 -= 15;
    g.p4 = p4;
    uint16_t p5 = (uint16_t)(g.p5 + g.s5);
    if (p5 >= 31)
        p5 -= 31;
    g.p5 = p5;
    uint32_t p17 = g.p17 + g.s17;
    if (p17 >= kPoly17)
        p17 -= kPoly17;
    g.p17 = p17;
    uint8_t p5v = s_poly5[p5];
    switch (g.kind) {
    case kPure: g.t2 ^= 1; break;
    case kP5: if (g.t1) g.t2 ^= 1; break;
    case kP4: g.t2 = s_poly4[p4]; break;
    case kP17: g.t2 = poly17(p17); break;
    case kP4P5: if (g.t1) g.t2 = s_poly4[p4]; break;
    case kP17P5: if (g.t1) g.t2 = poly17(p17); break;
    }
    g.t1 = p5v;
}

// `n` windows' samples into `out` (0: run them only); the samples rendered are counted
void genRun(Gen& g, int8_t* out, uint32_t n)
{
    uint32_t sum = 0;
    while (n) {
        uint32_t dt = g.cdo < g.cdc ? g.cdo : g.cdc;
        if (g.cdw < dt)
            dt = g.cdw;
        if (g.level)
            sum += dt;
        g.cdo -= dt;
        g.cdc -= dt;
        g.cdw -= dt;
        if (!g.cdo) {
            genEvent(g);
            g.cdo = g.d;
        }
        if (!g.cdc) {
            g.t3 = g.t2;
            g.cdc = g.dc;
        }
        g.level = g.hp ? g.t2 ^ g.t3 : g.t2;
        if (!g.cdw) {
            if (out)
                *out++ = sampleOf(sum, g.cw);
            sum = 0;
            g.err += g.r;
            g.cw = g.q;
            if (g.err >= g.den) {
                g.err -= g.den;
                g.cw++;
            }
            g.cdw = g.cw;
            n--;
        }
    }
}

// the state a channel's output depends on: its counters, its flip-flops, and the polys and the
// gate its distortion reads
inline bool genSame(const Gen& a, const Gen& b)
{
    if (a.t2 != b.t2 || a.cdo != b.cdo || a.cdw != b.cdw)
        return false;
    if (a.hp && (a.t3 != b.t3 || a.cdc != b.cdc))
        return false;
    if (isGated(a.kind) && (a.t1 != b.t1 || a.p5 != b.p5))
        return false;
    if (usesP4(a.kind) && a.p4 != b.p4)
        return false;
    return !isNoise(a.kind) || a.p17 == b.p17;
}

// A pure tone through the high-pass filter: the level is the parity of the own events since the
// clock's last (the own event toggles t2, the clock's latches t3 = t2, the own first on a common
// tick). From tick `t0` (the state there worked out, not run), `n` windows of widths
// floor((i + 1) T / N) - floor(i T / N) (q = T / N, r = T mod N, den = N) into `out`. The
// counters fit 16 bits: no filter is joined.
void hpPureRun(uint16_t d, uint16_t dc, uint32_t t0, uint16_t q, uint16_t r, uint16_t den,
               int8_t* out, uint16_t n)
{
    uint32_t po, pc;
    uint32_t qo = div32(t0, d, po);
    div32(t0, dc, pc);
    uint16_t cdo = (uint16_t)(d - po), cdc = (uint16_t)(dc - pc), err = 0;
    // the own events since the clock's last, (t0 - pc, t0]
    uint8_t x = (uint8_t)((qo - div32(t0 - pc, d)) & 1);
    while (n--) {
        uint16_t w = q;
        err = (uint16_t)(err + r);
        if (err >= den) {
            err = (uint16_t)(err - den);
            w++;
        }
        uint16_t left = w, sum = 0;
        while (left) {
            uint16_t dt = cdo < cdc ? cdo : cdc;
            if (left < dt)
                dt = left;
            if (x)
                sum = (uint16_t)(sum + dt);
            cdo = (uint16_t)(cdo - dt);
            cdc = (uint16_t)(cdc - dt);
            left = (uint16_t)(left - dt);
            if (!cdo) {
                x ^= 1;
                cdo = d;
            }
            if (!cdc) {
                x = 0;
                cdc = dc;
            }
        }
        *out++ = sampleOf(sum, w);
    }
}

// A beat loop (O13): `t` ticks from tick `t0`, in `n` windows of floor((i + 1) t / n) -
// floor(i t / n) ticks. A tone's: of the multiples of the slower train from twice the window up to
// kBeatSpan x kBeat windows (kBeatTries at most), the one whose distance to a multiple of the
// faster (`slip`) is least, then whose windows are narrowest, the first on a tie; its windows as
// many as fit at the window or wider, even, kBeat at most; its start, of the slower train's first
// kBeatTries events, the first whose distance past the faster's last is nearest half the faster's
// divider (within half the grid, the nearest a phase comes), a typical phase of the two. Noise's
// and the poly distortions' (their sequence, not the trains, makes the sound; `round` their poly
// round in events, 1 for noise): the round's ticks, kBeat windows of the window at the least and
// kBeatSpan times that at most, from the 32nd event.
struct Beat {
    uint32_t t, t0, slip;
    uint16_t n;
};

void beatOf(uint32_t d, uint32_t dc, uint32_t w, uint16_t round, Beat& b)
{
    if (round) {
        // the poly round's events where they fit, kBeat windows at the least, kBeatSpan x at most
        uint32_t least = mul16(kBeat, (uint16_t)w), most = mul32x16(least, kBeatSpan), t;
        if (!mul32(d, round, most, t))
            t = most;
        b.t = t > least ? t : least;
        uint32_t r;
        uint32_t n = div32(b.t, w, r);
        b.n = (uint16_t)((n > kBeat ? kBeat : n) & ~1u);
        b.t0 = mul32x16(d, 32);
        b.slip = 0;
        return;
    }
    uint32_t slow = d > dc ? d : dc, fast = d > dc ? dc : d;
    uint32_t step, sr;
    div32(slow, fast, step);                    // slow mod fast
    uint32_t sq = div32(slow, w, sr);           // slow / w
    uint32_t t = slow, e = step, q = sq, r = sr;                // t / w = q, remainder r
    while (t < w + w) {
        t += slow;
        e += step;
        if (e >= fast)
            e -= fast;
        q += sq;
        r += sr;
        if (r >= w) {
            r -= w;
            q++;
        }
    }
    uint32_t limit = mul32x16(mul16(kBeat, (uint16_t)w), kBeatSpan);
    b.slip = 0xFFFFFFFFu;
    for (uint16_t i = 0; i < kBeatTries && t <= limit; i++) {
        uint32_t up = fast - e;
        uint32_t s = e < up ? e : up;
        if (s <= b.slip) {
            uint16_t n = (uint16_t)((q > kBeat ? kBeat : q) & ~1u);
            // narrower: t / n < b.t / b.n
            if (s < b.slip || mul32x16(t, b.n) < mul32x16(b.t, n)) {
                b.slip = s;
                b.t = t;
                b.n = n;
                if (!s && !r && n == q)
                    break;              // exact, at the window itself
            }
        }
        t += slow;
        e += step;
        if (e >= fast)
            e -= fast;
        q += sq;
        r += sr;
        if (r >= w) {
            r -= w;
            q++;
        }
    }
    // the phases are multiples of the grid: none comes nearer than half of it
    uint32_t half = fast >> 1, best = 0xFFFFFFFFu, g2 = gcd32(slow, fast) >> 1;
    e = step;
    t = slow;
    for (uint16_t i = 0; i < kBeatTries; i++) {
        uint32_t dist = e > half ? e - half : half - e;
        if (dist < best) {
            best = dist;
            b.t0 = t;
            if (dist <= g2)
                break;
        }
        t += slow;
        e += step;
        if (e >= fast)
            e -= fast;
    }
}

}  // namespace

// The Paula period of `windows` windows over `ticks` machine ticks: round(ticks x 3546895 /
// 1789772.5 / windows), in 16.16 as soundPeriod's ratio; on NTSC round(2 x ticks / windows).
uint16_t beatPeriod(uint32_t ticks, uint16_t windows)
{
    if (g_soundNtsc)
        return (uint16_t)div32(2 * ticks + windows / 2, windows);
    uint32_t r;
    uint32_t q = div32(ticks, windows, r);
    uint32_t f = mul16((uint16_t)q, 64340) + (mul16((uint16_t)q, 29935) >> 16) +
                 div32(mul16((uint16_t)r, 64340) + (mul16((uint16_t)r, 29935) >> 16) + (r << 16),
                       windows);
    return (uint16_t)(q + ((f + 32768) >> 16));
}

namespace {


// One event a sample (no filter, at Paula's rate or below): `n` samples of the output after
// events `first` on, into `out`.
void eventsRun(Kind kind, uint8_t t2, uint32_t d, uint16_t first, int8_t* out, uint16_t n)
{
    Gen g;
    genStart(g, kind, t2, d, false, 0, d);
    for (uint16_t w = 1; w < first; w++)
        genEvent(g);
    for (uint16_t i = 0; i < n; i++) {
        genEvent(g);
        out[i] = g.t2 ? 127 : -127;
    }
}

// ---- the channels' state -----------------------------------------------------------------
// What a channel's samples depend on (its volume aside), to render only when it changes.
struct Key {
    uint8_t kind, hp, valid;
    uint32_t d, dc;
};
Key s_key[kSoundChannels];
SoundVoice s_voice[kSoundChannels];
uint8_t s_shape[kSoundChannels];        // the shape rendered last, which a volume 0 keeps
uint8_t s_use[kSoundChannels];          // the buffer the voice plays

// ---- volume-only (O16) ---------------------------------------------------------------------
// Main code's AUDC writes into or out of volume-only since the last update, oldest first, in a
// ring: past kLog, the oldest goes into the state they start from.
struct Write {
    uint32_t t;             // guest time, NTSC machine cycles
    uint8_t ch, audc;
};
const uint16_t kLog = 512;
Write s_log[kLog];
uint16_t s_head = 0, s_count = 0;
// Each channel's AUDC as of s_from: the latch at the last update, then the writes dropped
uint8_t s_startAudc[kSoundChannels];
// The span the next update renders: from s_from (guest time after the last update, or the time
// of the newest dropped write) to g_vbiFold (the frame's end, clock.cpp)
uint32_t s_from = 0;
// A stream's level when it was rendered constant (no write in it), else kNotConstant
const uint8_t kNotConstant = 0xFF;
uint8_t s_constant[kSoundChannels];
// The NTSC frame: the most guest time a stream holds
const uint32_t kStreamTicks = 29868;

}  // namespace

uint8_t g_soundVo = 0;

void soundWrite(uint32_t t, uint8_t ch, uint8_t audc)
{
    if (s_count == kLog) {
        const Write& old = s_log[s_head];
        s_startAudc[old.ch] = old.audc;
        s_from = old.t;
        s_head = (uint16_t)((s_head + 1) & (kLog - 1));
        s_count--;
    }
    Write& w = s_log[(s_head + s_count) & (kLog - 1)];
    w.t = t;
    w.ch = ch;
    w.audc = audc;
    s_count++;
    g_soundVo = 1;
}

// The Paula period of `ticks` machine ticks, round(ticks x 3546895 / 1789772.5): the ratio is
// 1 + (64340 + 29935 / 65536) / 65536, within 2e-10, so every window's period is the nearest.
// On NTSC Paula's clock, 3,579,545 Hz, is POKEY's 1,789,772.5 Hz twice: 2 x ticks, exact.
uint16_t soundPeriod(uint32_t ticks)
{
    if (!ticks || ticks > maxWindow())
        return 0;
    uint16_t t = (uint16_t)ticks;
    if (g_soundNtsc)
        return (uint16_t)(t + t);
    return (uint16_t)(t + ((mul16(t, 64340) + (mul16(t, 29935) >> 16) + 32768) >> 16));
}

uint32_t soundDivider(const uint8_t* pokey, int ch, bool& fast)
{
    uint8_t ctl = pokey[8];
    bool high = ch & 1;
    bool joined = ctl & ((ch & 2) ? 0x08 : 0x10);
    uint8_t pairFast = (ch & 2) ? 0x20 : 0x40;
    uint16_t base = (ctl & 1) ? 114 : 28;
    if (joined) {
        fast = ctl & pairFast;
        if (!high)
            return fast ? 256u : mul16(256, base);
        uint32_t x = (uint32_t)pokey[(ch & 2) * 2] + 256u * pokey[ch * 2];
        if (fast)
            return x + 7;
        x += 1;     // to 65536: base x 65536 by its parts
        return mul16((uint16_t)x, base) + ((x >> 16) ? (uint32_t)base << 16 : 0);
    }
    fast = !high && (ctl & pairFast);
    uint8_t audf = pokey[ch * 2];
    return fast ? (uint32_t)audf + 4 : mul16((uint16_t)(audf + 1), base);
}

void soundInit()
{
    uint8_t p = 1;
    for (int i = 0; i < 15; i++) {
        s_poly4[i] = (uint8_t)(~p & 1);
        uint8_t c = (uint8_t)(((p >> 2) & 1) ^ ((p >> 3) & 1));
        p = (uint8_t)(((p << 1) & 15) + c);
    }
    p = 1;
    for (int i = 0; i < 31; i++) {
        s_poly5[i] = (uint8_t)(~p & 1);
        uint8_t c = (uint8_t)(((p >> 2) ^ (p >> 4)) & 1);
        p = (uint8_t)(((p << 1) & 31) + c);
    }
    uint32_t r = 1;
    for (uint32_t i = 0; i < kPoly17; i++) {
        if (!(i & 7))
            s_poly17[i >> 3] = 0;
        s_poly17[i >> 3] |= (uint8_t)((r & 1) << (i & 7));
        uint32_t c = ((r >> 11) ^ (r >> 16)) & 1;
        r = ((r << 1) & kPoly17) + c;
    }
    // the noise table: the poly17 sequence from position 0 (O12)
    for (int i = 0; i < kSoundNoise; i++)
        g_sound.noise[i] = poly17((uint32_t)i) ? 127 : -127;
    // the gated tables: poly5's gate at stride s, a channel event late, from the 32nd event; the
    // output takes the next poly17 bit where the gate is open (O12)
    for (uint16_t s = 0; s < 31; s++) {
        int8_t* t = g_sound.gated + mul16(s, kSoundGated);
        uint16_t p5 = 0;
        uint8_t t1 = 0, t2 = 0;
        uint32_t bit = 0;
        for (int w = 1; w < kSettle + 1 + kSoundGated; w++) {
            p5 = (uint16_t)(p5 + s);
            if (p5 >= 31)
                p5 -= 31;
            if (t1)
                t2 = poly17(bit++);
            t1 = s_poly5[p5];
            if (w > kSettle)
                t[w - kSettle - 1] = t2 ? 127 : -127;
        }
    }
    s_head = s_count = 0;
    s_from = 0;
    g_soundVo = 0;
    for (int c = 0; c < kSoundChannels; c++) {
        s_startAudc[c] = 0;
        s_constant[c] = kNotConstant;
        s_key[c].valid = 0;
        s_use[c] = 0;
        SoundVoice& v = s_voice[c];
        v.chip = g_sound.bufferChip[c][0];
        v.samples = g_sound.buffer[c][0];
        s_shape[c] = kShapeSilent;
        g_sound.buffer[c][0][0] = g_sound.buffer[c][0][1] = 0;
        v.words = 1;
        v.period = kMinWindow * 2;
        v.volume = 0;
        v.shape = kShapeSilent;
        v.m = 1;
        v.window = 0;
        v.start = 0;
    }
}

namespace {

// The buffer to build a new loop into: the one the voice does not play.
int8_t* nextBuffer(int c, uint32_t& chip)
{
    int b = s_use[c] ^ 1;
    s_use[c] = (uint8_t)b;
    chip = g_sound.bufferChip[c][b];
    return g_sound.buffer[c][b];
}

// A rendered loop of `len` samples from window `start`: an odd one doubled (Paula plays words).
const char* loopOf(SoundVoice& v, int8_t* b, uint16_t len, uint32_t start)
{
    if (len & 1) {
        for (uint16_t i = 0; i < len; i++)
            b[len + i] = b[i];
        len = (uint16_t)(len + len);
    }
    v.shape = kShapeLoop;
    v.start = start;
    v.words = (uint16_t)(len >> 1);
    return 0;
}

// A beat loop (O13), played at its own period.
const char* beatVoice(SoundVoice& v, const Beat& b)
{
    v.shape = kShapeBeat;
    v.start = b.t0;
    v.ticks = b.t;
    v.period = beatPeriod(b.t, b.n);
    v.words = (uint16_t)(b.n >> 1);
    return 0;
}

// Channel c's samples for its key (its volume set apart); 0 or a stop's text.
const char* render(int c, const Key& k, SoundVoice& v)
{
    Kind kind = (Kind)k.kind;
    uint8_t t2 = (uint8_t)(c >> 1);     // STIMER: channels 1 and 2 low, 3 and 4 high
    // the grid: the divider, with the filter's clock the greatest common divisor of the two
    uint32_t g = k.hp ? gcd32(k.d, k.dc) : k.d;
    uint32_t w = g;
    uint16_t m = 1;
    while (w < kMinWindow) {
        w += g;
        m++;
    }
    if (w > maxWindow())
        return "sound: a period beyond Paula's (a divider longer than its longest period)";
    v.m = m;
    v.window = w;
    v.start = 0;
    v.ticks = 0;
    v.period = soundPeriod(w);
    uint32_t chip;
    if (isNoise(kind) && !k.hp) {
        if (kind == kP17) {
            v.shape = kShapeNoise;
            v.chip = g_sound.noiseChip;
            v.samples = g_sound.noise;
            v.words = kSoundNoise / 2;
        } else {
            if (m > 1)
                return "sound: gated noise faster than Paula's rate (AUDC $00, a divider under 63 ticks)";
            uint16_t s = mod16(k.d, 31);
            v.shape = kShapeGated;
            v.chip = g_sound.gatedChip + mul16(s, kSoundGated);
            v.samples = g_sound.gated + mul16(s, kSoundGated);
            v.words = kSoundGated / 2;
            v.start = kSettle + 1;
        }
        return 0;
    }
    if (!k.hp && m == 1 && kind != kP17 && kind != kP17P5) {
        int8_t* b = nextBuffer(c, chip);
        v.chip = chip;
        v.samples = b;
        switch (kind) {
        case kPure:
            v.shape = kShapePure;
            v.words = 1;
            v.start = 1;                // the level after the first event: t2 inverted
            b[0] = t2 ? -127 : 127;
            b[1] = (int8_t)-b[0];
            g_soundStats.rendered += 2;
            return 0;
        case kP4:
            v.shape = kShapePoly4;
            v.words = 15;
            v.start = 1;
            eventsRun(kind, t2, k.d, 1, b, 30);
            g_soundStats.rendered += 30;
            return 0;
        case kP5:
            v.shape = kShapePoly5;
            v.words = 31;
            v.start = kSettle + 1;
            eventsRun(kind, t2, k.d, kSettle + 1, b, 62);
            g_soundStats.rendered += 62;
            return 0;
        default:
            v.shape = kShapePoly45;
            v.words = 465;
            v.start = kSettle + 1;
            eventsRun(kind, t2, k.d, kSettle + 1, b, 930);
            g_soundStats.rendered += 930;
            return 0;
        }
    }
    int8_t* b = nextBuffer(c, chip);
    v.chip = chip;
    v.samples = b;
    uint32_t limit = mul16(kBeat, (uint16_t)w), period;
    if (k.hp && kind == kPure) {
        // the level is the parity of the own events since the clock's last: it repeats after
        // the dividers' and the window's least common multiple, from STIMER on
        if (lcm32(k.d, k.dc, limit, period) && lcm32(period, w, limit, period)) {
            uint16_t n = (uint16_t)div32(period, w);
            hpPureRun((uint16_t)k.d, (uint16_t)k.dc, 0, (uint16_t)w, 0, 1, b, n);
            g_soundStats.rendered += n;
            return loopOf(v, b, n, 0);
        }
        Beat bt;
        beatOf(k.d, k.dc, w, 0, bt);
        uint32_t r;
        uint32_t q = div32(bt.t, bt.n, r);
        if (q > maxWindow())
            return "sound: a period beyond Paula's (a beat loop's window longer than its longest period)";
        hpPureRun((uint16_t)k.d, (uint16_t)k.dc, bt.t0, (uint16_t)q, (uint16_t)r, bt.n, b, bt.n);
        g_soundStats.rendered += bt.n;
        return beatVoice(v, bt);
    }
    Gen gen;
    genStart(gen, kind, t2, k.d, k.hp, k.dc, w);
    // a loop: its positions repeat after the own events' poly round, the clock's divider and the
    // window; settled over one such period, it repeats after one or two
    uint16_t q4 = usesP4(kind) ? (uint16_t)div32(15, gcd32(15, mod16(k.d, 15))) : 1;
    uint16_t q5 = isGated(kind) ? (uint16_t)div32(31, gcd32(31, mod16(k.d, 31))) : 1;
    if (!isNoise(kind) && mul32(k.d, mul16(q4, q5), limit, period) &&
        (!k.hp || lcm32(period, k.dc, limit, period)) && lcm32(period, w, limit, period)) {
        uint16_t n = (uint16_t)div32(period, w);
        genRun(gen, 0, n);
        Gen settled = gen;
        genRun(gen, b, n);
        uint16_t len = n;
        if (!genSame(gen, settled)) {
            genRun(gen, b + n, n);
            len = (uint16_t)(n + n);
            if (!genSame(gen, settled))
                return "sound: a filtered channel without a loop";
        }
        g_soundStats.rendered += (uint32_t)(n + len);
        return loopOf(v, b, len, n);
    }
    if (!k.hp)
        return "sound: a loop of more than 128 windows without a filter";
    // filtered noise, or a filtered poly loop past kBeat windows: kBeat exact windows, looped
    Beat bt;
    beatOf(k.d, k.dc, w, isNoise(kind) ? 1 : (uint16_t)mul16(q4, q5), bt);
    uint32_t r;
    uint32_t q = div32(bt.t, bt.n, r);
    if (q > maxWindow())
        return "sound: a period beyond Paula's (a beat loop's window longer than its longest period)";
    // run to t0 as one window, then the loop's windows
    gen.q = q;
    gen.r = r;
    gen.den = bt.n;
    gen.err = 0;
    gen.cw = gen.cdw = bt.t0;
    genRun(gen, 0, 1);
    genRun(gen, b, bt.n);
    g_soundStats.rendered += bt.n;
    return beatVoice(v, bt);
}

// A volume-only channel's level is its volume; any other's counts 0 in a stream (O16)
inline uint8_t streamLevel(uint8_t audc) { return (audc & 0x10) ? (uint8_t)(audc & 15) : 0; }
inline const Write& logAt(uint16_t i) { return s_log[(s_head + i) & (kLog - 1)]; }

// Channel c's stream (O16): its levels from the span's start, or the last NTSC frame of the span,
// in windows of kMinWindow ticks (two at the fewest), each sample the levels' sum over its window
// at full scale (round(127 x (2 x sum - 15W) / 15W)), at AUDxVOL 64. A write at tick T sets the
// level of ticks T on. A stream without a write in its windows is a constant, which a frame
// without writes at the same level keeps.
__attribute__((noinline)) void streamRender(int c, SoundVoice& v)
{
    uint32_t a = s_from;
    int32_t span = (int32_t)(g_vbiFold - a);
    if (span > (int32_t)kStreamTicks) {
        a = g_vbiFold - kStreamTicks;
        span = (int32_t)kStreamTicks;
    }
    uint16_t n = span > 0 ? (uint16_t)(div32((uint32_t)span, kMinWindow) & ~1u) : 0;
    if (n < 2)
        n = 2;
    uint8_t audc = s_startAudc[c];
    uint16_t k = 0;
    for (; k < s_count; k++) {          // the writes up to the first window's start
        const Write& w = logAt(k);
        if (w.ch != c)
            continue;
        if ((int32_t)(w.t - a) > 0)
            break;
        audc = w.audc;
    }
    uint32_t chip;
    int8_t* b = nextBuffer(c, chip);
    bool constant = true;
    uint32_t t = a;
    for (uint16_t i = 0; i < n; i++) {
        uint32_t end = t + kMinWindow, cur = t, sum = 0;
        for (; k < s_count; k++) {
            const Write& w = logAt(k);
            if (w.ch != c)
                continue;
            if ((int32_t)(w.t - end) >= 0)
                break;
            sum += mul16(streamLevel(audc), (uint16_t)(w.t - cur));
            cur = w.t;
            audc = w.audc;
            constant = false;
        }
        sum += mul16(streamLevel(audc), (uint16_t)(end - cur));
        b[i] = sampleOf(sum, 15 * kMinWindow);
        t = end;
    }
    g_soundStats.rendered += n;
    s_constant[c] = constant ? streamLevel(audc) : kNotConstant;
    v.chip = chip;
    v.samples = b;
    v.shape = kShapeStream;
    v.words = (uint16_t)(n >> 1);
    v.period = soundPeriod(kMinWindow);
    v.volume = 64;
    v.m = 1;
    v.window = kMinWindow;
    v.start = a;
    v.ticks = 0;
}

// Channel c with `audc` latched, where the frame has writes or volume-only: 1 a stream (its voice
// set), 0 none, -1 the stop (volume-only not from main code). Out of line, so the update's loop
// keeps its registers (MEASURED on the A500 setup: inlined, soundUpdate's loop took twice its cycles).
__attribute__((noinline)) int streamChannel(int c, uint8_t audc, SoundVoice& v)
{
    uint8_t last = s_startAudc[c];
    bool wrote = false;
    for (uint16_t i = 0; i < s_count; i++)
        if (logAt(i).ch == c) {
            last = logAt(i).audc;
            wrote = true;
        }
    if ((audc & 0x10) && audc != last)
        return -1;
    if (!wrote && !(s_startAudc[c] & 0x10))
        return 0;
    if (wrote || s_shape[c] != kShapeStream || s_constant[c] != streamLevel(last)) {
        g_soundStats.updates++;
        streamRender(c, v);
        s_shape[c] = kShapeStream;
        s_key[c].valid = 0;     // its buffers are the stream's now
    }
    return 1;
}

// The channels volume-only in the frame (O16), their voices set and their changes into
// `changed`; then the next frame's start state, the latch (the deferred VBI's writes in it), the
// record emptied, and g_soundVo whether the start state has volume-only. Their bits, or -1 for
// the stop: volume-only latched by other than main code's entries.
__attribute__((noinline)) int streamsUpdate(const uint8_t* pokey, uint8_t& changed)
{
    uint8_t streams = 0;
    for (int c = 0; c < kSoundChannels; c++) {
        SoundVoice& v = s_voice[c];
        SoundVoice before = v;
        int r = streamChannel(c, pokey[c * 2 + 1], v);
        if (r < 0)
            return -1;
        if (!r)
            continue;
        streams |= (uint8_t)(1 << c);
        if (v.chip != before.chip || v.words != before.words || v.period != before.period ||
            v.volume != before.volume)
            changed |= (uint8_t)(1 << c);
    }
    uint8_t vo = 0;
    for (int c = 0; c < kSoundChannels; c++) {
        s_startAudc[c] = pokey[c * 2 + 1];
        vo |= (uint8_t)(s_startAudc[c] & 0x10);
    }
    g_soundVo = vo;
    s_head = s_count = 0;
    return streams;
}

}  // namespace

const char* soundUpdate(const uint8_t* pokey, SoundVoice out[kSoundChannels], uint8_t& changed)
{
    changed = 0;
    // volume-only in the frame (O16): g_soundVo, set by main code's writes, by a handler's write
    // into or out of volume-only (the AUDC entries), and by a start state volume-only. Without it
    // the start states need no update: a state not volume-only counts the same whatever its
    // value. One byte's test (MEASURED on the A500 setup: the VBI's cycles are taken from main
    // code's, which the boot's title waits on)
    int streams = 0;
    if (g_soundVo) {
        streams = streamsUpdate(pokey, changed);
        if (streams < 0)
            return "sound: volume-only written by an interrupt handler (AUDC bit 4)";
    }
    s_from = g_guest.cyc;
    uint8_t ctl = pokey[8];
    for (int c = 0; c < kSoundChannels; c++) {
        if (streams & (1 << c)) {
            out[c] = s_voice[c];
            continue;
        }
        uint8_t audc = pokey[c * 2 + 1];
        uint8_t vol = audc & 15;
        SoundVoice& v = s_voice[c];
        SoundVoice before = v;
        if (!vol) {
            v.volume = 0;
            v.shape = kShapeSilent;
        } else {
            Key k;
            k.kind = (uint8_t)kindOf(audc);
            bool fast;
            k.d = soundDivider(pokey, c, fast);
            bool joined = ctl & ((c & 2) ? 0x08 : 0x10);
            if (joined && !(c & 1))
                return "sound: the low half of a 16-bit pair, audible";
            k.hp = (c == 0 && (ctl & 4)) || (c == 1 && (ctl & 2));
            k.dc = 0;
            if (k.hp) {
                if (ctl & 0x18)
                    return "sound: a high-pass filter on or by a joined channel";
                k.dc = soundDivider(pokey, c + 2, fast);
            }
            if (isNoise((Kind)k.kind) && (ctl & 0x80))
                return "sound: poly9 noise (AUDCTL bit 7)";
            k.valid = 1;
            Key& old = s_key[c];
            bool same = old.valid && old.kind == k.kind && old.d == k.d && old.hp == k.hp &&
                        old.dc == k.dc;
            if (!same) {
                g_soundStats.updates++;
                const char* why = render(c, k, v);
                if (why)
                    return why;
                old = k;
                s_shape[c] = v.shape;
            }
            v.shape = s_shape[c];
            if (v.shape == kShapePure) {
                // the volume in the samples (one word store: Paula never fetches half of it)
                uint8_t amp = kVolume[vol] >= 64 ? 127 : (uint8_t)(kVolume[vol] << 1);
                int8_t pair[2];
                pair[0] = (int8_t)(c >> 1 ? -amp : amp);
                pair[1] = (int8_t)-pair[0];
                uint16_t word;
                __builtin_memcpy(&word, pair, 2);
                *(volatile uint16_t*)v.samples = word;
                v.volume = 64;
            } else if (v.shape == kShapeNoise) {
                v.volume = (uint8_t)((mul16(kVolume[vol], kInvSqrt[v.m]) + 128) >> 8);
            } else {
                v.volume = kVolume[vol];
            }
        }
        if (v.chip != before.chip || v.words != before.words || v.period != before.period ||
            v.volume != before.volume)
            changed |= (uint8_t)(1 << c);
        out[c] = v;
    }
    return 0;
}
