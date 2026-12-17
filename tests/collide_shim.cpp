// The collision model built for the host (make test-collide, tests/collide_diff.py), with the
// presenter it takes its frame from and tests/present_shim.cpp's memory and latch: the A500's
// calls into src/runtime/collide.cpp and present.cpp, in the delivery's order.

#include <stdint.h>
#include <string.h>

#include "runtime.h"

extern "C" uint8_t rt_chip_latch[0x50];

static const char* s_why = 0;

extern "C" {
void collide_poke(int addr, int value) { rt_guest[addr & 0xFFFF] = (uint8_t)value; }
void collide_store(int addr, int line) { collideStore((uint16_t)addr, line); }
void collide_memory() { collideMemory(); }
void collide_clear(int line, int cycle) { collideClear(line, cycle); }
void collide_title_wait() { collideTitleWait(); }
// the value, or -1 with the stop's text in collide_why
int collide_read(int reg, int line, int cycle)
{
    uint8_t v = collideRead((uint8_t)reg, line, cycle, s_why);
    return s_why ? -1 : v;
}
const char* collide_why() { return s_why; }
// the vertical blank (VbiDelivery.cpp): the frame collected ends, then the next starts, with the
// walk's lines its display list gives (262 instructions and fetches) and its DLIs at `lines`
const char* collide_vbi(const uint8_t* ir, const uint8_t* fetched, const uint8_t* lines, int n)
{
    s_why = collideFrame();
    presentSwap();
    presentWalkLines(ir, fetched, lines, n);
    return s_why;
}
// the frame's registers: the top (rt_present_top)
void collide_top(const uint8_t* latch)
{
    memcpy(rt_chip_latch, latch, 0x50);
    rt_present_top();
}
// a DLI's handler: it begins with the latch as its NMI found it, at cycle x0 (presentDliBegin);
// its steps (presentDliStep); its end (rt_present_dli)
void collide_dli_begin(const uint8_t* latch, int x0)
{
    memcpy(rt_chip_latch, latch, 0x50);
    presentDliBegin((uint8_t)x0);
}
void collide_dli_step(int at, int kind, int reg, int value, int cycles)
{
    presentDliStep((uint16_t)at, (uint8_t)kind, (uint8_t)reg, (uint8_t)value, (uint8_t)cycles);
}
void collide_dli_end() { rt_present_dli(); }
// a main-code HPOS or SIZE write at line and cycle (presentPmWrite); the deferred VBI's
// (presentPmVbi)
void collide_pm(int line, int cycle, int reg, int value)
{
    presentPmWrite(line, cycle, (uint8_t)reg, (uint8_t)value);
}
void collide_pm_vbi(int reg, int value) { presentPmVbi((uint8_t)reg, (uint8_t)value); }
// reads, clears, PM bytes kept, lines tested with a player on them
void collide_stats(uint32_t* out)
{
    out[0] = g_collideStats.reads;
    out[1] = g_collideStats.clears;
    out[2] = g_collideStats.late;
    out[3] = g_collideStats.lines;
}
}
