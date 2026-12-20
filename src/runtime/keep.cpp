// The keeps (docs/translator-design.md T17 point 4, docs/runtime.md "The keeps"): the DLIs
// evaluated as band generators read memory as of their own scanline, and the presenter converts
// each mode line from its screen bytes as of its fetch, though both run after main code has run
// on in the frame.
//
// Before main code's store that may reach the DLIs' read set or a screen range (the translator's
// rt_keep calls, the tables keep_read_ranges and keep_screen_ranges), entries.s's rt_keep tests
// the byte's bit in rt_keep_map, which has the read set and the screen bytes but those done for
// the frame (a screen byte whose mode lines are kept), and calls rt_keep_store with the guest
// time:
// - a byte of the read set: a store to it keeps the byte it replaces and the store's frame
//   position (its scanline and cycle from the VBI that starts the frame, no earlier than the
//   frame's last keep's, so the list stays in order), where some DLI of the frame may read the
//   byte before it: a store after a DLI's start, the byte's first since the latest DLI start (a
//   DLI reads the byte its first later store replaces). Not the frame's first store only: the
//   game stores some bytes twice in a frame (MEASURED, tests/keep_diff.py: random-121's $98E4 at
//   lines 43 and 245 of one frame, its DLI at line 95 between them). The frame's DLI starts come
//   from the display list the copper starts at the VBI (keepFrame), and the list holds at most
//   a byte for each of them: main code's loops store many read-set bytes in a frame (MEASURED,
//   make test-amiga: more than 256 on the loading screen, which has no DLI, on the 68060). A
//   store after only DLIs already evaluated (an access's, dliEvalTo) keeps nothing, and each
//   evaluation drops the kept bytes no later DLI needs (keepEvaluated). A full list evaluates
//   the DLIs before the store's position, which then needs no keep (MEASURED, the a1200-030
//   setup: the title's fire button stores more than 256 read-set bytes after its first DLI's
//   start); the position is never before the frame's last keep's, so a guest clock already in
//   the next frame before the VBI stores after all the frame's DLIs (MEASURED, the a1200-030
//   setup, before the rule: the title again after game over, on tools/atari800/random_tape.py's
//   tape 109 3000);
// - a screen byte: the mode lines that show it and that ANTIC has fetched (their first scanline's
//   cycle 28 reached) keep their bytes as of now, before the store (presentScreenStore), and the
//   frame's build converts them from those.
// A DLI at scanline L is evaluated with memory as of its start (L's kPresentDliX0): each byte
// with a store after it holds the byte before the first such store (keepSwapTo puts the kept
// bytes back, the latest first), and memory as main code left it after the evaluation
// (keepSwapOut, the earliest first): a handler's own store to such a byte becomes the byte its
// first later store replaced, since main code's stores came after it. The frame's keeps end at
// the VBI (keepFrame).

#include "runtime.h"

struct KeepRange {
    uint16_t first, last;
};
extern "C" {
// the translator's tables (translator/emit.py)
extern const KeepRange keep_read_ranges[];
extern const uint16_t keep_read_count;
extern const KeepRange keep_screen_ranges[];
extern const uint16_t keep_screen_count;
// the bytes a store keeps, but the screen bytes done for the frame: a bit a byte, bit a & 7 of
// byte a >> 3 (entries.s's rt_keep)
uint8_t rt_keep_map[0x2000];
}

KeepStats g_keepStats = {};

namespace {

#ifndef KEEP_MAX
#define KEEP_MAX 256
#endif
const int kKeepMax = KEEP_MAX;          // the stores into the read set kept at once: a full list
                                        // evaluates the DLIs due (rt_keep_store; tests/keep_diff.py
                                        // builds it with a short one)

struct Kept {
    uint16_t addr;
    uint16_t pos;                       // keepPos of the store
    uint8_t old;                        // the byte before the store
    uint8_t cur;                        // the byte after it, while the byte before is back
};
Kept s_kept[kKeepMax];
uint16_t s_nkept = 0;
uint16_t s_back = 0;                    // [s_back, s_nkept) have their old bytes in memory
uint16_t s_last = 0;                    // the frame's last keep's position
uint16_t s_doneLo = 0xFFFF, s_doneHi = 0;   // the frame's done screen bytes lie in [lo, hi]
uint8_t s_readPage[32];                 // the 256-byte pages that hold read-set bytes
uint8_t s_mixedPage[32];                // and screen bytes too
uint16_t s_dli[kPresentMaxDli];         // the frame's DLI starts, keepPos, in order
uint8_t s_ndli = 0;
uint8_t s_next = 0;                     // the DLIs evaluated, the first s_next (keepEvaluated)

// the bits of range r's bytes within [lo, hi]: whole map bytes where they cover only the range
// (the ranges never meet, keepInit), as keepFrame runs at each VBI
void mark(const KeepRange& r, uint32_t lo, uint32_t hi)
{
    uint32_t f = r.first > lo ? r.first : lo, l = r.last < hi ? r.last : hi;
    for (; f <= l && (f & 7); f++)
        rt_keep_map[f >> 3] = (uint8_t)(rt_keep_map[f >> 3] | 1 << (f & 7));
    for (; f + 7 <= l; f += 8)
        rt_keep_map[f >> 3] = 0xFF;
    for (; f <= l; f++)
        rt_keep_map[f >> 3] = (uint8_t)(rt_keep_map[f >> 3] | 1 << (f & 7));
}

// keepPos's scanline and cycle
void posLine(uint16_t p, int& line, int& cycle)
{
    int sl = p >> 7;
    line = sl >= 14 ? sl - 14 : sl + 248;
    cycle = p & 127;
}

bool inRanges(const KeepRange* r, uint16_t n, uint16_t a)
{
    for (uint16_t i = 0; i < n; i++)
        if (a >= r[i].first && a <= r[i].last)
            return true;
    return false;
}

}  // namespace

