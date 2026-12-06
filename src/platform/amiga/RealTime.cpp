// Real time on the A500, in NTSC machine cycles (docs/runtime.md, "Pacing"): the vertical blanks
// counted since the takeover (g_vbiCount, entries.s rt_level3) and the beam's position in the
// frame (VPOSR and VHPOSR, in colour clocks). Each frame counts as one NTSC frame, 29,868 machine
// cycles (O6): the game takes an NTSC frame's step every displayed frame, at 5/6 of its NTSC
// speed on PAL (313 lines of 227 colour clocks without interlace) and at its speed on NTSC (263
// lines of 227.5, the long frame, 0.16% longer than the Atari's).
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
// x 65536: a frame, an NTSC frame's 29,868 machine cycles; a colour clock, 29,868 / 71,051 of one
// on PAL, 29,868 / 59,833 on NTSC (a line's 227 and every other line's one more), rounded down so
// that the frame's last clock stays short of the next frame (DERIVED)
const uint32_t kFrame16 = 29868u << 16;
const uint32_t kCck16Pal = 27549, kCck16Ntsc = 32715;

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
    if ((req & 0x0020) && v < g_frameLines / 2u)
        n++;
    uint32_t cck = mul16((uint16_t)v, kLineCck) + h;
    if (g_ntsc)
        cck += v >> 1;
    // the cycles wrap at 2^32 (40 minutes), as guest time's do: only differences matter
    return timeAdd(timeScale((int32_t)n, kFrame16),
                   timeScale((int32_t)cck, g_ntsc ? kCck16Ntsc : kCck16Pal));
}
