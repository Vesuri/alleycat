// Taking the machine from the OS and giving it back (docs/runtime.md, "Takeover"). The plumbing
// of Rescue on Fractalus's PlatformAmiga::run() (docs/donor-changes.md): the View, the copper's
// start-up list, DMACON and INTENA saved before the first write to any of them, multitasking
// off; and the restore in the reverse order. Changed from the donor: the level-3 autovector
// itself is replaced, not exec's VERTB vector, because the VBI delivery needs the interrupt's
// own frame (entries.s, rt_level3); and the level-1 and level-2 autovectors are wrapped
// (rt_level1, rt_level2), so that a VBI or a DLI that comes in one of exec's handlers there waits
// for the return to guest code, whose registers it needs.

#include <proto/exec.h>
#include <proto/graphics.h>
#include <exec/execbase.h>
#include <graphics/gfxbase.h>
#include <graphics/view.h>
#include <hardware/dmabits.h>
#include <hardware/intbits.h>

#include "framework/AmigaHardware.h"
#include "framework/CopperList.h"
#include "Takeover.h"

struct GfxBase* GfxBase = 0;
bool g_ntsc = false;
uint16_t g_frameLines = 313;

volatile uint32_t g_vbiCount = 0;

extern "C" void rt_level3();
extern "C" void rt_level1();
extern "C" void rt_level2();
extern "C" void* rt_os_level1;
extern "C" void* rt_os_level2;
extern "C" uint16_t rt_irq_owed;
extern "C" uint8_t rt_cpu_frames;
extern "C" uint16_t rt_pm_store_ccr[];
extern "C" uint16_t rt_keep_ccr[];

static struct View* s_savedView = 0;
static uint32_t* s_osCopperList = 0;
static uint16_t s_savedDmacon = 0;
static uint16_t s_savedIntena = 0;
static void** s_level3 = 0;            // the level-1 to level-3 autovectors: VBR + $64 to $6C
static void* s_savedLevel3 = 0;
static bool s_taken = false;

// The level-3 autovector, at $6C from the VBR, which a 68000 does not have (it is 0 there).
// Nothing in the takeover window needs exec's level-3 work: graphics.library's, gameport.device's
// and timer.device's VERTB servers, or the copper and blitter interrupts, which are off.
static void** level3Vector()
{
    uint8_t* vbr = 0;
    if (SysBase->AttnFlags & AFF_68010)
        vbr = (uint8_t*)AmigaHardware::getVBR();
    return (void**)(vbr + 0x6C);
}

// Whether the CPU caches instructions (a 68020 or later): codeWritten's work.
static bool s_codeCache = false;

void codeWritten(void* p, uint32_t n)
{
    if (s_codeCache)
        CacheClearE(p, n, CACRF_ClearI | CACRF_ClearD);
}

// The runtime's three differences between the 68000 and later CPUs: exception frames with a
// format word (entries.s's rt_level1, rt_level2), MOVE from SR privileged in user mode, where
// entries.s's rt_pm_store and rt_keep save the CCR, and the caches over the code the runtime writes
// (codeWritten). Before the guest runs; 0, or why the runtime cannot run.
const char* cpuAdapt()
{
    if (!(SysBase->AttnFlags & AFF_68010))
        return 0;
    s_codeCache = (SysBase->AttnFlags & AFF_68020) != 0;
    if (rt_pm_store_ccr[0] != 0x40E7)               // move.w sr,-(a7)
        return "rt_pm_store does not begin with MOVE from SR";
    rt_pm_store_ccr[0] = 0x42E7;                      // move.w ccr,-(a7)
    if (rt_keep_ccr[0] != 0x40E7)
        return "rt_keep does not begin with MOVE from SR";
    rt_keep_ccr[0] = 0x42E7;
    CacheClearU();
    rt_cpu_frames = 1;
    return 0;
}

bool takeover()
{
    GfxBase = (struct GfxBase*)OpenLibrary((CONST_STRPTR) "graphics.library", 0);
    if (!GfxBase)
        return false;
    g_ntsc = !(GfxBase->DisplayFlags & PAL);
    g_frameLines = g_ntsc ? 263 : 313;
    g_presentTop = g_ntsc ? kPresentTopNtsc : kPresentTopPal;
    g_soundNtsc = g_ntsc;
    s_savedView = GfxBase->ActiView;
    s_osCopperList = (uint32_t*)GfxBase->copinit;
    s_savedDmacon = AmigaHardware::enabledDMAChannels();
    s_savedIntena = AmigaHardware::enabledInterrupts();

    LoadView(NULL);
    WaitTOF();
    WaitTOF();

    // No copper, bitplanes or sprites: the border colour only, until the presenter starts
    // (Display.cpp's displayStart, after the takeover).
    AmigaHardware::setDMAChannels(DMAF_RASTER | DMAF_SPRITE | DMAF_COPPER, false);
    // Nothing here consumes blit-done, nor the copper's interrupt before the presenter starts;
    // drop latched requests so the restore cannot fire one.
    AmigaHardware::setInterrupts(INTF_BLIT | INTF_COPER, false);
    AmigaHardware::clearInterruptRequests(INTF_BLIT | INTF_COPER);
    *color00Pointer = 0x000;

    s_level3 = level3Vector();
    Disable();
    s_savedLevel3 = *s_level3;
    *s_level3 = (void*)rt_level3;
    rt_irq_owed = 0;
    rt_os_level1 = s_level3[-2];
    rt_os_level2 = s_level3[-1];
    s_level3[-2] = (void*)rt_level1;
    s_level3[-1] = (void*)rt_level2;
    Enable();
    AmigaHardware::setInterrupts(INTF_VERTB, true);
    // Wait()-free from here to the restore.
    Forbid();
    s_taken = true;
    return true;
}

void handBack()
{
    if (s_taken) {
        // 0. exec's level-1 and level-2 autovectors back; 1. our VBI and DLIs off; 2. our display off; 3. the copper back on the OS's start-up list, run
        // at once (copinit restores the display registers; BPLCON3 by hand); 4. the level-3
        // autovector back before VERTB is enabled again; 5. DMA and interrupt enables as they
        // were; 6. multitasking and the View.
        Disable();
        s_level3[-2] = rt_os_level1;
        s_level3[-1] = rt_os_level2;
        rt_irq_owed = 0;
        Enable();
        AmigaHardware::setInterrupts(INTF_VERTB | INTF_COPER, false);
        AmigaHardware::clearInterruptRequests(INTF_VERTB | INTF_COPER);
        AmigaHardware::setDMAChannels(DMAF_COPPER | DMAF_RASTER | DMAF_SPRITE, false);
        const CopperList osCopperList(s_osCopperList);
        AmigaHardware::setCopperList(osCopperList, true);
        *bplcon3Pointer = 0x0c00;
        AmigaHardware::setDMAChannels(DMAF_COPPER, true);
        AmigaHardware::blitterDrain();
        Disable();
        *s_level3 = s_savedLevel3;
        Enable();
        AmigaHardware::clearInterruptRequests(INTF_BLIT | INTF_COPER);
        AmigaHardware::setDMAChannels((uint16_t)(s_savedDmacon & (DMAF_ALL | DMAF_MASTER | DMAF_BLITHOG)), true);
        AmigaHardware::setInterrupts((uint16_t)((s_savedIntena & (uint16_t)~INTF_SETCLR) | INTF_INTEN), true);
        Permit();
        LoadView(s_savedView);
        WaitTOF();
        WaitTOF();
        s_taken = false;
    }
    if (GfxBase) {
        CloseLibrary((struct Library*)GfxBase);
        GfxBase = 0;
    }
}
