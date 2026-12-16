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
//   with a byte, a bit a row, found again from memory only when rt_pm_store has marked its page
//   (rt_coll_dirty), with that page's kept bytes replacing the corresponding row bits. A pair
//   whose objects share no row stops there. For the first that does, presentPmBegin builds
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
// player pairs (p, q), p < q
const uint8_t kPairP[6] = {0, 0, 0, 1, 1, 2}, kPairQ[6] = {1, 2, 3, 2, 3, 3};

// A frame position: scanlines since the VBI that starts the frame being collected.
inline int position(int line) { return line >= kVbiLine ? line - kVbiLine : line + (kLines - kVbiLine); }
// The line of a position at or past the frame's first display line.
inline int lineOf(int p) { return p - (kLines - kVbiLine); }

int s_at = 0;           // the latest position an access of the frame was at: accesses keep order
int s_walked = 0;       // the positions walked
bool s_titleWait = false;    // the title's collision results are dead until HITCLR (T9)
alignas(4) uint8_t s_pp[4];     // P0PL-P3PL
alignas(4) uint8_t s_mp[4];     // M0PL-M3PL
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

// Object page k's (0 the missiles, 1-4 the players) rows with a byte in memory, found again
// when the page is marked dirty: a long at a time, and a zero long's four rows skipped.
const uint32_t* objectRows(int k)
{
    uint8_t bit = (uint8_t)(1 << (3 + k));
    uint32_t* bits = s_rows[k];
    if (rt_coll_dirty & bit) {
        const uint8_t* row = rt_guest + 0xA300 + 0x100 * k;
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
            bits[w] = found;
        }
        rt_coll_dirty = (uint8_t)(rt_coll_dirty & ~bit);
    }
    return bits;
}

// Replace a page's live row bits with what ANTIC actually fetched, for the rows kept so far.
uint32_t s_keptMask[5][8], s_keptRows[5][8];
uint16_t s_keptScanned = 0;

void scanKeptRows()
{
    for (; s_keptScanned < rt_coll_n; s_keptScanned++) {
        uint16_t index = rt_coll_list[s_keptScanned];
        int page = index >> 8, word = (index & 255) >> 5;
        uint32_t bit = 1u << (index & 31);
        s_keptMask[page][word] |= bit;
        if (rt_coll_shadow[index])
            s_keptRows[page][word] |= bit;
    }
}

// The rows [lo, hi) as bits.
void rowSpan(int lo, int hi, uint32_t* out)
{
    for (int w = 0; w < 8; w++) {
        int a = lo - 32 * w, b = hi - 32 * w;
        if (a < 0)
            a = 0;
        if (b > 32)
            b = 32;
        out[w] = a >= b ? 0 : (b - a == 32 ? ~0u : ((1u << (b - a)) - 1) << a);
    }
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
    const PresentInput* in;     // the input scanned, 0 for none
    uint16_t frame;             // its frame
    uint16_t steps;             // its steps and its HPOS and SIZE writes taken: the steps by
    uint8_t npm;                // index, past its list (over), else by its list (noted)
    uint8_t noted;
    uint8_t over;
    uint8_t top[13];            // the top's HPOS and SIZE registers when taken
    uint8_t dma[3];             // its DMACTL, GRACTL and PMBASE when taken
    uint8_t regs[0x50];         // the DMA registers as the top and the steps taken leave them
    bool on;
    const char* why;
    alignas(4) uint8_t xmin[8];
    uint8_t xmax[8], width[8];
};
Scan s_scan = {};

void scanWrite(Scan& sc, uint8_t reg, uint8_t v)
{
    if (reg < 8) {
        if (v < sc.xmin[reg])
            sc.xmin[reg] = v;
        if (v > sc.xmax[reg])
            sc.xmax[reg] = v;
    } else if (reg < 12) {
        uint8_t w = kPlayerWidth[v & 3];
        if (w > sc.width[reg - 8])
            sc.width[reg - 8] = w;
    } else {
        for (int n = 0; n < 4; n++) {
            uint8_t m = (uint8_t)(2 * kWidth[(v >> (2 * n)) & 3]);
            if (m > sc.width[4 + n])
                sc.width[4 + n] = m;
        }
    }
}

void scanStep(Scan& sc, const PresentStep& st)
{
    bool write = st.kind == kStepWrite || st.compact();
    if (!write && st.kind != kStepJump)
        return;
    uint8_t reg = st.writeReg();
    if (reg == kDmactl || reg == kGractl || reg == kPmbase) {
        sc.regs[reg] = st.value;
        sc.on = dmaOn(sc.regs, sc.why) || sc.on;
    } else if (write && reg <= 12)
        scanWrite(sc, reg, st.value);
}

