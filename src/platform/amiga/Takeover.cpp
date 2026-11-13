// Taking the machine from the OS and giving it back (docs/runtime.md, "Takeover"). The plumbing
// of Rescue on Fractalus's PlatformAmiga::run() (docs/donor-changes.md): the View, the copper's
// start-up list, DMACON and INTENA saved before the first write to any of them, multitasking
// off; and the restore in the reverse order. Changed from the donor: the level-3 autovector
// itself is replaced, not exec's VERTB vector, because the VBI delivery needs the interrupt's
// own frame (entries.s, rt_level3).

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

volatile uint32_t g_vbiCount = 0;

extern "C" void rt_level3();

static struct View* s_savedView = 0;
static uint32_t* s_osCopperList = 0;
static uint16_t s_savedDmacon = 0;
static uint16_t s_savedIntena = 0;
static void** s_level3 = 0;            // the level-3 autovector: VBR + $6C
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

bool takeover()
{
    GfxBase = (struct GfxBase*)OpenLibrary((CONST_STRPTR) "graphics.library", 0);
    if (!GfxBase)
        return false;
    s_savedView = GfxBase->ActiView;
    s_osCopperList = (uint32_t*)GfxBase->copinit;
    s_savedDmacon = AmigaHardware::enabledDMAChannels();
    s_savedIntena = AmigaHardware::enabledInterrupts();

    LoadView(NULL);
    WaitTOF();
    WaitTOF();

    // No copper, bitplanes or sprites: the border colour only, until the presenter (item 17).
    AmigaHardware::setDMAChannels(DMAF_RASTER | DMAF_SPRITE | DMAF_COPPER, false);
    // Nothing here consumes blit-done or the copper's interrupt; drop latched requests so the
    // restore cannot fire one.
    AmigaHardware::setInterrupts(INTF_BLIT | INTF_COPER, false);
    AmigaHardware::clearInterruptRequests(INTF_BLIT | INTF_COPER);
    *color00Pointer = 0x000;

    s_level3 = level3Vector();
    Disable();
    s_savedLevel3 = *s_level3;
    *s_level3 = (void*)rt_level3;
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
        // 1. Our VBI off; 2. our display off; 3. the copper back on the OS's start-up list, run
        // at once (copinit restores the display registers; BPLCON3 by hand); 4. the level-3
        // autovector back before VERTB is enabled again; 5. DMA and interrupt enables as they
        // were; 6. multitasking and the View.
        AmigaHardware::setInterrupts(INTF_VERTB, false);
        AmigaHardware::clearInterruptRequests(INTF_VERTB);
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
