// The VBI's and the DLIs' delivery, their C half, and the quit request (docs/runtime.md, "The
// VBI", "The DLIs", "The sound", "Input"). A DLI whose handler is a band generator is evaluated
// instead (dlieval.cpp, T17): the copper interrupts only for the others. The keyboard's IRQ is
// delivered here too, at the first VBI after the key's press that finds the interrupted I clear.
// entries.s's rt_level3 calls rt_vbi_service at every vertical blank while guest code runs, and
// rt_dli_service at every copper interrupt, which the presenter's copper list requests at a DLI's
// scanline.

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
uint32_t g_dliCount = 0;
uint32_t g_keyIrqs = 0;
// The DLI handler to run (rt_dli_service).
extern "C" const void* rt_dli_label;
const void* rt_dli_label = 0;
// The copper lists in COP1LC now and before the last change, -1 for the blank list: the copper
// runs one of them, so a frame is built into the third.
static int s_cop1lc = -1, s_before = -1;
// rt_vbi_present runs: a VBI that preempts it drops its frame (rt_vbi_service).
static bool s_presenting = false;
static volatile uint16_t* const kIntena = (volatile uint16_t*)0xDFF09A;

extern "C" uint8_t rt_chip_latch[0x50];
static const uint16_t kNmien = 0x4E;    // NMIEN's latch (chips.cpp)
static const uint16_t kIrqen = 0x2E;    // IRQEN's latch
static const uint8_t kI = 0x04;         // P's I
static const uint16_t kPokey = 0x20;    // AUDF1's latch: AUDF1, AUDC1 ... AUDC4, AUDCTL
// The voices Paula plays (Audio.cpp).
static SoundVoice s_voices[kSoundChannels];

// VPOSR and VHPOSR: the beam's line, 0-312 (0-262 on NTSC).
static inline uint16_t beamLine()
{
    uint32_t vp = *(volatile uint32_t*)0xDFF004;
    return (uint16_t)(vp >> 8 & 0x1FF);
}

// CIA-A's TOD, low byte: the vertical syncs, counted by the CIA whatever the interrupt mask.
static inline uint8_t todFrames() { return *(volatile uint8_t*)0xBFE801; }

// CIA-A PRA bit 6: the left mouse button, 0 while pressed.
static inline bool leftButton() { return !(*(volatile uint8_t*)0xBFE001 & 0x40); }

static int stop(uint16_t kind, const char* name, uint16_t guestAddr = 0)
{
    if (s_presenting)       // a stop preempting preparation or conversion cancels publication
        presentAbort();
    rt_stop.kind = kind;
    rt_stop.name = name;
    rt_stop.guestAddr = guestAddr;
    return 2;
}

