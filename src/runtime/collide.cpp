// The collision model: GTIA's player-player and missile-player registers (docs/runtime.md,
// "Collisions"; docs/architecture.md, "Collisions"). Neither donor models them.
//
// As atari800 draws a scanline (antic.c, GTIA_NewPmScanline; its library build is not cycle-
// exact), GTIA ORs into the registers the overlaps of the line's objects: each player's and
// missile's colour clocks from GRAFPx and GRAFM (which ANTIC fetched from PM memory at the line's
// start), HPOS and SIZE, clipped to colour clocks $22-$DD. HITCLR clears them. P0PL-P3PL hold
// the other players a player met, M0PL-M3PL the players a missile met. The game reads only those
// (docs/external-surface.md, "Collisions"), so the playfield registers are not modelled.
//
// - The frame is the presenter's frame being collected: from the VBI to the next. Its scanlines
//   are walked in order, each once, up to each read (the lines ANTIC drew before it: an access by
//   an instruction that starts at or after cycle 28 comes after its own line's drawing) and to
//   the frame's end at the VBI; HITCLR clears the registers and skips the lines before it.
// - A line's HPOS, SIZE, DMACTL, GRACTL and PMBASE come from the presenter's input
//   (presentPmSegs, presentPmDmas): the frame's top, its DLIs' steps placed by the presenter's
//   timing model at its last walk's lines, and main code's HPOS and SIZE writes.
// - PM memory as ANTIC fetched it: a store into a PM row ANTIC has fetched already in this frame
//   (the row's scanline at or before the store's) keeps the byte it replaces, once a frame
//   (rt_pm_store in entries.s, collideStore here); a walked line reads the kept byte, else
//   memory.
// - Loud stops: player or missile DMA on, in the frame's top or after a DLI's write, with double-
//   line resolution or a PMBASE other than $A0 (the rows kept are $A300-$A7FF). A line with
//   player or missile DMA off has no object of that kind (GTIA would hold the last GRAF:
//   MEASURED on every tape, no line with an object on it has DMA off).
// - The walk's cost: a frame with DMA off everywhere is not walked. Otherwise a pair whose bit
//   is not set yet goes on only if its objects' colour clocks over the frame meet (HPOS's extent
//   at the widest SIZE, from the frame's input alone). Each object such a pair needs has its rows
//   with a byte, a bit a row, updated from the PM store's row marks. A kept byte replaces the
//   corresponding live row bit. A pair
//   reuses its common rows until one of those occupancy maps changes. For the first with a
//   common row in the interval being walked, presentPmBegin builds
//   the registers by line. The pair visits only the shared rows, in runs where its HPOS, SIZE and DMA
//   are the same: a run whose spans (each object's widest extent) do not meet is passed over,
//   and the others test their lines until the pair meets.

#include "runtime.h"

extern "C" {
uint32_t rt_coll_next = 0;
int16_t rt_coll_row = -1;
// the PM bytes kept as ANTIC fetched them, by index from $A300, and the list of those kept
uint8_t rt_coll_valid[0x500];
uint8_t rt_coll_shadow[0x500];
uint16_t rt_coll_list[0x500];
uint16_t rt_coll_n = 0;
// the rows with a byte kept, [lo, hi)
int16_t rt_coll_klo = 256, rt_coll_khi = 0;
// the PM pages stored into since their rows were last found: bit 3 + k for page $A3 + k
// (rt_pm_store's bset of the page's number)
uint8_t rt_coll_dirty = 0xF8;
}

// rt_pm_store counts a byte kept at this offset (entries.s)
static_assert(__builtin_offsetof(CollideStats, late) == 8, "CollideStats.late at 8");

CollideStats g_collideStats = {};

