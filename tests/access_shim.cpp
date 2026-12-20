// The access log's resolution built for the host (make test-present, tests/access_log_diff.py):
// what src/runtime/accesses.cpp needs from the Amiga runtime. The guest memory is a plain array
// the test fills; a store's position is a function of its a5 (accessLines); keepLogged and
// collideStore (collideLogged's) record each call with its position and the bytes of a window
// of memory as they find it, and may store into the window themselves (a DLI's own store, made
// by a full keep list's evaluation), as the test scripts.

#include <stdint.h>
#include <string.h>

#include "runtime.h"

alignas(4) static uint8_t s_guest[0x10000];
uint8_t* rt_guest = s_guest;

static const int kCalls = 1024, kWindow = 64;
static uint32_t s_base = 0;                 // the window's first address
static int s_n = 0;
static uint32_t s_call[kCalls][3];          // kind, a5, address
static uint8_t s_seen[kCalls][kWindow];
static int16_t s_poke[kCalls][2];           // a store the call makes: window offset, byte (-1 none)

static void record(uint32_t kind, uint32_t a5, uint32_t addr)
{
    if (s_n >= kCalls)
        return;
    s_call[s_n][0] = kind;
    s_call[s_n][1] = a5;
    s_call[s_n][2] = addr;
    memcpy(s_seen[s_n], s_guest + s_base, kWindow);
    if (s_poke[s_n][0] >= 0)
        s_guest[s_base + s_poke[s_n][0]] = (uint8_t)s_poke[s_n][1];
    s_n++;
}

// a store's position from its a5, as the test's clock: any function of a5 tells the calls apart
static int lineOf(uint32_t a5) { return (int)((a5 >> 7) % 262); }
static int cycleOf(uint32_t a5) { return (int)(a5 % 114); }
void accessLines(const AccessEntry* e, int n, AccessLine* out)
{
    for (int i = 0; i < n; i++) {
        int l = lineOf(e[i].a5);
        out[i].line = (uint8_t)l;
        out[i].high = (uint8_t)(l >> 8);
        out[i].cycle = (uint8_t)cycleOf(e[i].a5);
    }
}
void keepLogged(uint16_t addr, int line, int cycle) { record(kAccessKeep, (uint32_t)(line << 8 | cycle), addr); }
void collideStore(uint16_t addr, int line) { record(kAccessPm, (uint32_t)(line << 8), addr); }

extern "C" {

void access_reset(uint32_t base, const uint8_t* mem, const int16_t* pokes)
{
    s_base = base;
    memcpy(s_guest, mem, sizeof s_guest);
    memcpy(s_poke, pokes, sizeof s_poke);
    s_n = 0;
    rt_alog_end = rt_alog;
}
// a store by main code: the entry rt_keep or rt_pm_store appends, then the store
int access_store(uint32_t kind, uint32_t a5, uint32_t addr, uint8_t v)
{
    if (rt_alog_end == rt_alog + kAccessMax)
        return 0;
    AccessEntry& e = *rt_alog_end++;
    e.a5 = a5;
    e.addr = (uint16_t)addr;
    e.before = s_guest[addr];
    e.kind = (uint8_t)kind;
    s_guest[addr] = v;
    return 1;
}
// a store by main code split at an interrupt: the entry appended, and the store landing later
int access_append(uint32_t kind, uint32_t a5, uint32_t addr)
{
    if (rt_alog_end == rt_alog + kAccessMax)
        return 0;
    AccessEntry& e = *rt_alog_end++;
    e.a5 = a5;
    e.addr = (uint16_t)addr;
    e.before = s_guest[addr];
    e.kind = (uint8_t)kind;
    return 1;
}
void access_land(uint32_t addr, uint8_t v) { s_guest[addr] = v; }
// a store with its call made at once, as before the log
void access_direct(uint32_t kind, uint32_t a5, uint32_t addr, uint8_t v)
{
    if (kind == kAccessKeep)
        keepLogged((uint16_t)addr, lineOf(a5), cycleOf(a5));
    else
        collideStore((uint16_t)addr, lineOf(a5));
    s_guest[addr] = v;
}
void access_resolve() { accessResolve(false); }
void access_resolve_interrupted() { accessResolve(true); }
int access_calls_made() { return s_n; }
uint32_t access_entry(int i) { return (uint32_t)rt_alog[i].addr << 8 | rt_alog[i].before; }
int access_pending() { return (int)(rt_alog_end - rt_alog); }
int access_calls(uint32_t* calls, uint8_t* seen)
{
    memcpy(calls, s_call, sizeof(uint32_t) * 3 * s_n);
    memcpy(seen, s_seen, (size_t)kWindow * s_n);
    return s_n;
}
const uint8_t* access_memory() { return s_guest; }
}
