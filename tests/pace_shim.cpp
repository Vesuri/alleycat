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
static GuestTime s_waited = {0, 0};
static uint32_t s_waits = 0;
static const char* s_stop = 0;
static jmp_buf s_jmp;

GuestTime realNow() { return s_real; }

// the presenter's side of rt_present_pm: the last write it was given
static int s_pm[6];
void presentPmWrite(uint8_t dli, int line, int cycle, uint8_t reg, uint8_t value)
{
    int w[6] = {1, dli, line, cycle, reg, value};
    memcpy(s_pm, w, sizeof w);
}
void presentPmHandler(bool dli, uint8_t reg, uint8_t value)
{
    int w[6] = {2, dli, 0, 0, reg, value};
    memcpy(s_pm, w, sizeof w);
}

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
uint32_t rt_clock_alley(uint32_t a5, uint32_t d6, uint32_t x, uint32_t turn);
uint32_t rt_clock_wait(uint32_t a5, uint32_t row);
uint32_t rt_clock_spin();

void pace_set(uint32_t gcyc, uint16_t gfrac, uint32_t k16, uint32_t rcyc, uint16_t rfrac,
              uint8_t skctl, uint8_t in_vbi)
{
    g_guest.cyc = gcyc;
    g_guest.frac = gfrac;
    g_k16 = k16;
    s_real.cyc = rcyc;
    s_real.frac = rfrac;
    rt_chip_latch[0x2F] = skctl;
    g_inVbi = in_vbi;
}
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
void pace_stats(uint32_t* out) { memcpy(out, &g_pace, sizeof g_pace); }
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
// rt_present_pm (an HPOS or SIZE write) in main code, the deferred VBI or a DLI: what it gave
// the presenter: 1 presentPmWrite or 2 presentPmHandler, then its arguments
void pace_pm(uint32_t a5, uint32_t regval, uint8_t in_vbi, uint8_t in_dli, int* out)
{
    g_inVbi = in_vbi;
    g_inDli = in_dli;
    memset(s_pm, 0, sizeof s_pm);
    rt_present_pm(a5, regval);
    memcpy(out, s_pm, sizeof s_pm);
    g_inVbi = g_inDli = 0;
}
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