namespace {

const int kLines = 262;         // an NTSC frame's scanlines
const int kVbiLine = 248;       // ANTIC's VBI: the frame being collected ends
const int kFirst = 8, kLast = 248;
const int kDrawCycle = 28;      // atari800 draws a line once the CPU reaches its cycle 28
const uint8_t kDmactl = 0x40, kGractl = 0x1D, kPmbase = 0x47;     // the latch's indexes (chips.cpp)
const int kClockLo = 0x22, kClockHi = 0xDE;     // the colour clocks GTIA draws objects on
const uint8_t kWidth[4] = {1, 2, 1, 4};
const uint8_t kPlayerWidth[4] = {8, 16, 8, 32};
// The six player pairs, then each player against the shared missile page.
const int kRowPairs = 10;
constexpr uint8_t kPairP[kRowPairs] = {0, 0, 0, 1, 1, 2, 0, 1, 2, 3};
constexpr uint8_t kPairQ[kRowPairs] = {1, 2, 3, 2, 3, 3, 4, 4, 4, 4};
constexpr int objectPage(int n) { return n == 4 ? 0 : n + 1; }

struct PagePairs {
    uint16_t mask[5];
    constexpr PagePairs() : mask{} {
        for (int k = 0; k < kRowPairs; k++) {
            mask[objectPage(kPairP[k])] |= (uint16_t)(1 << k);
            mask[objectPage(kPairQ[k])] |= (uint16_t)(1 << k);
        }
    }
};
constexpr PagePairs kPagePairs;

// A frame position: scanlines since the VBI that starts the frame being collected.
inline int position(int line) { return line >= kVbiLine ? line - kVbiLine : line + (kLines - kVbiLine); }
// The line of a position at or past the frame's first display line.
inline int lineOf(int p) { return p - (kLines - kVbiLine); }

int s_at = 0;           // the latest position an access of the frame was at: accesses keep order
int s_walked = 0;       // the positions walked
bool s_titleWait = false;    // the title's collision results are dead until HITCLR (T9)
uint8_t s_pp;               // one bit per unordered player pair
uint16_t s_mp;              // four player bits per missile, in M0PL-M3PL order

// Each set player-pair bit is visible from both of its PnPL registers.
struct PlayerLatches {
    uint8_t read[4][64];
    constexpr PlayerLatches() : read{} {
        for (int bits = 1; bits < 64; bits++) {
            for (int k = 0; k < 6; k++) {
                if (!(bits & (1 << k)))
                    continue;
                uint8_t p = kPairP[k], q = kPairQ[k];
                read[p][bits] |= (uint8_t)(1 << q);
                read[q][bits] |= (uint8_t)(1 << p);
            }
        }
    }
};
constexpr PlayerLatches kPlayerLatches;
// a GRAF byte's colour clocks at width 1, 2 and 4: bit k is the k-th clock from HPOS
struct Expand {
    uint32_t m[3][256];
};
constexpr Expand makeExpand()
{
    Expand e{};
    for (int wi = 0; wi < 3; wi++)
        for (int g = 0; g < 256; g++)
            for (int b = 0; b < 8; b++)
                if (g & (0x80 >> b))
                    e.m[wi][g] |= ((1u << (1 << wi)) - 1) << (b * (1 << wi));
    return e;
}
constexpr Expand kExpand = makeExpand();
// each object page's rows with a byte in memory over the display, a bit a row (bit r & 31 of
// long r >> 5; 0 the missiles, 1-4 the players), found again when rt_coll_dirty marks the page
uint32_t s_rows[5][8];
uint8_t s_fullPages = 0xF8;      // startup and SIOV require a full scan

// The access at `line`: its position, no earlier than the frame's last access's (on the A500 the
// guest clock's line may wrap within a frame), and the last PM row fetched.
int accessAt(int line)
{
    int p = position(line);
    if (p < s_at)
        p = s_at;
    s_at = p;
    int first = position(0);
    rt_coll_row = (int16_t)(p >= first ? lineOf(p) : -1);
    return p;
}

// The positions drawn before an access at `line` by an instruction starting at `cycle`.
int drawnBefore(int line, int cycle)
{
    int p0 = position(line);
    int p = accessAt(line);
    return p == p0 && cycle < kDrawCycle ? p : p + 1;
}

inline uint8_t fetched(uint16_t i)
{
    return rt_coll_n && rt_coll_valid[i] ? rt_coll_shadow[i] : rt_guest[0xA300 + i];
}

// colour clocks [x, x + 32) of mask m, clipped to the drawn ones
inline uint32_t clip(int x, uint32_t m)
{
    int lo = kClockLo - x, hi = kClockHi - x;
    if (lo > 0)
        m = lo >= 32 ? 0 : m & (~0u << lo);
    if (hi <= 0)
        return 0;
    if (hi < 32)
        m &= (1u << hi) - 1;
    return m;
}

inline bool overlap(int xa, uint32_t ma, int xb, uint32_t mb)
{
    int d = xb - xa;
    if (d >= 32 || d <= -32)
        return false;
    return d >= 0 ? ((ma >> d) & mb) != 0 : ((mb >> -d) & ma) != 0;
}

// Scan a whole page a long at a time after a native load. A zero long skips four rows.
void scanPage(int page)
{
    const uint8_t* row = rt_guest + 0xA300 + 0x100 * page;
    for (int w = 0; w < 8; w++) {
        const uint8_t* p = row + 32 * w;
        uint32_t mask = 1, found = 0;
        for (; mask; mask <<= 4, p += 4) {
            if (!*(const uint32_t*)p)
                continue;
            if (p[0])
                found |= mask;
            if (p[1])
                found |= mask << 1;
            if (p[2])
                found |= mask << 2;
            if (p[3])
                found |= mask << 3;
        }
        s_rows[page][w] = found;
    }
}

typedef uint32_t __attribute__((may_alias)) Long;

// The incoming PM marks belong to the presenter. Its last drain left a separate copy for us.
// Refresh live occupancy at their union and consume that copy. ANTIC's kept bytes are applied
// separately so a later write can still take effect next frame.
__attribute__((noinline)) void scanMarkedRows(int page, uint8_t bit)
{
    bool full = s_fullPages & bit;
    if (full) {
        scanPage(page);
        s_fullPages &= (uint8_t)~bit;
    }
    const Long* incoming = (const Long*)rt_pm_rows[page];
    Long* saved = (Long*)g_collidePmRows[page];
    const uint8_t* row = rt_guest + 0xA300 + 0x100 * page;
    for (int w = 0; w < 8; w++) {
        uint32_t marked = incoming[w] | saved[w];
        saved[w] = 0;
        if (!marked || full)
            continue;
#if __BYTE_ORDER__ == __ORDER_BIG_ENDIAN__
        marked = __builtin_bswap32(marked);  // byte zero holds rows 0-7, bit zero holds row 0
#endif
        uint32_t occupied = s_rows[page][w];
        const uint8_t* p = row + 32 * w;
        for (uint32_t mask = 1; marked; marked >>= 1, mask <<= 1, p++) {
            while (!(marked & 0xFF)) {
                marked >>= 8;
                mask <<= 8;
                p += 8;
            }
            if (marked & 1)
                occupied = *p ? occupied | mask : occupied & ~mask;
        }
        s_rows[page][w] = occupied;
    }
    rt_coll_dirty &= (uint8_t)~bit;
}
// Replace a page's live row bits with what ANTIC actually fetched, for the rows kept so far.
uint32_t s_keptMask[5][8], s_keptRows[5][8];
uint16_t s_keptScanned = 0;
uint8_t s_keptPages, s_fetchedDirty;
uint32_t s_fetchedRows[5][8];
uint8_t s_fetchedWords[5];
uint32_t s_sharedRows[kRowPairs][8];
uint8_t s_sharedWords[kRowPairs];
uint16_t s_sharedValid;

void scanKeptRows()
{
    uint8_t pages = 0;
    for (; s_keptScanned < rt_coll_n; s_keptScanned++) {
        uint16_t index = rt_coll_list[s_keptScanned];
        int page = index >> 8, word = (index & 255) >> 5;
        uint32_t bit = 1u << (index & 31);
        s_keptMask[page][word] |= bit;
        if (rt_coll_shadow[index])
            s_keptRows[page][word] |= bit;
        pages |= (uint8_t)(8u << page);
    }
    s_keptPages |= pages;
    s_fetchedDirty |= pages;
}

__attribute__((noinline)) void refreshRows(int page)
{
    uint8_t bit = (uint8_t)(8u << page);
    if (rt_coll_dirty & bit)
        scanMarkedRows(page, bit);
    const uint32_t* r = s_rows[page];
    uint32_t* dst = s_fetchedRows[page];
    uint32_t changed = 0;
    uint8_t words = 0;
    for (int w = 0; w < 8; w++) {
        uint32_t next = (r[w] & ~s_keptMask[page][w]) | s_keptRows[page][w];
        changed |= dst[w] ^ next;
        dst[w] = next;
        if (next)
            words |= (uint8_t)(1u << w);
    }
    s_fetchedWords[page] = words;
    if (changed)
        s_sharedValid &= (uint16_t)~kPagePairs.mask[page];
    s_fetchedDirty &= (uint8_t)~bit;
}

__attribute__((noinline)) void findSharedRows(int k, uint16_t bit)
{
    int a = objectPage(kPairP[k]), b = objectPage(kPairQ[k]);
    uint8_t words = 0;
    if (s_fetchedWords[a] & s_fetchedWords[b]) {
        for (int w = 0; w < 8; w++) {
            uint32_t both = s_fetchedRows[a][w] & s_fetchedRows[b][w];
            s_sharedRows[k][w] = both;
            if (both)
                words |= (uint8_t)(1u << w);
        }
    }
    s_sharedWords[k] = words;
    s_sharedValid |= bit;
}

// The two edge words of the new draw interval, and the full words between them.
struct RowSpan {
    int first, last;
    uint32_t firstMask, lastMask;
    uint8_t middle;
};

RowSpan rowSpan(int first, int last)
{
    RowSpan span = {first >> 5, (last - 1) >> 5, ~0u << (first & 31), ~0u >> ((-last) & 31), 0};
    if (span.first == span.last) {
        span.firstMask &= span.lastMask;
        span.lastMask = 0;
    } else {
        span.middle = (uint8_t)((1u << span.last) - (2u << span.first));
    }
    return span;
}

// An object of a pair: a player (0-3) or a missile (4-7), its registers' segments as it walks.
struct Obj {
    int n;                      // 0-3 players, 4-7 missiles
    const PmSeg* pos;           // HPOS's segments, and the next
    const PmSeg* size;          // SIZE's (SIZEM's for a missile)
    const PmSeg* posEnd;
    const PmSeg* sizeEnd;
};

void objBegin(Obj& o, int n, int line)
{
    int np, ns;
    o.n = n;
    o.pos = presentPmSegs(n, np);
    o.size = presentPmSegs(n < 4 ? 8 + n : 12, ns);
    o.posEnd = o.pos + np;
    o.sizeEnd = o.size + ns;
    while (o.pos + 1 < o.posEnd && o.pos[1].from <= line)
        o.pos++;
    while (o.size + 1 < o.sizeEnd && o.size[1].from <= line)
        o.size++;
}

// Advance to `line`; the first line after it where the object's registers change, or kLast.
int objAt(Obj& o, int line)
{
    while (o.pos + 1 < o.posEnd && o.pos[1].from <= line)
        o.pos++;
    while (o.size + 1 < o.sizeEnd && o.size[1].from <= line)
        o.size++;
    int next = o.pos + 1 < o.posEnd ? o.pos[1].from : kLast;
    if (o.size + 1 < o.sizeEnd && o.size[1].from < next)
        next = o.size[1].from;
    return next;
}

// The object's colour clocks on a line, from its HPOS, SIZE and the byte ANTIC fetched: x and
// the mask (bit k the clock x + k), clipped; and its widest extent [lo, hi) at those registers.
uint32_t objMask(const Obj& o, int line, int& x)
{
    x = o.pos->value;
    if (o.n < 4) {
        uint8_t g = fetched((uint16_t)(0x100 + 0x100 * o.n + line));
        if (!g)
            return 0;
        uint8_t size = o.size->value & 3;
        return clip(x, kExpand.m[size == 3 ? 2 : size == 1 ? 1 : 0][g]);
    }
    int k = o.n - 4;
    uint8_t d = (uint8_t)((fetched((uint16_t)line) >> (2 * k)) & 3);
    if (!d)
        return 0;
    int w = kWidth[(o.size->value >> (2 * k)) & 3];
    uint32_t ones = (1u << w) - 1;
    return clip(x, ((d & 2) ? ones : 0) | ((d & 1) ? ones << w : 0));
}

void objSpan(const Obj& o, int& lo, int& hi)
{
    int x = o.pos->value;
    int width;
    if (o.n < 4)
        width = kPlayerWidth[o.size->value & 3];
    else
        width = 2 * kWidth[(o.size->value >> (2 * (o.n - 4))) & 3];
    lo = x > kClockLo ? x : kClockLo;
    hi = x + width < kClockHi ? x + width : kClockHi;
}

inline bool dmaOn(const uint8_t* regs, const char*& why)
{
    if (!((regs[kDmactl] & 0x0C) && (regs[kGractl] & 0x03)))
        return false;
    if (!(regs[kDmactl] & 0x10))
        why = "the collision model: double-line players and missiles (DMACTL bit 4)";
    else if ((regs[kPmbase] & 0xF8) != 0xA0)
        why = "the collision model: a PMBASE other than $A0, whose stores it does not see";
    return true;
}

// What the walk needs of the frame's input, over its writes so far: a frame's steps and main
// code's HPOS and SIZE writes are only appended, so each walk takes those since the last one
// (frameScan). From the top's DMA registers: whether the DMA is on at any write, and a stop;
// over the top and the writes: each object's HPOS extent and widest SIZE.
struct Scan {
    uint32_t generation;        // the collecting frame's top when taken
    uint16_t steps;             // the cursors in the steps, position writes and collision notes
    uint8_t npm, noted;
    uint8_t regs[0x50];         // the DMA registers as the top and the steps taken leave them
    bool on, extentsChanged;
    const char* why;
    alignas(4) uint8_t xmin[8];
    uint8_t xmax[8], width[8];
};
Scan s_scan = {};

inline void scanPosition(Scan& sc, uint8_t reg, uint8_t v)
{
    if (v < sc.xmin[reg]) {
        sc.xmin[reg] = v;
        sc.extentsChanged = true;
    }
    if (v > sc.xmax[reg]) {
        sc.xmax[reg] = v;
        sc.extentsChanged = true;
    }
}

void scanWrite(Scan& sc, uint8_t reg, uint8_t v)
{
    if (reg < 8)
        scanPosition(sc, reg, v);
    else if (reg < 12) {
        uint8_t w = kPlayerWidth[v & 3];
        if (w > sc.width[reg - 8]) {
            sc.width[reg - 8] = w;
            sc.extentsChanged = true;
        }
    } else {
        for (int n = 0; n < 4; n++, v >>= 2) {
            uint8_t m = (uint8_t)(2 * kWidth[v & 3]);
            if (m > sc.width[4 + n]) {
                sc.width[4 + n] = m;
                sc.extentsChanged = true;
            }
        }
    }
}

void scanDma(Scan& sc, uint8_t reg, uint8_t v)
{
    sc.regs[reg] = v;
    sc.on = dmaOn(sc.regs, sc.why) || sc.on;
}

void scanStep(Scan& sc, const PresentStep& st)
{
    bool write = st.kind == kStepWrite || st.compact();
    if (!write && st.kind != kStepJump)
        return;
    uint8_t reg = st.writeReg();
    if (reg == kDmactl || reg == kGractl || reg == kPmbase)
        scanDma(sc, reg, st.value);
    else if (write && reg <= 12)
        scanWrite(sc, reg, st.value);
}

// The scan starts at the top once per generation and resumes at its cursors on later accesses.
__attribute__((noinline)) void frameScan(const PresentInput& in)
{
    Scan& sc = s_scan;
    if (sc.generation != g_presentCollisionGeneration) {
        sc.generation = g_presentCollisionGeneration;
        sc.steps = 0;
        sc.noted = 0;
        sc.npm = 0;
        sc.extentsChanged = true;
        sc.regs[kDmactl] = in.top[kDmactl];
        sc.regs[kGractl] = in.top[kGractl];
        sc.regs[kPmbase] = in.top[kPmbase];
        sc.why = 0;
        sc.on = dmaOn(sc.regs, sc.why);
        for (int n = 0; n < 8; n++)
            sc.xmin[n] = sc.xmax[n] = in.top[n];
        uint8_t sizem = in.top[12];
        for (int n = 0; n < 4; n++, sizem >>= 2) {
            sc.width[n] = kPlayerWidth[in.top[8 + n] & 3];
            sc.width[4 + n] = (uint8_t)(2 * kWidth[sizem & 3]);
        }
    }
    for (; sc.npm < in.npm; sc.npm++)
        scanWrite(sc, in.pm[sc.npm].reg, in.pm[sc.npm].value);
    // The notes include every collision-visible step up to the last index they hold.
    uint16_t n = in.nnoted;
    for (uint16_t k = sc.noted; k < n; k++) {
        const PresentStep& st = in.step[in.noted[k]];
        uint8_t r = st.writeReg();
        if (r < 8)
            scanPosition(sc, r, st.value);
        else if (r <= 12)
            scanWrite(sc, r, st.value);
        else
            scanDma(sc, r, st.value);
    }
    sc.noted = (uint8_t)n;
    if (in.notedOver) {
        uint16_t tail = (uint16_t)(in.noted[kPresentNoted - 1] + 1);
        for (uint16_t k = sc.steps > tail ? sc.steps : tail; k < in.nsteps; k++)
            scanStep(sc, in.step[k]);
    }
    sc.steps = in.nsteps;
}

// Each object's colour clocks over the whole frame at most, [lo, hi) (0-3 players, 4-7
// missiles), from the frame's input alone: every value an HPOS or SIZE register takes in the
// frame is the top's or a write's (main code's or a DLI's), so the extent of HPOS's values at the
// widest SIZE holds them. Clip the scan's bounds to the clocks where GTIA draws the objects.
void frameExtents(const Scan& sc, uint8_t* lo, uint8_t* hi)
{
    for (int n = 0; n < 8; n++) {
        lo[n] = sc.xmin[n] > kClockLo ? sc.xmin[n] : kClockLo;
        uint16_t right = (uint16_t)(sc.xmax[n] + sc.width[n]);
        hi[n] = right < kClockHi ? (uint8_t)right : kClockHi;
    }
}

// The overlapping pairs and the objects they need. A walk masks out its latched pairs.
struct Choice {
    bool valid;
    Long ext[6];                // the scan's xmin, xmax and width
    uint8_t pairs, need;        // walk's pp and need
    uint16_t mps;               // its mp
};
Choice s_choice = {};
static_assert(sizeof s_scan.xmin + sizeof s_scan.xmax + sizeof s_scan.width == sizeof(Long) * 6 &&
                  __builtin_offsetof(Scan, xmax) == __builtin_offsetof(Scan, xmin) + 8 &&
                  __builtin_offsetof(Scan, width) == __builtin_offsetof(Scan, xmin) + 16,
              "the scan's extents are 6 longs");

bool sameChoice()
{
    const Choice& c = s_choice;
    const Long* e = (const Long*)s_scan.xmin;
    return c.valid && (!s_scan.extentsChanged || (
           c.ext[0] == e[0] && c.ext[1] == e[1] && c.ext[2] == e[2] &&
           c.ext[3] == e[3] && c.ext[4] == e[4] && c.ext[5] == e[5]));
}

__attribute__((noinline)) void choosePairs()
{
    uint8_t xlo[8], xhi[8];
    frameExtents(s_scan, xlo, xhi);
    uint8_t pp = 0, need = 0;
    uint16_t mp = 0;
    for (int k = 0; k < 6; k++) {
        int p = kPairP[k], q = kPairQ[k];
        if (xlo[p] < xhi[q] && xlo[q] < xhi[p]) {
            pp = (uint8_t)(pp | (1 << k));
            need = (uint8_t)(need | (1 << p) | (1 << q));
        }
    }
    for (int k = 0; k < 4; k++) {
        uint8_t lo = xlo[4 + k], hi = xhi[4 + k];
        if (lo >= hi)
            continue;
        uint8_t matches = 0;
        for (int p = 0; p < 4; p++)
            if (lo < xhi[p] && xlo[p] < hi)
                matches = (uint8_t)(matches | (1 << p));
        if (matches) {
            mp |= (uint16_t)(matches << (4 * k));
            need = (uint8_t)(need | matches | 0x10);
        }
    }
    Choice& c = s_choice;
    const Long* e = (const Long*)s_scan.xmin;
    for (int i = 0; i < 6; i++)
        c.ext[i] = e[i];
    c.pairs = pp;
    c.need = need;
    c.mps = mp;
    c.valid = true;
}

// Pair (a, b), a a player, b a player or a missile, on the lines of `rows` (both may hold bytes
// there): in runs where their HPOS, SIZE and the DMA are the same, a line in a run whose spans
// meet is tested, until the pair meets. True if it met.
bool pairMeets(int a, int b, const uint32_t* rows, const RowSpan& span)
{
    Obj oa, ob;
    int nd;
    const PmDma* dma = 0;
    const PmDma* dmaEnd = 0;
    int end = -1;               // the current run's end; -1 before the first
    bool meet = false;
    for (int w = span.first; w <= span.last; w++) {
        uint32_t m = rows[w];
        if (w == span.first)
            m &= span.firstMask;
        else if (w == span.last)
            m &= span.lastMask;
        for (int line = 32 * w; m; line++, m >>= 1) {
            while (!(m & 0xFF)) {
                m >>= 8;
                line += 8;
            }
            if (!(m & 1))
                continue;
            if (line >= end) {
                if (end < 0) {
                    objBegin(oa, a, line);
                    objBegin(ob, b, line);
                    dma = presentPmDmas(nd);
                    dmaEnd = dma + nd;
                }
                end = objAt(oa, line);
                int e = objAt(ob, line);
                if (e < end)
                    end = e;
                while (dma + 1 < dmaEnd && dma[1].from <= line)
                    dma++;
                if (dma + 1 < dmaEnd && dma[1].from < end)
                    end = dma[1].from;
                bool pl = (dma->dmactl & 0x08) && (dma->gractl & 0x02);
                bool mi = (dma->dmactl & 0x0C) && (dma->gractl & 0x01);
                int alo, ahi, blo, bhi;
                objSpan(oa, alo, ahi);
                objSpan(ob, blo, bhi);
                meet = pl && (b < 4 || mi) && alo < bhi && blo < ahi;
            }
            if (!meet)
                continue;
            int xa, xb;
            uint32_t ma = objMask(oa, line, xa);
            if (!ma)
                continue;
            uint32_t mb = objMask(ob, line, xb);
            g_collideStats.lines++;
            if (mb && overlap(xa, ma, xb, mb))
                return true;
        }
    }
    return false;
}

// Whether registers (a frame's top, or as a DLI's write leaves them) turn player or missile DMA
// on; and a stop if they do with double-line resolution or a PMBASE other than $A0.
// The frame's positions up to `to` (exclusive), walked once each: each pair whose bit is not set
// yet, over the lines where both its objects may hold bytes.
const char* walk(int to)
{
    if (to <= s_walked)
        return 0;
    int first = s_walked > position(kFirst) ? lineOf(s_walked) : kFirst;
    int last = lineOf(to) < kLast ? lineOf(to) : kLast;
    s_walked = to;
    if (first >= last)
        return 0;
    // the DMA, from the top's registers and as each DLI's write or jump of them leaves them
    const PresentInput& in = presentCollecting();
    if (in.pmOver)
        return "the presenter: more HPOS and SIZE writes in a frame than it holds";
    frameScan(in);
    if (s_scan.why || !s_scan.on || s_titleWait)
        return s_scan.why;
    // Reuse pairs until their extents change. HITCLR and overlaps only change the latches.
    if (!sameChoice())
        choosePairs();
    s_scan.extentsChanged = false;
    uint8_t pp = (uint8_t)(s_choice.pairs & ~s_pp), need = s_choice.need;
    uint16_t mp = (uint16_t)(s_choice.mps & ~s_mp);
    if (!pp && !mp)
        return 0;
    if (s_keptScanned != rt_coll_n)
        scanKeptRows();
    uint8_t dirty = (uint8_t)(rt_coll_dirty | s_fetchedDirty);
    if (dirty) {
        for (int k = 0; k < 5; k++) {
            int page = objectPage(k);
            if ((need & (1 << k)) && (dirty & (8u << page)))
                refreshRows(page);
        }
    }
    RowSpan span;
    bool clipped = false;
    // a pair whose objects share a row is walked: the registers by line are built for the first
    bool begun = false;
    for (int k = 0; k < kRowPairs; k++) {
        // k < 6: player pair k; k >= 6: player k - 6 against the missiles
        int p = kPairP[k];
        uint16_t ms = k < 6 ? 0 : (uint16_t)(mp & (0x1111 << p));
        uint16_t bit = (uint16_t)(1u << k);
        if (k < 6 ? !(pp & bit) : !ms)
            continue;
        if (!(s_sharedValid & bit))
            findSharedRows(k, bit);
        uint8_t words = s_sharedWords[k];
        if (!words)
            continue;
        if (!clipped) {
            span = rowSpan(first, last);
            clipped = true;
        }
        const uint32_t* both = s_sharedRows[k];
        if (!(words & span.middle) && !(both[span.first] & span.firstMask) &&
            !(both[span.last] & span.lastMask))
            continue;
        if (!begun) {
            const char* why = presentPmBegin(in);
            if (why)
                return why;
            begun = true;
        }
        if (k < 6) {
            int q = kPairQ[k];
            if (pairMeets(p, q, both, span))
                s_pp = (uint8_t)(s_pp | bit);
            continue;
        }
        for (int m = 0; m < 4; m++)
            if ((ms & (1 << (4 * m + p))) && pairMeets(p, 4 + m, both, span))
                s_mp = (uint16_t)(s_mp | (1 << (4 * m + p)));
    }
    return 0;
}

}  // namespace