const char* keepInit()
{
    for (int i = 0; i < 0x2000; i++)
        rt_keep_map[i] = 0;
    for (uint16_t i = 0; i < keep_read_count; i++) {
        mark(keep_read_ranges[i], 0, 0xFFFF);
        for (uint16_t j = 0; j < keep_screen_count; j++)
            if (keep_read_ranges[i].first <= keep_screen_ranges[j].last &&
                keep_screen_ranges[j].first <= keep_read_ranges[i].last)
                return "the keeps: the DLIs' read set meets a screen range";
    }
    for (uint16_t j = 0; j < keep_screen_count; j++)
        mark(keep_screen_ranges[j], 0, 0xFFFF);
    for (int i = 0; i < 32; i++)
        s_readPage[i] = s_mixedPage[i] = 0;
    for (uint16_t i = 0; i < keep_read_count; i++)
        for (uint32_t pg = keep_read_ranges[i].first >> 8; pg <= (uint32_t)keep_read_ranges[i].last >> 8; pg++)
            s_readPage[pg >> 3] = (uint8_t)(s_readPage[pg >> 3] | 1 << (pg & 7));
    for (uint16_t j = 0; j < keep_screen_count; j++)
        for (uint32_t pg = keep_screen_ranges[j].first >> 8; pg <= (uint32_t)keep_screen_ranges[j].last >> 8; pg++)
            if (s_readPage[pg >> 3] & 1 << (pg & 7))
                s_mixedPage[pg >> 3] = (uint8_t)(s_mixedPage[pg >> 3] | 1 << (pg & 7));
    keepFrame(0, 0);
    return 0;
}

// the map has every byte of the read set, and of the rest only screen bytes (keepInit, keepDone):
// a page with no screen byte needs no range
bool keepReads(uint16_t addr)
{
    uint8_t pg = (uint8_t)(addr >> 8);
    if (!(rt_keep_map[addr >> 3] >> (addr & 7) & 1) || !(s_readPage[pg >> 3] >> (pg & 7) & 1))
        return false;
    return !(s_mixedPage[pg >> 3] >> (pg & 7) & 1) ||
           !inRanges(keep_screen_ranges, keep_screen_count, addr);
}

// a screen byte (never one of the read set, keepInit): its bit goes until keepFrame
void keepDone(uint16_t addr)
{
    rt_keep_map[addr >> 3] = (uint8_t)(rt_keep_map[addr >> 3] & ~(1 << (addr & 7)));
    if (addr < s_doneLo)
        s_doneLo = addr;
    if (addr > s_doneHi)
        s_doneHi = addr;
}

bool keepStore(uint16_t addr, int& line, int& cycle)
{
    uint16_t p = keepPos(line, cycle);
    if (p < s_last) {
        p = s_last;
        posLine(p, line, cycle);
    }
    s_last = p;
    if (keepReads(addr)) {
        dliTableStore(addr);            // the table records that read it (dlieval.cpp)
        // the latest DLI start before the store: none not yet evaluated, and no DLI reads the
        // byte before it; a store since, and the DLIs read the byte that one replaced
        uint8_t j = s_ndli;
        while (j > 0 && s_dli[j - 1] >= p)
            j--;
        if (j <= s_next) {
            g_keepStats.calls++;
            return true;
        }
        for (uint16_t i = s_nkept; i > 0 && s_kept[i - 1].pos > s_dli[j - 1]; i--)
            if (s_kept[i - 1].addr == addr) {
                g_keepStats.calls++;
                return true;
            }
        if (s_back != s_nkept)
            rt_stop_service("the keeps: a store while kept bytes are back in memory");
        if (s_nkept == kKeepMax)
            return false;
        g_keepStats.calls++;
        Kept& k = s_kept[s_nkept++];
        k.addr = addr;
        k.pos = p;
        k.old = guestRead(addr);
        k.cur = k.old;
        s_back = s_nkept;
        g_keepStats.kept++;
        return true;
    }
    g_keepStats.calls++;
    if (inRanges(keep_screen_ranges, keep_screen_count, addr))
        presentScreenStore(addr, p);
    return true;
}

