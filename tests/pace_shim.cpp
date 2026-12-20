// The runtime's guest clock built for the host (make test-pace, tests/pace_diff.py): what
// src/runtime/clock.cpp needs from the Amiga runtime. Real time is a value the test sets;
// a wait's spin records its target and moves real time there. A service's loud stop returns to
// the call with its message.

#include <setjmp.h>
#include <stdint.h>
#include <string.h>

#include "runtime.h"

extern "C" uint8_t rt_chip_latch[0x50];
uint8_t rt_chip_latch[0x50];
extern "C" uint8_t g_inVbi;
uint8_t g_inVbi = 0;
extern "C" uint8_t g_inDli;
uint8_t g_inDli = 0;

static GuestTime s_real = {0, 0};
static uint32_t s_realReads = 0;
static GuestTime s_waited = {0, 0};
static uint32_t s_waits = 0;
static const char* s_stop = 0;
static jmp_buf s_jmp;

GuestTime realNow() { s_realReads++; return s_real; }

// the presenter's side of rt_present_pm: the last write it was given
static int s_pm[6];
void presentPmWrite(int line, int cycle, uint8_t reg, uint8_t value)
{
    int w[6] = {1, 0, line, cycle, reg, value};
    memcpy(s_pm, w, sizeof w);
}
void presentPmVbi(uint8_t reg, uint8_t value)
{
    int w[6] = {2, 0, 0, 0, reg, value};
    memcpy(s_pm, w, sizeof w);
}
void presentColWrite(int line, int cycle, uint8_t reg, uint8_t value)
{
    int w[6] = {3, 0, line, cycle, reg, value};
    memcpy(s_pm, w, sizeof w);
}

// the sound's side of rt_sound_audc: the last write it was given (1, its time, channel, AUDC)
static uint32_t s_snd[4];
void soundWrite(uint32_t t, uint8_t ch, uint8_t audc)
{
    uint32_t w[4] = {1, t, ch, audc};
    memcpy(s_snd, w, sizeof w);
}

// the collision model's side of rt_collide_*: the calls it was given
uint32_t rt_coll_next = 0;
int16_t rt_coll_row = -1;
static int s_coll[5];
void collideAt(int line) { s_coll[0] = 1; s_coll[1] = line; }
void collideKeep(uint16_t addr) { s_coll[2] = addr; }
void collideMark(uint16_t) {}
// the access log: clock.cpp's entries resolve it, which tests/access_log_diff.py holds
AccessEntry rt_alog[kAccessMax];
AccessEntry* rt_alog_end = rt_alog;
void accessResolve(bool) { rt_alog_end = rt_alog; }
uint8_t collideRead(uint8_t reg, int line, int cycle, const char*& why)
{
    s_coll[0] = 2; s_coll[1] = line; s_coll[2] = cycle; s_coll[3] = reg;
    why = 0;
    return 0x5A;
}
void collideClear(int line, int cycle) { s_coll[0] = 3; s_coll[1] = line; s_coll[2] = cycle; }
void collideTitleWait() {}

extern "C" void rt_stop_service(const char* what)
{
    s_stop = what;
    longjmp(s_jmp, 1);
}

