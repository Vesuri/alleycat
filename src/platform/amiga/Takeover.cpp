// Taking the machine from the OS and giving it back (docs/runtime.md, "Takeover"). The plumbing
// of Rescue on Fractalus's PlatformAmiga::run() (docs/donor-changes.md): the View, the copper's
// start-up list, DMACON and INTENA saved before the first write to any of them, the VERTB vector
// replaced, multitasking off; and the restore in the reverse order.

#include <proto/exec.h>
#include <proto/graphics.h>
#include <exec/execbase.h>
#include <exec/interrupts.h>
#include <graphics/gfxbase.h>
#include <graphics/view.h>
#include <hardware/dmabits.h>
#include <hardware/intbits.h>

#include "framework/AmigaHardware.h"
#include "framework/CopperList.h"
#include "Takeover.h"

struct GfxBase* GfxBase = 0;

volatile uint32_t g_vbiCount = 0;

static struct View* s_savedView = 0;
static uint32_t* s_osCopperList = 0;
static uint16_t s_savedDmacon = 0;
static uint16_t s_savedIntena = 0;
static struct Interrupt s_vbiNode;
static struct IntVector s_savedVertb;
static bool s_taken = false;

// exec dispatches level 3's VERTB through IntVects[INTB_VERTB] at ExecBase+144.
static_assert(__builtin_offsetof(struct ExecBase, IntVects) == 84,
              "ExecBase::IntVects moved: re-check the VERTB vector takeover");

// The whole VERTB vector, not a server in exec's chain: nothing in the takeover window needs
// graphics.library's, gameport.device's or timer.device's VERTB work. The handler clears its own
// request, which exec's chain walker would have done.
static uint32_t vbiHandler()
{
    *(volatile uint16_t*)0xDFF09Cu = (uint16_t)INTF_VERTB;
    g_vbiCount = g_vbiCount + 1;
    return 0;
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
    // Nothing here consumes blit-done; drop a latched request so the restore cannot fire one.
    AmigaHardware::setInterrupts(INTF_BLIT, false);
    AmigaHardware::clearInterruptRequests(INTF_BLIT);
    *color00Pointer = 0x000;

    s_vbiNode.is_Node.ln_Type = NT_INTERRUPT;
    s_vbiNode.is_Node.ln_Pri = 127;
    s_vbiNode.is_Node.ln_Name = (char*)"AlleyCat VBI";
    s_vbiNode.is_Data = 0;
    s_vbiNode.is_Code = (void (*)())vbiHandler;
    {
        struct IntVector* iv = &SysBase->IntVects[INTB_VERTB];
        Disable();
        s_savedVertb = *iv;
        iv->iv_Data = 0;
        iv->iv_Code = (void (*)())vbiHandler;
        iv->iv_Node = &s_vbiNode.is_Node;
        Enable();
    }
    // Wait()-free from here to the restore.
    Forbid();
    s_taken = true;
    return true;
}

void handBack()
{
    if (s_taken) {
        // 1. Our VBI off; 2. our display off; 3. the copper back on the OS's start-up list, run
        // at once (copinit restores the display registers; BPLCON3 by hand); 4. the VERTB vector
        // back before VERTB is enabled again; 5. DMA and interrupt enables as they were; 6.
        // multitasking and the View.
        AmigaHardware::setInterrupts(INTF_VERTB, false);
        AmigaHardware::clearInterruptRequests(INTF_VERTB);
        AmigaHardware::setDMAChannels(DMAF_COPPER | DMAF_RASTER | DMAF_SPRITE, false);
        const CopperList osCopperList(s_osCopperList);
        AmigaHardware::setCopperList(osCopperList, true);
        *bplcon3Pointer = 0x0c00;
        AmigaHardware::setDMAChannels(DMAF_COPPER, true);
        AmigaHardware::blitterDrain();
        Disable();
        SysBase->IntVects[INTB_VERTB] = s_savedVertb;
        Enable();
        AmigaHardware::clearInterruptRequests(INTF_BLIT);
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