void (*g_collideBefore)(int line, int cycle) = 0;

// A store needs no DLI evaluated: its keep reads only PM memory, which no handler stores.
void collideAt(int line) { accessAt(line); }

void collideMark(uint16_t addr)
{
    rt_coll_dirty = (uint8_t)(rt_coll_dirty | (1 << ((addr >> 8) & 7)));
    rt_pm_pages |= (uint8_t)(1 << ((addr >> 8) & 7));
    rt_pm_rows[(addr - 0xA300) >> 8][(addr & 0xFF) >> 3] |= (uint8_t)(1u << (addr & 7));
    rt_pm_pending = (int16_t)(addr - 0xA300);
}

void collideStore(uint16_t addr, int line)
{
    collideMark(addr);
    accessAt(line);
    collideKeep(addr);
}

void collideMemory() { s_fullPages = rt_coll_dirty = 0xF8; }

void collideKeep(uint16_t addr)
{
    uint16_t i = (uint16_t)(addr - 0xA300);
    if ((int16_t)(addr & 0xFF) > rt_coll_row || rt_coll_valid[i])
        return;
    rt_coll_valid[i] = 1;
    rt_coll_shadow[i] = rt_guest[addr];
    int row = addr & 0xFF;
    if (row < rt_coll_klo)
        rt_coll_klo = (int16_t)row;
    if (row >= rt_coll_khi)
        rt_coll_khi = (int16_t)(row + 1);
    rt_coll_list[rt_coll_n++] = i;
    g_collideStats.late++;
}