extern "C" {
uint8_t rt_clock_vcount(uint32_t a5, uint32_t d6);
uint8_t rt_clock_random(uint32_t a5, uint32_t d6);
void rt_clock_wsync(uint32_t a5, uint32_t d6);
void rt_clock_vbi(uint32_t a5);
void rt_sound_audc(uint32_t a5, uint32_t regval);
uint32_t rt_clock_alley(uint32_t a5, uint32_t d6, uint32_t x, uint32_t turn);
uint32_t rt_clock_wait(uint32_t a5, uint32_t row);
uint32_t rt_clock_spin();
void rt_collide_store(uint32_t a5, uint32_t addr);
uint8_t rt_collide_read(uint32_t reg, uint32_t a5, uint32_t d6);
void rt_collide_clear(uint32_t a5, uint32_t d6);

void pace_set(uint32_t gcyc, uint16_t gfrac, uint32_t k16, uint32_t rcyc, uint16_t rfrac,
              uint8_t skctl, uint8_t in_vbi)
{
    g_guest.cyc = gcyc;
    g_guest.frac = gfrac;
    g_k16 = k16;
    s_real.cyc = rcyc;
    s_real.frac = rfrac;
    s_realReads = 0;
    rt_chip_latch[0x2F] = skctl;
    g_inVbi = in_vbi;
    g_inDli = 0;
    rt_alley_frame.hi = -0x7FFFFFFF - 1;    // guest time set anew: no alley frame (clock.cpp)
}
// the alley hook's frame (lo, hi, c0, r0), and the AUDCTL latch, for tests/clock_fast_diff.py
void pace_alley_frame(uint32_t* out) { memcpy(out, &rt_alley_frame, sizeof rt_alley_frame); }
void pace_audctl(uint8_t v) { rt_chip_latch[0x28] = v; }
uint8_t pace_skctl() { return rt_chip_latch[0x2F]; }
void pace_set_dli(uint8_t in_dli) { g_inDli = in_dli; }
// guest cyc, frac, k16, real cyc, frac, the last wait's target cyc and frac, the waits
void pace_get(uint32_t* out)
{
    out[0] = g_guest.cyc;
    out[1] = g_guest.frac;
    out[2] = g_k16;
    out[3] = s_real.cyc;
    out[4] = s_real.frac;
    out[5] = s_waited.cyc;
    out[6] = s_waited.frac;
    out[7] = s_waits;
}
void pace_paced(int on) { clockSetPaced(on != 0); }
uint32_t pace_real_reads() { return s_realReads; }
void pace_stats(uint32_t* out) { memcpy(out, &g_pace, sizeof g_pace); }
uint32_t pace_stats_size() { return sizeof g_pace; }
void pace_passes(uint32_t* out) { memcpy(out, rt_passes, sizeof rt_passes); }
void pace_delivery(uint32_t cyc, uint16_t frac)
{
    g_realAtDelivery.cyc = cyc;
    g_realAtDelivery.frac = frac;
}
void pace_scale(int32_t c, uint32_t k16, uint32_t* out)
{
    GuestTime t = timeScale(c, k16);
    out[0] = t.cyc;
    out[1] = t.frac;
}
void pace_guest_time(uint32_t a5, uint16_t d6, uint32_t* out)
{
    GuestTime t = guestTime(a5, d6);
    out[0] = t.cyc;
    out[1] = t.frac;
}
// rt_present_pm (an HPOS or SIZE write) in main code, the deferred VBI or a DLI: what it gave
// the presenter: 1 presentPmWrite or 2 presentPmVbi, then its arguments (0: none, a DLI's)
void pace_pm(uint32_t a5, uint32_t regval, uint8_t in_vbi, uint8_t in_dli, int* out)
{
    g_inVbi = in_vbi;
    g_inDli = in_dli;
    memset(s_pm, 0, sizeof s_pm);
    rt_present_pm(a5, regval);
    memcpy(out, s_pm, sizeof s_pm);
    g_inVbi = g_inDli = 0;
}
// rt_present_col (a colour write that changes the latch, in main code: entries.s passes the
// handlers' by): what it gave the presenter, 3 presentColWrite then its arguments
void pace_col(uint32_t a5, uint32_t regval, int* out)
{
    memset(s_pm, 0, sizeof s_pm);
    rt_present_col(a5, regval);
    memcpy(out, s_pm, sizeof s_pm);
}
// rt_collide_store (which 0: a5, the address), rt_collide_read (1: a5, d6, the register) and
// rt_collide_clear (2: a5, d6), in a handler or not: the stop's text or 0; out: the call the
// model was given (1 collideAt, 2 collideRead, 3 collideClear, 0 none), its line, the address or
// cycle, the register, then rt_coll_next and the value read.
const char* pace_coll(int which, uint32_t a5, uint32_t b, uint32_t c, uint8_t in_vbi,
                      uint8_t in_dli, int* out)
{
    memset(s_coll, 0, sizeof s_coll);
    s_coll[2] = -1;
    g_inVbi = in_vbi;
    g_inDli = in_dli;
    s_stop = 0;
    uint32_t v = 0;
    if (setjmp(s_jmp) == 0) {
        if (which == 0)
            rt_collide_store(a5, b);
        else if (which == 1)
            v = rt_collide_read(c, a5, b);
        else
            rt_collide_clear(a5, b);
    }
    g_inVbi = g_inDli = 0;
    memcpy(out, s_coll, 4 * sizeof(int));
    out[4] = (int)rt_coll_next;
    out[5] = (int)v;
    return s_stop;
}
// rt_sound_audc (an AUDC write into or out of volume-only) in main code, the deferred VBI or a
// DLI: what it gave the sound, as s_snd (all 0: nothing)
void pace_sound(uint32_t a5, uint32_t regval, uint8_t in_vbi, uint8_t in_dli, uint32_t* out)
{
    g_inVbi = in_vbi;
    g_inDli = in_dli;
    memset(s_snd, 0, sizeof s_snd);
    rt_sound_audc(a5, regval);
    memcpy(out, s_snd, sizeof s_snd);
    g_inVbi = g_inDli = 0;
}
// the guest time the last VBI's fold reached (g_vbiFold)
uint32_t pace_vbi_fold() { return g_vbiFold; }
uint32_t pace_coll_next() { return rt_coll_next; }
// the access log's positions of entries at these a5 (accessLines): line low, high, cycle each
void pace_access_lines(const uint32_t* a5s, int n, uint8_t* out)
{
    static AccessEntry e[64];
    static AccessLine at[64];
    for (int i = 0; i < n; i++)
        e[i].a5 = a5s[i];
    accessLines(e, n, at);
    for (int i = 0; i < n; i++) {
        out[3 * i] = at[i].line;
        out[3 * i + 1] = at[i].high;
        out[3 * i + 2] = at[i].cycle;
    }
}
void pace_coll_set_next(uint32_t v) { rt_coll_next = v; }
uint8_t pace_random_at(uint32_t cyc) { return clockRandom({cyc, 0}); }
uint8_t pace_vcount_at(uint32_t cyc) { return clockVcount({cyc, 0}); }
// The entries through a stop guard: returns the stop's text, or 0, and the value in *v.
const char* pace_call(int which, uint32_t a, uint32_t b, uint32_t c, uint32_t d, uint32_t* v)
{
    s_stop = 0;
    if (setjmp(s_jmp) == 0) {
        switch (which) {
        case 0: *v = rt_clock_vcount(a, b); break;
        case 1: *v = rt_clock_random(a, b); break;
        case 2: rt_clock_wsync(a, b); *v = 0; break;
        case 3: rt_clock_vbi(a); *v = 0; break;
        case 4: *v = rt_clock_alley(a, b, c, d); break;
        case 5:
            *v = rt_clock_wait(a, b);
            // the entry's spin: real time moves to the target, and the spin ends there
            if (rt_clock_spin()) {
                s_waited = g_spinTo;
                s_waits++;
                s_real = g_spinTo;
                if (rt_clock_spin())
                    rt_stop_service("rt_clock_spin: not done at its target");
            }
            break;
        }
    }
    return s_stop;
}
}
void presentPmWait() {}