void keepEvaluated(int next)
{
    if (s_back != s_nkept)
        rt_stop_service("the keeps: DLIs evaluated while kept bytes are back in memory");
    if (next < s_next || next > s_ndli)
        rt_stop_service("the keeps: the DLIs evaluated are not the frame's");
    s_next = (uint8_t)next;
    // the kept bytes whose stores came before the next DLI's start, or all with none left: no DLI
    // still to be evaluated reads the bytes before them
    uint16_t f = 0;
    if (next == s_ndli)
        f = s_nkept;
    else
        while (f < s_nkept && s_kept[f].pos <= s_dli[next])
            f++;
    for (uint16_t i = f; i < s_nkept; i++)
        s_kept[i - f] = s_kept[i];
    s_nkept = s_back = (uint16_t)(s_nkept - f);
}

void keepSwapTo(int line)
{
    uint16_t pk = keepPos(line, kPresentDliX0);
    // the first kept byte whose store came after the DLI's start (the list is in order)
    uint16_t f = s_nkept;
    while (f > 0 && s_kept[f - 1].pos > pk)
        f--;
    for (uint16_t i = s_back; i < f; i++) {         // their stores came before: memory's
        Kept& k = s_kept[i];
        k.old = guestRead(k.addr);                  // a handler's store since is the byte kept
        rt_guest[k.addr] = k.cur;
    }
    for (uint16_t i = s_back; i > f; i--) {         // after: the bytes before, the latest first
        Kept& k = s_kept[i - 1];
        k.cur = guestRead(k.addr);
        rt_guest[k.addr] = k.old;
        g_keepStats.back++;
    }
    s_back = f;
}

void keepSwapOut()
{
    for (uint16_t i = s_back; i < s_nkept; i++) {
        Kept& k = s_kept[i];
        k.old = guestRead(k.addr);
        rt_guest[k.addr] = k.cur;
    }
    s_back = s_nkept;
}

bool keepAfter(int line, int& storeLine, int& storeCycle)
{
    uint16_t pk = keepPos(line, kPresentDliX0);
    uint16_t f = s_nkept;
    while (f > 0 && s_kept[f - 1].pos > pk)
        f--;
    if (f == s_nkept)
        return false;
    posLine(s_kept[f].pos, storeLine, storeCycle);
    return true;
}

void keepFrame(const uint8_t* lines, int n)
{
    keepSwapOut();
    if (n > kPresentMaxDli)
        rt_stop_service("the keeps: more DLIs in a frame than the list holds");
    for (int k = 0; k < n; k++) {
        s_dli[k] = keepPos(lines[k], kPresentDliX0);
        if (k && s_dli[k] <= s_dli[k - 1])
            rt_stop_service("the keeps: the frame's DLIs out of order");
    }
    s_ndli = (uint8_t)n;
    s_next = 0;
    if (s_doneLo <= s_doneHi)                       // the done bytes' bits back
        for (uint16_t j = 0; j < keep_screen_count; j++)
            mark(keep_screen_ranges[j], s_doneLo, s_doneHi);
    s_doneLo = 0xFFFF;
    s_doneHi = 0;
    s_nkept = s_back = 0;
    s_last = 0;
}

static void keepAt(uint16_t addr, int line, int cycle);

// entries.s's rt_keep, for a byte whose bit rt_keep_map has: main code's
// store at a5 to guest address `addr`, before it lands, with the VBI masked.
extern "C" void rt_keep_store(uint32_t a5, uint32_t addr)
{
    if (g_inVbi || g_inDli)
        rt_stop_service("a keep in an interrupt handler (the keeps)");
    if (!keepReads((uint16_t)addr) && !presentScreenShown((uint16_t)addr)) {
        g_keepStats.calls++;            // a screen byte no unkept line shows: done, no time
        keepDone((uint16_t)addr);
        return;
    }
    int line, cycle;
    clockLine(a5, 0, line, cycle);
    keepAt((uint16_t)addr, line, cycle);
}

// the access log's keep (accesses.cpp), at the store's position found already
void keepLogged(uint16_t addr, int line, int cycle)
{
    if (!keepReads(addr) && !presentScreenShown(addr)) {
        g_keepStats.calls++;
        keepDone(addr);
        return;
    }
    keepAt(addr, line, cycle);
}

static void keepAt(uint16_t addr, int line, int cycle)
{
    if (keepStore((uint16_t)addr, line, cycle))
        return;
    // the list full: the DLIs before the store's position (a guest clock behind the frame's
    // last keep stores there), which leave no kept byte needed before it
    dliEvalTo(line, cycle);
    if (!keepStore((uint16_t)addr, line, cycle))
        rt_stop_service("the keeps: the list is full after the DLIs before the store");
}
