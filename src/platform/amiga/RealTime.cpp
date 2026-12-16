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
// A frame is 29,868 machine cycles. A colour clock, in units of 1/65536, is 29,868 / 71,051 of one
// on PAL, 29,868 / 59,833 on NTSC (a line's 227 and every other line's one more), rounded down so
// that the frame's last clock stays short of the next frame (DERIVED)
const uint16_t kFrame = 29868;
const uint16_t kCck16Pal = 27549, kCck16Ntsc = 32715;

struct BeamLines {
    uint32_t at[512];
    constexpr explicit BeamLines(bool ntsc) : at{} {
        for (uint32_t v = 0; v < 512; v++)
            at[v] = (v * kLineCck + (ntsc ? v >> 1 : 0)) * (ntsc ? kCck16Ntsc : kCck16Pal);
    }
};
constexpr BeamLines kBeamPal(false), kBeamNtsc(true);

constexpr GuestTime beamTime(uint32_t n, uint32_t vp, uint16_t req, uint16_t frameLines,
                             bool ntsc)
{
    uint16_t v = (uint16_t)((vp >> 8) & 0x1FF);
    if ((req & 0x0020) && v < frameLines / 2u)
        n++;
    uint16_t rate = ntsc ? kCck16Ntsc : kCck16Pal;
    uint32_t fine = (ntsc ? kBeamNtsc : kBeamPal).at[v] + (uint32_t)(uint8_t)vp * rate;
    uint32_t whole = (uint32_t)(uint16_t)n * kFrame;
    if (n >> 16)
        whole += ((uint32_t)(uint16_t)(n >> 16) * kFrame) << 16;
    return {whole + (fine >> 16), (uint16_t)fine};
}

// Check the packed beam inputs at the pending-VERTB cutoff, at the last PAL
// line (cck above 65535), and on odd NTSC lines and frame-count wrap.
constexpr bool beamMatches(uint32_t n, uint32_t vp, bool pending, bool ntsc,
                           uint32_t wantFrame, uint32_t wantCck)
{
    GuestTime got = beamTime(n, vp, pending ? 0x20 : 0, ntsc ? 263 : 313, ntsc);
    unsigned long long expected = wantFrame * (29868ull << 16) +
                                  wantCck * (ntsc ? 32715ull : 27549ull);
    return got.cyc == (uint32_t)(expected >> 16) && got.frac == (uint16_t)expected;
}
static_assert(beamMatches(65535, (155 << 8) | 226, true, false, 65536, 155 * 227 + 226) &&
              beamMatches(65535, (156 << 8) | 226, true, false, 65535, 156 * 227 + 226) &&
              beamMatches(65536, (312 << 8) | 226, false, false, 65536, 312 * 227 + 226) &&
              beamMatches(0xFFFFFFFFu, (3 << 8) | 12, true, true, 0, 3 * 227 + 1 + 12) &&
              beamMatches(0x80000000u, (262 << 8) | 226, true, true, 0x80000000u,
                          262 * 227 + 131 + 226), "real time from the packed beam position");

}  // namespace

GuestTime realNow()
{
    bool on = *kIntenar & 0x4000;
    if (on)
        *kIntena = 0x4000;
    uint32_t n = g_vbiCount;
    uint32_t vp = *kVposr;
    uint16_t req = *kIntreqr;
    if (on)
        *kIntena = 0xC000;
    // the cycles wrap at 2^32 (40 minutes), as guest time's do: only differences matter
    return beamTime(n, vp, req, g_frameLines, g_ntsc);
}