// Returns 0 to go on to the presenter, 1 to run rt_vbi_out's deferred VBI first, 2 to stop
// (rt_stop holds the kind and the name; rt_level3 adds the registers and the PC).
extern "C" int rt_vbi_service()
{
    if (leftButton())
        return stop(kStopQuit, "the left mouse button");
    if (g_quitAfter && g_vbiCount >= g_quitAfter)
        return stop(kStopQuit, "QUITAFTER");
    // ANTIC's frame that ended, whatever NMIEN says: its registers are complete. The collision
    // model walks its lines that remain; then, while the presenter still runs (this VBI preempts
    // it), the frame is dropped.
    uint16_t c0 = beamLine();
    const char* why = collideFrame();
    uint16_t c1 = beamLine();
    g_collideStats.frameLines = (uint16_t)(c1 >= c0 ? c1 - c0 : c1 + g_frameLines - c0);
    if (g_collideStats.frameLines > g_collideStats.maxFrameLines)
        g_collideStats.maxFrameLines = g_collideStats.frameLines;
    if (why)
        return stop(kStopService, why);
    if (s_presenting)
        presentRestart();
    else
        presentSwap();
    // the new frame's DLIs: those of the list the copper starts now (T17)
    dliEvalBegin(s_cop1lc);
    // The joystick for the OS's VBI to read; the keyboard's IRQ, as if it came just before the
    // VBI, while IRQEN enables it (a write of IRQEN with bit 6 clear ends the request) and the
    // interrupted code has I clear (else it waits for a later VBI).
    inputPoll();
    if (rt_in_irq) {
        if (!(rt_chip_latch[kIrqen] & 0x40)) {
            rt_in_irq = 0;
        } else if (!(rt_vbi_in.p & kI)) {
            g_chipReadUnknown = 0;
            const char* k = osKeyboardIrq();
            rt_in_irq = 0;
            g_keyIrqs++;
            if (g_chipReadUnknown)
                return stop(kStopService, "the keyboard IRQ: a chip read with no value",
                            g_chipReadUnknown);
            if (k)
                return stop(kStopService, k);
        }
    }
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

// After the VBI's services and its deferred VBI, at IPL 2 (a DLI preempts it, and the VBI its
// Copper and conversions): the frame that ended, shown from the next vertical blank. Returns 0, or 2 to
// stop.
extern "C" int rt_vbi_present()
{
    // the sound first: POKEY's latch as the frame's code left it, the VBI's included
    if (g_sound.noise) {
        uint16_t s0 = beamLine();
        uint8_t changed;
        const char* why = soundUpdate(rt_chip_latch + kPokey, s_voices, changed);
        if (why)
            return stop(kStopService, why);
        if (changed)
            audioFlush(s_voices, changed);
        uint16_t s1 = beamLine();
        g_soundStats.lines = (uint16_t)(s1 >= s0 ? s1 - s0 : s1 + g_frameLines - s0);
        if (g_soundStats.lines > g_soundStats.maxLines)
            g_soundStats.maxLines = g_soundStats.lines;
    }
    if (!g_present.planes)     // no display (a program that does not start one)
        return 0;
    int list = 0;
    while (list == s_cop1lc || list == s_before)
        list++;
    uint8_t t0 = todFrames();
    uint16_t v0 = beamLine();
    s_presenting = true;
    // the copper interrupts the frame's DLIs only for a handler that is no band generator (T17)
    g_presentDliIrq = !dliEvaluates(guestRead16(0x0200));
    const char* why = presentBuild(list);
    if (!why) {
        // The new walk is complete. Copper emission reads the frozen input and touches only
        // the free list. A nested VBI restarts the other input.
        *kIntena = 0x8020;
        why = presentCopper();
        if (!why)
            presentConvert();
        // Keep the COP1LC write and its ownership change together. rt_level3 reenables VERTB.
        *kIntena = 0x0020;
    }
    s_presenting = false;
    if (why)
        return stop(kStopService, why);
    uint16_t v1 = beamLine();
    uint8_t t1 = todFrames();
    // the frames from CIA-A's TOD, which counts every vertical sync, the VBI masked or not
    int frames = (uint8_t)(t1 - t0) - (v1 < v0 ? 1 : 0);
    g_presentStats.lines = (uint16_t)(frames * g_frameLines + (v1 >= v0 ? v1 - v0 : v1 + g_frameLines - v0));
    if (g_presentStats.lines > g_presentStats.maxLines)
        g_presentStats.maxLines = g_presentStats.lines;
    if (presentReady()) {
        displayShow(list);
        g_presentStats.shown = (uint16_t)list;
        s_before = s_cop1lc;
        s_cop1lc = list;
    }
    return 0;
}

// At a copper interrupt: 0 to go back (NMIEN disables DLIs), 1 to run rt_dli_label's handler, 2
// to stop. The handler is VDSLST's, as the OS's NMI dispatch jumps through it.
extern "C" int rt_dli_service()
{
    if (!(rt_chip_latch[kNmien] & 0x80))
        return 0;
    uint16_t v = guestRead16(0x0200);
    if (dliEvaluates(v))        // a band generator: evaluated, not run here (dlieval.cpp)
        return 0;
    const void* label = guestLabel(v, kImageGame);
    if (!label)
        return stop(kStopService, "the DLI: VDSLST is no translated handler", v);
    rt_dli_label = label;
    g_dliCount++;
    return 1;
}
