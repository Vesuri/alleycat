// The presenter built for the host (make test-present, tests/present_diff.py): what
// src/runtime/present.cpp needs from the Amiga runtime. The guest memory, the marks and the chip
// latch are plain arrays the test fills; the planes and the copper lists are host buffers at
// stand-in chip addresses, which tools/copper_decode.py reads back as the A500 check reads the
// Amiga's.

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "runtime.h"

extern "C" uint8_t rt_chip_latch[0x50];
uint8_t rt_chip_latch[0x50];
alignas(4) static uint8_t s_guest[0x10000];     // long-aligned, as AllocMem gives it (collide.cpp)
uint8_t* rt_guest = s_guest;
extern "C" uint8_t rt_dirty[0x2000];
alignas(4) uint8_t rt_dirty[0x2000];

alignas(4) static uint8_t s_planes[3 * kPresentPlane];
alignas(4) static uint8_t s_listPlanes[kPresentLists][3 * kPresentPlane];
static uint16_t s_copper[kPresentLists][kPresentCopperWords];
static uint16_t s_sprites[kPresentLists][kPresentSprites * kPresentSpriteWords];

extern "C" void rt_stop_service(const char*) { __builtin_trap(); }
// keep.cpp's, which the host checks hold apart (tests/keep_diff.py)
KeepStats g_keepStats = {};
void keepDone(uint16_t) {}

