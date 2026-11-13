// The presenter's Amiga half (docs/runtime.md, "The presenter"): its chip memory, the copper's
// and the bitplanes' DMA, the copper interrupt the DLIs arrive by, and COP1LC. present.cpp
// builds the frames; the VBI delivery shows each (VbiDelivery.cpp).

#include <proto/exec.h>
#include <exec/memory.h>
#include <hardware/dmabits.h>
#include <hardware/intbits.h>

#include "framework/AmigaHardware.h"
#include "runtime.h"
#include "Takeover.h"

namespace {

volatile uint32_t* const kCop1lc = (volatile uint32_t*)0xDFF080;

const uint32_t kPlanesSize = 3 * kPresentPlane;
const uint32_t kCopperSize = kPresentCopperWords * 2;
// the planes, the copper lists, and the list shown until the first frame: no planes, a black
// border
const uint32_t kChipSize = kPlanesSize + kPresentLists * kCopperSize + 16;
uint8_t* s_chip = 0;
uint16_t* s_blank = 0;

}  // namespace

bool displayAlloc()
{
    s_chip = (uint8_t*)AllocMem(kChipSize, MEMF_CHIP | MEMF_CLEAR);
    if (!s_chip)
        return false;
    g_present.planes = s_chip;
    g_present.planesChip = (uint32_t)s_chip;
    for (int i = 0; i < kPresentLists; i++) {
        g_present.copper[i] = (uint16_t*)(s_chip + kPlanesSize + i * kCopperSize);
        g_present.copperChip[i] = (uint32_t)g_present.copper[i];
    }
    s_blank = (uint16_t*)(s_chip + kPlanesSize + kPresentLists * kCopperSize);
    const uint16_t blank[8] = {0x0100, 0x0200, 0x0180, 0x0000, 0xFFFF, 0xFFFE, 0xFFFF, 0xFFFE};
    for (int i = 0; i < 8; i++)
        s_blank[i] = blank[i];
    return true;
}

void displayStart()
{
    *kCop1lc = (uint32_t)s_blank;
    AmigaHardware::clearInterruptRequests(INTF_COPER);
    AmigaHardware::setInterrupts(INTF_COPER, true);
    AmigaHardware::setDMAChannels(DMAF_COPPER | DMAF_RASTER, true);
}

void displayShow(int list)
{
    *kCop1lc = g_present.copperChip[list];
}

void displayFree()
{
    if (s_chip)
        FreeMem(s_chip, kChipSize);
    s_chip = 0;
}
