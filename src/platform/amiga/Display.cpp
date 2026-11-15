// The presenter's Amiga half (docs/runtime.md, "The presenter"): its chip memory, the copper's,
// the bitplanes' and the sprites' DMA, the copper interrupt the DLIs arrive by, and COP1LC. present.cpp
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
const uint32_t kSpritesSize = kPresentSprites * kPresentSpriteWords * 2;
// the list shown until the first frame: no planes, a black border, every sprite at an empty
// block (its control words 0)
const int kBlankWords = 2 * 2 * kPresentSprites + 10;
// the planes, the copper lists, each list's sprite blocks, the blank list and its empty block
const uint32_t kChipSize = kPlanesSize + kPresentLists * (kCopperSize + kSpritesSize) +
                           kBlankWords * 2 + 4;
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
    uint8_t* sprites = s_chip + kPlanesSize + kPresentLists * kCopperSize;
    for (int i = 0; i < kPresentLists; i++) {
        g_present.sprites[i] = (uint16_t*)(sprites + i * kSpritesSize);
        g_present.spritesChip[i] = (uint32_t)g_present.sprites[i];
    }
    s_blank = (uint16_t*)(sprites + kPresentLists * kSpritesSize);
    uint32_t empty = (uint32_t)(s_blank + kBlankWords);    // a zero longword (MEMF_CLEAR)
    uint16_t* w = s_blank;
    for (int sp = 0; sp < kPresentSprites; sp++) {
        *w++ = (uint16_t)(0x120 + 4 * sp);
        *w++ = (uint16_t)(empty >> 16);
        *w++ = (uint16_t)(0x122 + 4 * sp);
        *w++ = (uint16_t)empty;
    }
    // ECSENA and BRDRBLNK, as the presenter's lists (present.cpp, emitCopper)
    const uint16_t tail[10] = {0x0100, 0x0201, 0x0106, 0x0C20, 0x0180, 0x0000,
                               0xFFFF, 0xFFFE, 0xFFFF, 0xFFFE};
    for (int i = 0; i < 10; i++)
        *w++ = tail[i];
    return true;
}

void displayStart()
{
    *kCop1lc = (uint32_t)s_blank;
    AmigaHardware::clearInterruptRequests(INTF_COPER);
    AmigaHardware::setInterrupts(INTF_COPER, true);
    AmigaHardware::setDMAChannels(DMAF_COPPER | DMAF_RASTER | DMAF_SPRITE, true);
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