extern "C" {
// The test's synthetic display-list range. Other fixtures compare their fetched bytes.
extern const uint16_t dlist_mark_ranges[][2] = {{0x9000, 0x907F}};
extern const uint16_t dlist_mark_count = 1;
// the stand-in chip addresses
// the lists' own planes, and the planes the conversions write. The direct path (O19): the first
// list's own in another 64K page than theirs (the copper sets the pointers' high words where they
// change). The copy path (PRESENT_COPY=1 in the environment): own planes of every line, and the
// converted planes at a fast-memory address, which no copper list may point at.
uint32_t present_planes_chip[kPresentLists] = {0x4E000, 0x50000, 0x52000};
uint32_t present_converted_chip = 0x58000;
uint32_t present_own_plane = kPresentOwnPlane;
uint32_t present_copy = 0;
extern const uint32_t present_copper_chip[kPresentLists] = {0x10000, 0x14000, 0x18000};
extern const uint32_t present_sprites_chip[kPresentLists] = {0x30000, 0x34000, 0x38000};

void present_init()
{
    const char* copy = getenv("PRESENT_COPY");
    present_copy = copy && copy[0] == '1';
    g_present.ownLines = present_copy ? kPresentLines : kPresentOwnLines;
    present_own_plane = (uint32_t)g_present.ownLines * kPresentBytes;
    if (present_copy) {
        const uint32_t own[kPresentLists] = {0x40000, 0x48000, 0x50000};
        for (int i = 0; i < kPresentLists; i++)
            present_planes_chip[i] = own[i];
        present_converted_chip = 0x200000;
    }
    g_present.planes = s_planes;
    g_present.planesChip = present_converted_chip;
    for (int i = 0; i < kPresentLists; i++) {
        g_present.listPlanes[i] = s_listPlanes[i];
        g_present.listPlanesChip[i] = present_planes_chip[i];
        g_present.copper[i] = s_copper[i];
        g_present.copperChip[i] = present_copper_chip[i];
        g_present.sprites[i] = s_sprites[i];
        g_present.spritesChip[i] = present_sprites_chip[i];
    }
}
// rt_pm_store's row marks (entries.s) and a full invalidation for a frame from scratch.
void present_memory(const uint8_t* ram, int markAll)
{
    if (markAll)
        presentPmMemory();
    else if (memcmp(s_guest + 0xA300, ram + 0xA300, 0x500))
        for (int a = 0xA300; a < 0xA800; a++)
            if (s_guest[a] != ram[a]) {
                uint8_t row = (uint8_t)a;
                rt_pm_pending = row;
                rt_pm_rows[row >> 3] |= (uint8_t)(1u << (row & 7));
            }
    memcpy(s_guest, ram, sizeof s_guest);
    if (markAll)
        memset(rt_dirty, 0xFF, sizeof rt_dirty);
}
void present_mark(uint16_t a) { rt_dirty[a >> 3] = 0xFF; }
// A fixture can deliver the VBI between the PM store's entry and its byte write.
void present_pm_before_store(uint8_t row)
{
    rt_pm_pending = row;
    rt_pm_rows[row >> 3] |= (uint8_t)(1u << (row & 7));
}
void present_pm_after_store(uint16_t a, uint8_t v)
{
    s_guest[a] = v;
    present_mark(a);
}
// a pacing wait (clock.cpp's rt_clock_wait): PM memory as the pass left it
void present_pm_wait() { presentPmWait(); }
// main code's store into screen byte a at scanline `line` and `cycle` (keep.cpp's keepStore),
// before it lands: the mode lines fetched that show it keep their bytes
void present_screen_store(int a, int line, int cycle)
{
    presentScreenStore((uint16_t)a, keepPos(line, cycle));
}
// whether a mode line that shows screen byte a has not kept its bytes in this frame
int present_screen_shown(int a) { return presentScreenShown((uint16_t)a); }
uint8_t present_marked(uint16_t a) { return rt_dirty[a >> 3]; }
void present_top(const uint8_t* latch)
{
    memcpy(rt_chip_latch, latch, sizeof rt_chip_latch);
    rt_present_top();
}
// a DLI's handler: it begins with the latch as the code before it left it, at cycle x0 of its
// scanline (presentDliBegin); its steps, a write latching its value as the chip entry does
// (presentDliStep); its end (rt_present_dli)
void present_dli_begin(const uint8_t* latch, int x0)
{
    memcpy(rt_chip_latch, latch, sizeof rt_chip_latch);
    presentDliBegin((uint8_t)x0);
}
void present_dli_step(int at, int kind, int reg, int value, int cycles)
{
    if (kind == kStepWrite)
        rt_chip_latch[reg] = (uint8_t)value;
    presentDliStep((uint16_t)at, (uint8_t)kind, (uint8_t)reg, (uint8_t)value, (uint8_t)cycles);
}
void present_dli_end() { rt_present_dli(); }
void present_dli_identity(uint32_t timing, uint32_t record)
{
    PresentInput& in = presentCollecting();
    in.dliIdentity[in.dlis] = {timing, record};
}
int present_list_dlis(int list, uint8_t* out)
{
    const uint8_t* lines;
    int n = presentListDlis(list, lines);
    memcpy(out, lines, (size_t)n);
    return n;
}
void present_dli_compact(const uint8_t* records, uint16_t n)
{
    PresentInput& in = presentCollecting();
    PresentStep* out = in.step + in.nsteps;
    for (uint16_t i = 0; i < n; i++) {
        PresentStep s = {records[0], records[1], records[2], records[3]};
        records += sizeof(PresentStep);
        if (s.writeReg() != 0x4A)
            rt_chip_latch[s.writeReg()] = s.value;
        *out++ = s;
    }
    presentDliPokes(out, true);
}
const char* present_frame(int list)
{
    presentSwap();
    return presentFrame(list);
}
// a main-code HPOS or SIZE write into the frame being collected (presentPmWrite)
void present_pm_write(int line, int cycle, int reg, int value)
{
    presentPmWrite(line, cycle, (uint8_t)reg, (uint8_t)value);
}
// a main-code colour write into the frame being collected (presentColWrite)
void present_col_write(int line, int cycle, int reg, int value)
{
    presentColWrite(line, cycle, (uint8_t)reg, (uint8_t)value);
}
// the walk's lines (presentWalkLines): 262 instructions and fetches, the DLIs' lines
void present_walk_lines(const uint8_t* ir, const uint8_t* fetched, const uint8_t* dli, int n)
{
    presentWalkLines(ir, fetched, dli, n);
}
// the timing model on steps (kind, reg, value, cycles) x n from scanline `line` at cycle x0,
// with DMACTL and HSCROL in regs[0] and regs[1] (out: as the steps leave them); each step's
// line and cycle
const char* present_time_dli(int line, int x0, const uint8_t* steps, int n, uint8_t* regs,
                             uint16_t* lines, uint8_t* cycles)
{
    static PresentStep s[4096];
    if (n > 4096)
        return "present_time_dli: too many steps";
    for (int i = 0; i < n; i++) {
        s[i].kind = steps[4 * i];
        s[i].reg = steps[4 * i + 1];
        s[i].value = steps[4 * i + 2];
        s[i].cycles = steps[4 * i + 3];
    }
    return presentTimeDli(line, x0, s, n, regs[0], regs[1], lines, cycles);
}
// placeDlis through presentPmBegin (tests/place_cache_diff.py): a frame of `ndli` DLIs, each
// (first, n, x0) of the steps (kind, reg, value, cycles) x nsteps, with registers `top`, placed
// at the walk's lines present_walk_lines set; out: its bands (line, register, value) x *nbands,
// at most `room`; the stop's text, or 0
const char* present_pm_place(const uint8_t* top, const uint8_t* steps, int nsteps,
                             const uint16_t* dlis, int ndli, uint8_t* out, int room, int* nbands)
{
    static PresentInput in;
    memset(&in, 0, sizeof in);
    *nbands = 0;
    if (nsteps > kPresentDliSteps || ndli > kPresentMaxDli)
        return "present_pm_place: too many steps or DLIs";
    memcpy(in.top, top, sizeof in.top);
    for (int i = 0; i < nsteps; i++) {
        in.step[i].kind = steps[4 * i];
        in.step[i].reg = steps[4 * i + 1];
        in.step[i].value = steps[4 * i + 2];
        in.step[i].cycles = steps[4 * i + 3];
    }
    in.nsteps = (uint16_t)nsteps;
    for (int k = 0; k < ndli; k++) {
        in.dli[k].first = dlis[3 * k];
        in.dli[k].n = dlis[3 * k + 1];
        in.dli[k].x0 = (uint8_t)dlis[3 * k + 2];
    }
    in.dlis = (uint8_t)ndli;
    const char* why = presentPmBegin(in);
    if (why)
        return why;
    int n;
    const uint8_t* b = presentPmBands(n);
    if (3 * n > room)
        return "present_pm_place: more bands than the room";
    memcpy(out, b, (size_t)(3 * n));
    *nbands = n;
    return 0;
}
// the DLIs timed and placed, those whose bands were kept, and the placements whose frame was
// the last's
void present_placed(uint32_t* out)
{
    out[0] = g_presentStats.placed;
    out[1] = g_presentStats.placedKept;
    out[2] = g_presentStats.placedFrames;
}
const uint8_t* present_planes(int list) { return s_listPlanes[list]; }
const uint8_t* present_converted() { return s_planes; }
const uint16_t* present_copper(int list) { return s_copper[list]; }
const uint16_t* present_sprites(int list) { return s_sprites[list]; }
uint32_t present_patched() { return g_copperPatched; }
// frames, converted, changes, dlis, copper words of list 0 and 1, recoloured, unchanged, sprite
// lines, SPRxPOS moves, the most MOVEs after a WAIT, DLI steps, bands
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
    out[11] = g_presentStats.steps;
    out[12] = g_presentStats.bands;
}
// change i: its line, then its colour bytes (kPresentColours)
void present_change(int i, uint8_t* out)
{
    out[0] = g_presentChanges[i].line;
    memcpy(out + 1, g_presentChanges[i].colour, kPresentColours);
}
}
