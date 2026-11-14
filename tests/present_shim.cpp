// The presenter built for the host (make test-present, tests/present_diff.py): what
// src/runtime/present.cpp needs from the Amiga runtime. The guest memory, the marks and the chip
// latch are plain arrays the test fills; the planes and the copper lists are host buffers at
// stand-in chip addresses, which tools/copper_decode.py reads back as the A500 check reads the
// Amiga's.

#include <stdint.h>
#include <string.h>

#include "runtime.h"

extern "C" uint8_t rt_chip_latch[0x50];
uint8_t rt_chip_latch[0x50];
alignas(4) static uint8_t s_guest[0x10000];     // long-aligned, as AllocMem gives it (collide.cpp)
uint8_t* rt_guest = s_guest;
extern "C" uint8_t rt_dirty[0x2000];
alignas(4) uint8_t rt_dirty[0x2000];

static uint8_t s_planes[3 * kPresentPlane];
static uint16_t s_copper[kPresentLists][kPresentCopperWords];
static uint16_t s_sprites[kPresentLists][kPresentSprites * kPresentSpriteWords];

extern "C" void rt_stop_service(const char*) { __builtin_trap(); }

extern "C" {
// the stand-in chip addresses
extern const uint32_t present_planes_chip = 0x20000;
extern const uint32_t present_copper_chip[kPresentLists] = {0x10000, 0x14000, 0x18000};
extern const uint32_t present_sprites_chip[kPresentLists] = {0x30000, 0x34000, 0x38000};

void present_init()
{
    g_present.planes = s_planes;
    g_present.planesChip = present_planes_chip;
    for (int i = 0; i < kPresentLists; i++) {
        g_present.copper[i] = s_copper[i];
        g_present.copperChip[i] = present_copper_chip[i];
        g_present.sprites[i] = s_sprites[i];
        g_present.spritesChip[i] = present_sprites_chip[i];
    }
}
void present_memory(const uint8_t* ram, int markAll)
{
    memcpy(s_guest, ram, sizeof s_guest);
    if (markAll)
        memset(rt_dirty, 0xFF, sizeof rt_dirty);
}
void present_mark(uint16_t a) { rt_dirty[a >> 3] = 0xFF; }
uint8_t present_marked(uint16_t a) { return rt_dirty[a >> 3]; }
void present_top(const uint8_t* latch)
{
    memcpy(rt_chip_latch, latch, sizeof rt_chip_latch);
    rt_present_top();
}
void present_dli(const uint8_t* latch)
{
    memcpy(rt_chip_latch, latch, sizeof rt_chip_latch);
    rt_present_dli();
}
const char* present_frame(int list)
{
    presentSwap();
    return presentFrame(list);
}
// an HPOS or SIZE write into the frame being collected (presentPmWrite)
void present_pm_write(int dli, int line, int cycle, int reg, int value)
{
    presentPmWrite((uint8_t)dli, line, cycle, (uint8_t)reg, (uint8_t)value);
}
// the sprites alone, with the DLIs at the lines given (presentSpritesFor)
const char* present_sprites_for(int list, const uint8_t* lines, int n)
{
    presentSwap();
    return presentSpritesFor(list, lines, n);
}
const uint8_t* present_planes() { return s_planes; }
const uint16_t* present_copper(int list) { return s_copper[list]; }
const uint16_t* present_sprites(int list) { return s_sprites[list]; }
// frames, converted, changes, dlis, copper words of list 0 and 1, recoloured, unchanged, sprite
// lines, SPRxPOS moves, the most MOVEs after a WAIT
void present_stats(uint32_t* out)
{
    out[0] = g_presentStats.frames;
    out[1] = g_presentStats.converted;
    out[2] = g_presentStats.changes;
    out[3] = g_presentStats.dlis;
    out[4] = g_presentStats.copperWords[0];
    out[5] = g_presentStats.copperWords[1];
    out[6] = g_presentStats.recoloured;
    out[7] = g_presentStats.unchanged;
    out[8] = g_presentStats.spriteLines;
    out[9] = g_presentStats.positions;
    out[10] = g_presentStats.lineMoves;
}
// change i: its line, then its colour bytes (kPresentColours)
void present_change(int i, uint8_t* out)
{
    out[0] = g_presentChanges[i].line;
    memcpy(out + 1, g_presentChanges[i].colour, kPresentColours);
}
}
