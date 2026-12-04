// Real time on the A500, in NTSC machine cycles (docs/runtime.md, "Pacing"): the vertical blanks
// counted since the takeover (g_vbiCount, entries.s rt_level3) and the beam's position in the
// frame (VPOSR and VHPOSR, in colour clocks). A PAL frame without interlace is 313 lines of 227
// colour clocks (O2), and each counts as one NTSC frame, 29,868 machine cycles (O6): the game
// takes an NTSC frame's step every 50 Hz frame, at 5/6 of its NTSC speed.
// A VERTB that is pending but not yet counted (the read masks the VBI, or the delivery has not
// run yet) counts when the beam is already in the new frame.

#include "runtime.h"
#include "Takeover.h"

namespace {

volatile uint16_t* const kIntena = (volatile uint16_t*)0xDFF09A;
volatile uint16_t* const kIntenar = (volatile uint16_t*)0xDFF01C;
volatile uint16_t* const kIntreqr = (volatile uint16_t*)0xDFF01E;
volatile uint32_t* const kVposr = (volatile uint32_t*)0xDFF004;

const uint16_t kLineCck = 227;
const uint32_t kFrameLines = 313;
// x 65536: a frame, an NTSC frame's 29,868 machine cycles; a colour clock, 29,868 / 71,051 of
// one, rounded down so that the frame's last clock stays short of the next frame (DERIVED)
const uint32_t kFrame16 = 29868u << 16;
const uint32_t kCck16 = 27549;

}  // namespace

GuestTime realNow()
{
    bool on = *kIntenar & 0x4000;
    *kIntena = 0x4000;
    uint32_t n = g_vbiCount;
    uint32_t vp = *kVposr;
    uint16_t req = *kIntreqr;
    if (on)
        *kIntena = 0xC000;
    uint32_t v = vp >> 8 & 0x1FF, h = vp & 0xFF;
    if ((req & 0x0020) && v < kFrameLines / 2)
        n++;
    uint32_t cck = mul16((uint16_t)v, kLineCck) + h;
    // the cycles wrap at 2^32 (40 minutes), as guest time's do: only differences matter
    return timeAdd(timeScale((int32_t)n, kFrame16), timeScale((int32_t)cck, kCck16));
}