// The scan of `in` up to its writes now: from the start when the input or the top it began with
// differs. Its own function, out of walk, for the registers of its loops.
__attribute__((noinline)) void frameScan(const PresentInput& in)
{
    Scan& sc = s_scan;
    const uint8_t dma[3] = {in.top[kDmactl], in.top[kGractl], in.top[kPmbase]};
    bool same = sc.in == &in && sc.frame == in.frame && sc.steps <= in.nsteps &&
                sc.npm <= in.npm && sc.over == in.notedOver;
    for (int i = 0; same && i < 13; i++)
        same = sc.top[i] == in.top[i];
    for (int i = 0; same && i < 3; i++)
        same = sc.dma[i] == dma[i];
    if (!same) {
        sc.in = &in;
        sc.frame = in.frame;
        sc.over = in.notedOver;
        sc.steps = 0;
        sc.noted = 0;
        sc.npm = 0;
        for (int i = 0; i < 13; i++)
            sc.top[i] = in.top[i];
        for (int i = 0; i < 3; i++)
            sc.dma[i] = dma[i];
        sc.regs[kDmactl] = dma[0];
        sc.regs[kGractl] = dma[1];
        sc.regs[kPmbase] = dma[2];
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
    // the steps: those the input noted (present.cpp), or every one past its list. A noted step
    // is a write or jump of the DMA registers or a write of HPOS or SIZE (present.cpp, noted);
    // the HPOS writes, most of them, are taken here
    if (!in.notedOver) {
        const uint16_t* nt = in.noted;
        const PresentStep* step = in.step;
        uint8_t* xmin = sc.xmin;
        uint8_t* xmax = sc.xmax;
        uint8_t k = sc.noted, n = in.nnoted;
        for (; k < n; k++) {
            const PresentStep& st = step[nt[k]];
            uint8_t r = st.writeReg();
            if (r >= 8) {
                scanStep(sc, st);
                continue;
            }
            uint8_t v = st.value;
            if (v < xmin[r])
                xmin[r] = v;
            if (v > xmax[r])
                xmax[r] = v;
        }
        sc.noted = k;
        return;
    }
    for (; sc.steps < in.nsteps; sc.steps++)
        scanStep(sc, in.step[sc.steps]);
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

// The pairs walk tests and the objects they need, kept while what they come from is the last
// choice's: the scan's extents, including the top's HPOS and SIZE, and the bits set so far.
typedef uint32_t __attribute__((may_alias)) Long;
struct Choice {
    bool valid;
    Long ext[6];                // the scan's xmin, xmax and width
    Long pp, mp;                // s_pp, s_mp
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
    return c.valid &&
           c.ext[0] == e[0] && c.ext[1] == e[1] && c.ext[2] == e[2] &&
           c.ext[3] == e[3] && c.ext[4] == e[4] && c.ext[5] == e[5] &&
           c.pp == *(const Long*)s_pp && c.mp == *(const Long*)s_mp;
}

__attribute__((noinline)) void choosePairs()
{
    uint8_t xlo[8], xhi[8];
    frameExtents(s_scan, xlo, xhi);
    uint8_t pp = 0, need = 0;
    uint16_t mp = 0;
    for (int k = 0; k < 6; k++) {
        int p = kPairP[k], q = kPairQ[k];
        if (!(s_pp[p] & (1 << q)) && xlo[p] < xhi[q] && xlo[q] < xhi[p]) {
            pp = (uint8_t)(pp | (1 << k));
            need = (uint8_t)(need | (1 << p) | (1 << q));
        }
    }
    for (int k = 0; k < 4; k++) {
        uint8_t pending = (uint8_t)(~s_mp[k] & 0x0F);
        uint8_t lo = xlo[4 + k], hi = xhi[4 + k];
        // This missile cannot add a bit if all its bits are set or its extent is off screen.
        if (!pending || lo >= hi)
            continue;
        uint8_t matches = 0;
        for (int p = 0; pending; p++, pending >>= 1)
            if ((pending & 1) && lo < xhi[p] && xlo[p] < hi)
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
    c.pp = *(const Long*)s_pp;
    c.mp = *(const Long*)s_mp;
    c.pairs = pp;
    c.need = need;
    c.mps = mp;
    c.valid = true;
}

// Pair (a, b), a a player, b a player or a missile, on the lines of `rows` (both may hold bytes
// there): in runs where their HPOS, SIZE and the DMA are the same, a line in a run whose spans
// meet is tested, until the pair meets. True if it met.
bool pairMeets(int a, int b, const uint32_t* rows)
{
    Obj oa, ob;
    int nd;
    const PmDma* dma = 0;
    const PmDma* dmaEnd = 0;
    int end = -1;               // the current run's end; -1 before the first
    bool meet = false;
    for (int w = 0; w < 8; w++) {
        uint32_t m = rows[w];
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
    // each object's colour clocks over the frame, from the input; the pairs whose bit is not
    // set yet and whose clocks meet, and the objects they need
    if (!sameChoice())
        choosePairs();
    uint8_t pp = s_choice.pairs, need = s_choice.need;
    uint16_t mp = s_choice.mps;
    if (!pp && !mp)
        return 0;
    // the needed objects' rows that may hold a byte as ANTIC fetched it, in [first, last):
    // memory's, with any kept byte applied to its own page
    uint32_t span[8], rows[5][8];
    rowSpan(first, last, span);
    bool anyKept = rt_coll_n != 0;
    if (anyKept)
        scanKeptRows();
    for (int k = 0; k < 5; k++) {
        if (!(need & (1 << k)))
            continue;
        int page = k == 4 ? 0 : k + 1;
        const uint32_t* r = objectRows(page);
        if (anyKept) {
            for (int w = 0; w < 8; w++)
                rows[k][w] = ((r[w] & ~s_keptMask[page][w]) | s_keptRows[page][w]) & span[w];
        } else {
            for (int w = 0; w < 8; w++)
                rows[k][w] = r[w] & span[w];
        }
    }
    // a pair whose objects share a row is walked: the registers by line are built for the first
    bool begun = false;
    for (int k = 0; k < 10; k++) {
        // k < 6: player pair k; k >= 6: player k - 6 against the missiles
        int p = k < 6 ? kPairP[k] : k - 6;
        uint16_t ms = k < 6 ? 0 : (uint16_t)(mp & (0x1111 << p));
        if (k < 6 ? !(pp & (1 << k)) : !ms)
            continue;
        const uint32_t* rq = rows[k < 6 ? kPairQ[k] : 4];
        uint32_t both[8], any = 0;
        for (int w = 0; w < 8; w++)
            any |= both[w] = rows[p][w] & rq[w];
        if (!any)
            continue;
        if (!begun) {
            const char* why = presentPmBegin(in);
            if (why)
                return why;
            begun = true;
        }
        if (k < 6) {
            int q = kPairQ[k];
            if (pairMeets(p, q, both)) {
                s_pp[p] = (uint8_t)(s_pp[p] | (1 << q));
                s_pp[q] = (uint8_t)(s_pp[q] | (1 << p));
            }
            continue;
        }
        for (int m = 0; m < 4; m++)
            if ((ms & (1 << (4 * m + p))) && pairMeets(p, 4 + m, both))
                s_mp[m] = (uint8_t)(s_mp[m] | (1 << p));
    }
    return 0;
}

}  // namespace

void (*g_collideBefore)(int line, int cycle) = 0;

void collideAt(int line)
{
    if (g_collideBefore)
        g_collideBefore(line, 0);
    accessAt(line);
}

void collideStore(uint16_t addr, int line)
{
    if (g_collideBefore)
        g_collideBefore(line, 0);
    rt_coll_dirty = (uint8_t)(rt_coll_dirty | (1 << ((addr >> 8) & 7)));
    accessAt(line);
    collideKeep(addr);
}

void collideMemory() { rt_coll_dirty = 0xF8; }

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
    for (int k = 0; k < 4; k++)
        s_pp[k] = s_mp[k] = 0;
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
    return reg < 0x0C ? s_mp[reg - 0x08] : s_pp[reg - 0x0C];
}

const char* collideFrame()
{
    if (g_collideBefore)
        g_collideBefore(kLines, 0);
    const char* why = walk(kLines);
    for (uint16_t k = 0; k < rt_coll_n; k++)
        rt_coll_valid[rt_coll_list[k]] = 0;
    if (s_keptScanned) {
        for (int p = 0; p < 5; p++)
            for (int w = 0; w < 8; w++)
                s_keptMask[p][w] = s_keptRows[p][w] = 0;
        s_keptScanned = 0;
    }
    rt_coll_klo = 256;
    rt_coll_khi = 0;
    rt_coll_n = 0;
    s_at = 0;
    s_walked = 0;
    rt_coll_row = -1;
    rt_coll_next = 0;
    return why;
}