void collideClear(int line, int cycle)
{
    if (g_collideBefore)
        g_collideBefore(line, cycle);
    int to = drawnBefore(line, cycle);
    if (to > s_walked)
        s_walked = to;
    s_pp = 0;
    s_mp = 0;
    s_titleWait = false;
    g_collideStats.clears++;
}

void collideTitleWait() { s_titleWait = true; }

uint8_t collideRead(uint8_t reg, int line, int cycle, const char*& why)
{
    if (s_titleWait) {
        why = "collision read after the title wait and before HITCLR";
        return 0;
    }
    if (g_collideBefore)
        g_collideBefore(line, cycle);
    why = walk(drawnBefore(line, cycle));
    g_collideStats.reads++;
    return reg < 0x0C ? (uint8_t)((s_mp >> (4 * (reg - 0x08))) & 0x0F) :
                        kPlayerLatches.read[reg - 0x0C][s_pp];
}

const char* collideFrame()
{
    if (g_collideBefore)
        g_collideBefore(kLines, 0);
    const char* why = walk(kLines);
    for (uint16_t k = 0; k < rt_coll_n; k++)
        rt_coll_valid[rt_coll_list[k]] = 0;
    if (s_keptScanned) {
        for (int p = 0; p < 5; p++) {
            if (s_keptPages & (8u << p))
                for (int w = 0; w < 8; w++)
                    s_keptMask[p][w] = s_keptRows[p][w] = 0;
        }
        s_fetchedDirty |= s_keptPages;
        s_keptPages = 0;
        s_keptScanned = 0;
    }
    // The PM entry can have marked its store when this VBI interrupted it.
    if (rt_pm_pending >= 0)
        rt_coll_dirty |= (uint8_t)(8u << (rt_pm_pending >> 8));
    rt_coll_klo = 256;
    rt_coll_khi = 0;
    rt_coll_n = 0;
    s_at = 0;
    s_walked = 0;
    rt_coll_row = -1;
    rt_coll_next = 0;
    return why;
}
