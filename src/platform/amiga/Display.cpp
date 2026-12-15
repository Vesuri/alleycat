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
// The chip block (O19): on the direct path the planes the presenter converts into, which the
// lists show, then each list's own planes for its HSCROL lines; on the copy path each list's own
// planes for every line; then the copper lists, each list's sprite blocks, the blank list and its
// empty block.
uint32_t chipSize(bool direct)
{
    uint32_t own = direct ? 3 * kPresentOwnPlane : kPlanesSize;
    return (direct ? kPlanesSize : 0) + kPresentLists * (own + kCopperSize + kSpritesSize) +
           kBlankWords * 2 + 4;
}
// The A500's slow memory ($C00000-$D7FFFF) is on the chip bus: Exec lists it as fast memory, but a
// conversion there costs what one in chip memory does.
bool onChipBus(const void* a)
{
    return (uint32_t)a >= 0xC00000 && (uint32_t)a < 0xD80000;
}
uint8_t* s_chip = 0;
uint32_t s_chipSize = 0;
uint8_t* s_fast = 0;
uint16_t* s_blank = 0;

}  // namespace

bool displayAlloc()
{
    // the copy path where there is fast memory off the chip bus and its chip block fits (the
    // 68030 converts into fast memory faster than into chip memory, O19), else the direct path
    s_fast = (uint8_t*)AllocMem(kPlanesSize, MEMF_FAST | MEMF_CLEAR);
    if (s_fast && onChipBus(s_fast)) {
        FreeMem(s_fast, kPlanesSize);
        s_fast = 0;
    }
    if (s_fast) {
        s_chipSize = chipSize(false);
        s_chip = (uint8_t*)AllocMem(s_chipSize, MEMF_CHIP | MEMF_CLEAR);
        if (!s_chip) {
            FreeMem(s_fast, kPlanesSize);
            s_fast = 0;
        }
    }
    if (!s_fast) {
        s_chipSize = chipSize(true);
        s_chip = (uint8_t*)AllocMem(s_chipSize, MEMF_CHIP | MEMF_CLEAR);
        if (!s_chip)
            return false;
    }
    uint8_t* own = s_chip;
    if (s_fast) {
        g_present.planes = s_fast;
        g_present.planesChip = (uint32_t)s_fast;
        g_present.ownLines = kPresentLines;
    } else {
        g_present.planes = s_chip;
        g_present.planesChip = (uint32_t)s_chip;
        g_present.ownLines = kPresentOwnLines;
        own += kPlanesSize;
    }
    const uint32_t ownSize = 3 * (uint32_t)g_present.ownLines * kPresentBytes;
    for (int i = 0; i < kPresentLists; i++) {
        g_present.listPlanes[i] = own + i * ownSize;
        g_present.listPlanesChip[i] = (uint32_t)g_present.listPlanes[i];
    }
    uint8_t* copper = own + kPresentLists * ownSize;
    for (int i = 0; i < kPresentLists; i++) {
        g_present.copper[i] = (uint16_t*)(copper + i * kCopperSize);
        g_present.copperChip[i] = (uint32_t)g_present.copper[i];
    }
    uint8_t* sprites = copper + kPresentLists * kCopperSize;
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
        FreeMem(s_chip, s_chipSize);
    s_chip = 0;
    if (s_fast)
        FreeMem(s_fast, kPlanesSize);
    s_fast = 0;
}
