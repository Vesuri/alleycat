// The VBI delivery's C half and the quit request (docs/runtime.md, "The VBI"). entries.s's
// rt_level3 calls rt_vbi_service at every vertical blank while guest code runs.

#include <proto/dos.h>

#include "runtime.h"
#include "Takeover.h"

// The interrupted A, X, Y and P (of P, D and I), written by rt_level3.
extern "C" OsRegs rt_vbi_in;
// The deferred VBI to run: its label and the registers and flags it starts with.
struct VbiRun {
    const void* label;
    OsRegs regs;
};
extern "C" VbiRun rt_vbi_out;
OsRegs rt_vbi_in;
VbiRun rt_vbi_out;

uint32_t g_quitAfter = 0;

extern "C" uint8_t rt_chip_latch[0x50];
static const uint16_t kNmien = 0x4E;    // NMIEN's latch (chips.cpp)

// CIA-A PRA bit 6: the left mouse button, 0 while pressed.
static inline bool leftButton() { return !(*(volatile uint8_t*)0xBFE001 & 0x40); }

static int stop(uint16_t kind, const char* name, uint16_t guestAddr = 0)
{
    rt_stop.kind = kind;
    rt_stop.name = name;
    rt_stop.guestAddr = guestAddr;
    return 2;
}

// Returns 0 to go back to the interrupted code, 1 to run rt_vbi_out's deferred VBI first, 2 to
// stop (rt_stop holds the kind and the name; rt_level3 adds the registers and the PC).
extern "C" int rt_vbi_service()
{
    if (leftButton())
        return stop(kStopQuit, "the left mouse button");
    if (g_quitAfter && g_vbiCount >= g_quitAfter)
        return stop(kStopQuit, "QUITAFTER");
    // NMIEN bit 6 enables the VBI's NMI.
    if (!(rt_chip_latch[kNmien] & 0x40))
        return 0;
    VbiResult r;
    g_chipReadUnknown = 0;
    osVbi(rt_vbi_in, r);
    if (g_chipReadUnknown)
        return stop(kStopService, "the VBI service: a chip read with no value", g_chipReadUnknown);
    if (r.stop)
        return stop(kStopService, r.stop);
    if (!r.handler)
        return 0;
    const void* label = guestLabel(r.handler, kImageGame);
    if (!label)
        return stop(kStopService, "the VBI service: VVBLKD is no translated handler", r.handler);
    rt_vbi_out.label = label;
    rt_vbi_out.regs = r.regs;
    return 1;
}
