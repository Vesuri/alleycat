// The keeps built for the host (make test-present, tests/keep_diff.py): what src/runtime/keep.cpp
// needs from the Amiga runtime. The guest memory and the translator's tables are plain arrays the
// test fills; a loud stop returns to the call that met it with its text; the presenter's screen
// keep is counted, and marks its byte done as if every line showing it were fetched
// (present_diff.py holds the mode lines kept). rt_keep_store's evaluation at a full list is
// the test's own (keep_store's "full").

#include <setjmp.h>
#include <stdint.h>
#include <string.h>

#include "runtime.h"

alignas(4) static uint8_t s_guest[0x10000];
uint8_t* rt_guest = s_guest;
extern "C" {
uint8_t g_inVbi = 0, g_inDli = 0;
struct KeepRange {
    uint16_t first, last;
};
KeepRange keep_read_ranges[1024];
uint16_t keep_read_count = 0;
KeepRange keep_screen_ranges[16];
uint16_t keep_screen_count = 0;
}

static jmp_buf s_stop;
static const char* s_why = 0;
static uint32_t s_screen = 0;

extern "C" void rt_stop_service(const char* what)
{
    s_why = what;
    longjmp(s_stop, 1);
}
void clockLine(uint32_t, uint16_t, int& line, int& cycle) { line = cycle = 0; }
void dliEvalTo(int, int) {}             // rt_keep_store's, which the test does itself
void dliTableStore(uint16_t) {}         // keepStore's mark of the table records (dlieval.cpp)
bool presentScreenShown(uint16_t) { return true; }
void presentScreenStore(uint16_t addr, uint16_t)
{
    s_screen++;
    keepDone(addr);
}

#define GUARD(body)              \
    do {                         \
        s_why = 0;               \
        if (setjmp(s_stop) == 0) \
            body;                \
    } while (0)

extern "C" {
uint8_t* keep_guest() { return s_guest; }
void keep_ranges(const uint16_t* reads, int nreads, const uint16_t* screen, int nscreen)
{
    for (int i = 0; i < nreads; i++)
        keep_read_ranges[i] = {reads[2 * i], reads[2 * i + 1]};
    keep_read_count = (uint16_t)nreads;
    for (int i = 0; i < nscreen; i++)
        keep_screen_ranges[i] = {screen[2 * i], screen[2 * i + 1]};
    keep_screen_count = (uint16_t)nscreen;
}
// each returns 0, or the loud stop's text
const char* keep_init()
{
    const char* r = 0;
    GUARD(r = keepInit());
    return s_why ? s_why : r;
}
// "full": the list is full, nothing done (rt_keep_store then evaluates the DLIs due)
const char* keep_store(int addr, int line, int cycle)
{
    bool ok = true;
    GUARD(ok = keepStore((uint16_t)addr, line, cycle));
    return s_why ? s_why : ok ? 0 : "full";
}
// keep_store, and the store's position keepStore gives back (rt_keep_store evaluates to it)
const char* keep_store_at(int addr, int line, int cycle, int* l, int* c)
{
    bool ok = true;
    *l = line;
    *c = cycle;
    GUARD(ok = keepStore((uint16_t)addr, *l, *c));
    return s_why ? s_why : ok ? 0 : "full";
}
const char* keep_evaluated(int next)
{
    GUARD(keepEvaluated(next));
    return s_why;
}
const char* keep_swap_to(int line)
{
    GUARD(keepSwapTo(line));
    return s_why;
}
const char* keep_swap_out()
{
    GUARD(keepSwapOut());
    return s_why;
}
const char* keep_frame(const uint8_t* lines, int n)
{
    GUARD(keepFrame(lines, n));
    return s_why;
}
int keep_after(int line, int* l, int* c) { return keepAfter(line, *l, *c); }
int keep_reads(int addr) { return keepReads((uint16_t)addr); }
int keep_map(int addr) { return (rt_keep_map[addr >> 3] >> (addr & 7)) & 1; }
const uint8_t* keep_map_bytes() { return rt_keep_map; }
uint32_t keep_stat(int k)
{
    return k == 0 ? g_keepStats.calls : k == 1 ? g_keepStats.kept : k == 2 ? g_keepStats.back : s_screen;
}
}
