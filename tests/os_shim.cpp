// The runtime's OS services built for the host (make test-os, tests/os_diff.py): what
// src/runtime/vbi.cpp needs from the Amiga runtime, over a plain 64 KB guest memory. Chip reads
// come from a table the test fills; chip reads and writes are logged in order; a service's loud
// stop returns to the call with its message.

#include <setjmp.h>
#include <stdint.h>
#include <string.h>

#include "runtime.h"

static uint8_t s_mem[0x10000];
extern "C" uint8_t* rt_guest;
extern "C" uint8_t rt_dirty[0x2000];
uint8_t* rt_guest = s_mem;
uint8_t rt_dirty[0x2000];
uint16_t g_chipReadUnknown = 0;

static uint8_t s_reads[0x800];
static uint16_t s_logAddr[256];
static int16_t s_logValue[256];        // -1 for a read
static int s_log = 0;
static jmp_buf s_stopJmp;
static const char* s_stop = 0;

static void logAccess(uint16_t a, int v)
{
    if (s_log < 256) {
        s_logAddr[s_log] = a;
        s_logValue[s_log] = (int16_t)v;
    }
    s_log++;
}

uint8_t chipRead(uint16_t a)
{
    logAccess(a, -1);
    return (a >= 0xD000 && a < 0xD800) ? s_reads[a - 0xD000] : 0xFF;
}

void chipWrite(uint16_t a, uint8_t v) { logAccess(a, v); }

extern "C" void rt_stop_service(const char* what)
{
    s_stop = what;
    longjmp(s_stopJmp, 1);
}

extern "C" {
uint8_t* os_mem() { return s_mem; }
void os_set_reads(const uint8_t* t) { memcpy(s_reads, t, sizeof s_reads); }
// The log of the last call: n entries; addresses and values (-1 for a read).
int os_log(uint16_t* addr, int16_t* value, int max)
{
    int n = s_log < 256 ? s_log : 256;
    for (int i = 0; i < n && i < max; i++) {
        addr[i] = s_logAddr[i];
        value[i] = s_logValue[i];
    }
    return s_log;
}
// osVbi: regs = A X Y P in, A X Y P out; returns the handler (0 for XITVBV) and the stop, if any.
uint16_t os_vbi(uint8_t* regs, const char** stop)
{
    s_log = 0;
    OsRegs in = {regs[0], regs[1], regs[2], regs[3]};
    VbiResult r;
    osVbi(in, r);
    regs[4] = r.regs.a;
    regs[5] = r.regs.x;
    regs[6] = r.regs.y;
    regs[7] = r.regs.p;
    *stop = r.stop;
    return r.handler;
}
// osKeyboardIrq: returns the stop, if any.
const char* os_kbd()
{
    s_log = 0;
    return osKeyboardIrq();
}
// osSetvbv: regs = A X Y P, updated; returns the stop, if any.
const char* os_setvbv(uint8_t* regs)
{
    s_log = 0;
    s_stop = 0;
    OsRegs r = {regs[0], regs[1], regs[2], regs[3]};
    if (setjmp(s_stopJmp) == 0) {
        osSetvbv(r);
        regs[0] = r.a;
        regs[1] = r.x;
        regs[2] = r.y;
        regs[3] = r.p;
    }
    return s_stop;
}
}
