// The presenter: ANTIC's playfield and GTIA's colours as Amiga bitplanes and a copper list
// (docs/runtime.md, "The presenter"; docs/architecture.md, "ANTIC playfield").
//
// The frame it presents is the guest frame that just ended: the chip registers as the VBI left
// them (rt_present_top, at the end of each VBI delivery, or before the first DLI's handler when
// a DLI preempts the deferred VBI), the registers after each DLI (rt_present_dli, after each
// handler), and the guest memory now. The VBI delivery freezes them (presentSwap) at each
// vertical blank and, after the OS's VBI and the deferred VBI, builds the frame (presentBuild:
// the walk, the copper list, the marks cleared) and converts its lines (presentConvert, which
// the next VBI may preempt); the copper list shows from the next vertical blank. presentFrame
// does both, for the host.
//
// - The display list is walked from DLIST each frame (T9: display lists are not marked).
// - One slot of three bitplanes per Atari scanline 8-247, 40 bytes a plane: slot n is Amiga
//   line 44 + n, so the copper sets the plane pointers once and the modulo is 0.
// - Each display-list instruction's lines are converted again when what they show changes (the
//   mode, the lines, the address, CHBASE, CHACTL) or a granule they read is dirty (T9): their
//   screen bytes, or the glyphs their characters use (a bitmap per line against a bitmap per
//   character set). The marks are cleared after the walk, as longwords, and before the lines
//   are converted: a write meanwhile marks its granule again for the next frame.
// - The colour indexes: 0 COLBK, 1-4 COLPF0-3, 5 mode 2's foreground (COLPF2's hue, COLPF1's
//   luminance). The border is COLOR00, COLBK, as on the Atari.
// - A DLI's registers take effect from the scanline after the DLI's (the last of its mode
//   line), and the copper requests a copper interrupt at the DLI's own scanline (entries.s's
//   rt_level3 runs the handler).
// - A frame whose display list bytes, registers and marks are those of the last frame built
//   builds nothing: the copper list on show stays (PresentStats.built is 0). One that differs
//   from it only in colours builds the copper list alone, from the DLI lines the walk recorded.
// - Modes 2, 4, 6, 7 and 8 at normal width are built. Anything else the game turns out to show
//   is a loud stop: another mode or width, HSCROL or VSCROL, CHACTL's reflection, GTIA's modes.

#include "runtime.h"
#include "palette.h"

extern "C" uint8_t rt_chip_latch[0x50];

PresentTarget g_present = {};
PresentInput g_presentIn[2] = {};
uint8_t g_presentCollect = 0;
PresentStats g_presentStats = {};
PresentChange g_presentChanges[kPresentMaxChanges];

namespace {

// the latch's indexes (chips.cpp)
const uint8_t kColpf0 = 0x16, kColbk = 0x1A, kPrior = 0x1B;
const uint8_t kDmactl = 0x40, kChactl = 0x41, kDlistl = 0x42, kDlisth = 0x43, kChbase = 0x49;

// Amiga custom registers, as copper MOVE targets
const uint16_t kDiwstrt = 0x08E, kDiwstop = 0x090, kDdfstrt = 0x092, kDdfstop = 0x094;
const uint16_t kBplcon0 = 0x100, kBplcon1 = 0x102, kBplcon2 = 0x104, kBpl1mod = 0x108,
               kBpl2mod = 0x10A, kBpl1pth = 0x0E0, kColor00 = 0x180, kIntreq = 0x09C;

const int kLast = kPresentFirst + kPresentLines;     // the first scanline past the display

// What a display-list instruction's lines show, cached at its first slot. An instruction that
// covers slots invalidates the cache of the slots after its first.
struct Line {
    uint8_t mode, h, chbase, chactl;
    uint16_t ms;
};
const uint8_t kInvalid = 0xFF;
Line s_line[kPresentLines];
// the glyphs the instruction's characters use, one bit each, at its first slot (convert's)
uint32_t s_used[kPresentLines][4];

// mode 4: a glyph byte's four pixels as the three planes' bytes, without and with bit 7's COLPF3
uint32_t s_mode4[2][256];
// modes 6 and 7: a glyph byte with each pixel doubled
uint16_t s_double[256];
bool s_tables = false;
// the frame being presented: the input presentSwap froze
const PresentInput* s_in = &g_presentIn[1];

void buildTables()
{
    for (int inv = 0; inv < 2; inv++)
        for (int b = 0; b < 256; b++) {
            uint32_t planes = 0;
            for (int k = 0; k < 4; k++) {
                int v = (b >> (6 - 2 * k)) & 3;
                int idx = (v == 3 && inv) ? 4 : v;
                for (int p = 0; p < 3; p++)
                    if ((idx >> p) & 1)
                        planes |= (uint32_t)(0xC0 >> (2 * k)) << (8 * p);
            }
            s_mode4[inv][b] = planes;
        }
    for (int b = 0; b < 256; b++) {
        uint16_t d = 0;
        for (int k = 0; k < 8; k++)
            if (b & (0x80 >> k))
                d |= (uint16_t)(0xC000 >> (2 * k));
        s_double[b] = d;
    }
    for (int i = 0; i < kPresentLines; i++)
        s_line[i].mode = kInvalid;
    s_tables = true;
}

// ANTIC's counters: the display list's wraps at 1 KB, the screen's at 4 KB.
inline uint16_t dlNext(uint16_t a) { return (uint16_t)((a & 0xFC00) | ((a + 1) & 0x03FF)); }
inline uint16_t msAdd(uint16_t a, uint16_t n) { return (uint16_t)((a & 0xF000) | ((a + n) & 0x0FFF)); }

const uint8_t kHeight[16] = {0, 0, 8, 10, 8, 16, 8, 16, 8, 4, 4, 2, 1, 2, 1, 1};
const uint8_t kBytes[16] = {0, 0, 40, 40, 40, 40, 20, 20, 10, 10, 20, 20, 20, 40, 40, 40};

// A character set's marks, once a frame: the sets in use, and their dirty glyphs, one bit
// each. A glyph is 8 bytes, one granule: glyph c of the set at base is granule base / 8 + c.
struct SetUse {
    uint16_t base, size;
    bool dirty;
    uint32_t glyphs[4];
};
SetUse s_sets[8];
uint8_t s_nsets;
// The screen bytes the walk read, for clearing their marks.
struct Span {
    uint16_t addr;
    uint8_t bytes;
};
Span s_spans[kPresentLines];
uint8_t s_nspans;

// ---- the last frame built, for the frames that change nothing -----------------------------
// The registers a frame depends on: DMACTL, CHACTL, CHBASE, PRIOR, COLBK and COLPF0-3.
const int kSigRegs = 9;
void sigRegs(const uint8_t* regs, uint8_t* out)
{
    out[0] = regs[kDmactl];
    out[1] = regs[kChactl];
    out[2] = regs[kChbase];
    out[3] = regs[kPrior];
    out[4] = regs[kColbk];
    out[5] = regs[kColpf0];
    out[6] = regs[kColpf0 + 1];
    out[7] = regs[kColpf0 + 2];
    out[8] = regs[kColpf0 + 3];
}
// What differs from a signature: kStructure (DMACTL, CHACTL, CHBASE, PRIOR), kColours (the rest)
const int kSigStructure = 4;
const uint8_t kStructure = 1, kColours = 2;
uint8_t sigDiff(const uint8_t* regs, const uint8_t* sig)
{
    uint8_t now[kSigRegs];
    sigRegs(regs, now);
    uint8_t d = 0;
    for (int i = 0; i < kSigRegs; i++)
        if (now[i] != sig[i])
            d |= i < kSigStructure ? kStructure : kColours;
    return d;
}
// the display list's bytes the walk read, as runs of consecutive addresses
const int kSigDl = 256, kSigRuns = 8;
struct Run {
    uint16_t addr;
    uint16_t at, n;     // their bytes: s_sigDl[at..at + n)
};
uint8_t s_sigDl[kSigDl];
Run s_runs[kSigRuns];
uint8_t s_nruns;
uint16_t s_sigDlLen;
bool s_sigOver;
uint8_t s_sigTop[kSigRegs];
uint8_t s_sigDli[kPresentMaxDli][kSigRegs];
uint8_t s_sigUsed;      // the DLIs' registers the frame used
uint8_t s_sigReq;       // the DLIs it requested
uint8_t s_dliAt[kPresentLines];   // their scanlines
uint16_t s_sigDlist;
bool s_sigValid = false;
// the granules the frame reads, rounded out to longwords (4 granules)
struct Range {
    uint16_t first, n;  // the first granule (a multiple of 4), and the longwords
};
const int kRanges = 16;
Range s_ranges[kRanges];
uint8_t s_nranges;
bool s_rangesOver;

uint8_t dlRead(uint16_t a)
{
    uint8_t v = guestRead(a);
    if (s_sigDlLen == kSigDl) {
        s_sigOver = true;
        return v;
    }
    Run* r = s_nruns ? &s_runs[s_nruns - 1] : 0;
    if (!r || (uint16_t)(r->addr + r->n) != a) {
        if (s_nruns == kSigRuns) {
            s_sigOver = true;
            return v;
        }
        r = &s_runs[s_nruns++];
        r->addr = a;
        r->at = s_sigDlLen;
        r->n = 0;
    }
    s_sigDl[s_sigDlLen++] = v;
    r->n++;
    return v;
}

// granules first to last, as a longword range; merged into the last range when they meet it
void addRange(uint16_t first, uint16_t last)
{
    uint16_t a = (uint16_t)(first & ~3u), b = (uint16_t)((last | 3u) + 1);
    if (s_nranges) {
        Range& r = s_ranges[s_nranges - 1];
        uint16_t re = (uint16_t)(r.first + 4 * r.n);
        if (a >= r.first && a <= re) {
            if (b > re)
                r.n = (uint16_t)((b - r.first) / 4);
            return;
        }
    }
    if (s_nranges == kRanges) {
        s_sigOver = true;
        s_rangesOver = true;
        return;
    }
    s_ranges[s_nranges].first = a;
    s_ranges[s_nranges].n = (uint16_t)((b - a) / 4);
    s_nranges++;
}

// What this frame shares with the last one built: kSame when its registers, display list and
// marks are the same, kRecolour when only colours differ, else kRebuild.
const int kRebuild = 0, kRecolour = 1, kSame = 2;
int compareLast()
{
    const PresentInput& in = *s_in;
    if (!s_sigValid)
        return kRebuild;
    const uint8_t* top = in.top;
    if ((uint16_t)(top[kDlistl] | top[kDlisth] << 8) != s_sigDlist)
        return kRebuild;
    uint8_t used = in.dlis < s_sigReq ? in.dlis : s_sigReq;
    if (used > kPresentMaxDli)
        used = kPresentMaxDli;
    if (used != s_sigUsed)
        return kRebuild;
    uint8_t d = sigDiff(top, s_sigTop);
    for (uint8_t i = 0; i < used && !(d & kStructure); i++)
        d |= sigDiff(in.dli[i], s_sigDli[i]);
    if (d & kStructure)
        return kRebuild;
    for (uint8_t i = 0; i < s_nruns; i++) {
        const uint8_t* b = s_sigDl + s_runs[i].at;
        const uint8_t* g = rt_guest + s_runs[i].addr;
        for (uint16_t k = s_runs[i].n; k; k--)
            if (*g++ != *b++)
                return kRebuild;
    }
    for (uint8_t i = 0; i < s_nranges; i++) {
        const uint32_t* p = (const uint32_t*)(rt_dirty + s_ranges[i].first);
        uint16_t k = s_ranges[i].n;
        for (; k >= 4; k -= 4, p += 4)
            if (p[0] | p[1] | p[2] | p[3])
                return kRebuild;
        for (; k; k--)
            if (*p++)
                return kRebuild;
    }
    return d ? kRecolour : kSame;
}

// The marks of granules first to last (inclusive): whether any is set, or clear them.
bool granulesDirty(uint16_t first, uint16_t last)
{
    const uint8_t* p = rt_dirty + first;
    for (uint16_t n = (uint16_t)(last - first); ; n--) {
        if (*p++)
            return true;
        if (!n)
            return false;
    }
}
void granulesClear(uint16_t first, uint16_t last)
{
    uint8_t* p = rt_dirty + first;
    for (uint16_t n = (uint16_t)(last - first); ; n--) {
        *p++ = 0;
        if (!n)
            return;
    }
}
// `bytes` screen bytes from ms, which wrap at 4 KB as ANTIC's counter does
bool spanDirty(uint16_t ms, uint8_t bytes)
{
    uint16_t last = msAdd(ms, (uint16_t)(bytes - 1));
    if (last < ms)      // wrapped: the block's end, then its start
        return granulesDirty((uint16_t)(ms >> 3), (uint16_t)((ms | 0x0FFF) >> 3)) ||
               granulesDirty((uint16_t)((ms & 0xF000) >> 3), (uint16_t)(last >> 3));
    return granulesDirty((uint16_t)(ms >> 3), (uint16_t)(last >> 3));
}
void spanClear(uint16_t ms, uint8_t bytes)
{
    uint16_t last = msAdd(ms, (uint16_t)(bytes - 1));
    if (last < ms) {
        granulesClear((uint16_t)(ms >> 3), (uint16_t)((ms | 0x0FFF) >> 3));
        granulesClear((uint16_t)((ms & 0xF000) >> 3), (uint16_t)(last >> 3));
    } else
        granulesClear((uint16_t)(ms >> 3), (uint16_t)(last >> 3));
}

const char* useSet(uint16_t base, uint16_t size, const SetUse*& use)
{
    for (uint8_t i = 0; i < s_nsets; i++)
        if (s_sets[i].base == base && s_sets[i].size == size) {
            use = &s_sets[i];
            return 0;
        }
    if (s_nsets == 8)
        return "the presenter: more than 8 character sets in a frame";
    SetUse& u = s_sets[s_nsets++];
    u.base = base;
    u.size = size;
    u.dirty = false;
    for (int k = 0; k < 4; k++)
        u.glyphs[k] = 0;
    // the set's granules as longwords: a set is 512 or 1024 bytes on its own boundary
    const uint32_t* p = (const uint32_t*)(rt_dirty + (base >> 3));
    for (uint16_t k = 0; k < size >> 5; k++)
        if (p[k]) {
            const uint8_t* b = (const uint8_t*)(p + k);
            for (int j = 0; j < 4; j++)
                if (b[j]) {
                    uint16_t c = (uint16_t)(4 * k + j);
                    u.glyphs[c >> 5] |= 1UL << (c & 31);
                }
            u.dirty = true;
        }
    use = &u;
    return 0;
}

// A mode line's screen bytes, with ANTIC's 4 KB wrap.
void fetch(uint16_t ms, uint8_t bytes, uint8_t* out)
{
    if ((ms & 0x0FFF) + bytes <= 0x1000) {
        const uint8_t* p = rt_guest + ms;
        for (uint8_t i = 0; i < bytes; i++)
            out[i] = p[i];
    } else
        for (uint8_t i = 0; i < bytes; i++)
            out[i] = guestRead(msAdd(ms, i));
}

// The `h` scanlines of a mode line from slot `first` (h already cut at the display's end).
void convert(int first, int h, const Line& key, uint16_t cbase)
{
    uint8_t* p0 = g_present.planes + first * kPresentBytes;
    g_presentStats.converted += (uint32_t)h;
    if (key.mode == 0) {
        for (int p = 0; p < 3; p++) {
            uint32_t* q = (uint32_t*)(p0 + p * kPresentPlane);
            for (int i = 0; i < h * kPresentBytes / 4; i++)
                q[i] = 0;
        }
        return;
    }
    uint8_t codes[40];
    uint8_t bytes = kBytes[key.mode];
    fetch(key.ms, bytes, codes);
    uint32_t* used = s_used[first];
    for (int k = 0; k < 4; k++)
        used[k] = 0;
    if (key.mode != 8) {
        uint8_t mask = key.mode <= 4 ? 0x7F : 0x3F;
        for (uint8_t i = 0; i < bytes; i++) {
            uint8_t g = codes[i] & mask;
            used[g >> 5] |= 1UL << (g & 31);
        }
    }
    for (int r = 0; r < h; r++, p0 += kPresentBytes) {
        uint8_t* p1 = p0 + kPresentPlane;
        uint8_t* p2 = p1 + kPresentPlane;
        switch (key.mode) {
        case 2: {
            const uint8_t* font = rt_guest + (uint16_t)(cbase + r);
            for (int i = 0; i < 40; i++) {
                uint8_t c = codes[i];
                uint8_t g = font[(c & 0x7F) << 3];
                if (c & 0x80) {
                    if (key.chactl & 1)
                        g = 0;
                    if (key.chactl & 2)
                        g = (uint8_t)~g;
                }
                p0[i] = 0xFF;
                p1[i] = (uint8_t)~g;
                p2[i] = g;
            }
            break;
        }
        case 4: {
            const uint8_t* font = rt_guest + (uint16_t)(cbase + r);
            for (int i = 0; i < 40; i++) {
                uint8_t c = codes[i];
                uint32_t t = s_mode4[c >> 7][font[(c & 0x7F) << 3]];
                p0[i] = (uint8_t)t;
                p1[i] = (uint8_t)(t >> 8);
                p2[i] = (uint8_t)(t >> 16);
            }
            break;
        }
        case 6:
        case 7: {
            const uint8_t* font = rt_guest + (uint16_t)(cbase + (key.mode == 7 ? r >> 1 : r));
            for (int i = 0; i < 40; i += 2) {
                uint8_t c = codes[i >> 1];
                uint16_t d = s_double[font[(c & 0x3F) << 3]];
                uint8_t hi = (uint8_t)(d >> 8), lo = (uint8_t)d;
                uint8_t idx = (uint8_t)((c >> 6) + 1);
                p0[i] = (idx & 1) ? hi : 0;
                p0[i + 1] = (idx & 1) ? lo : 0;
                p1[i] = (idx & 2) ? hi : 0;
                p1[i + 1] = (idx & 2) ? lo : 0;
                p2[i] = (idx & 4) ? hi : 0;
                p2[i + 1] = (idx & 4) ? lo : 0;
            }
            break;
        }
        case 8:
            for (int i = 0; i < 10; i++) {
                uint8_t b = codes[i];
                for (int j = 0; j < 4; j++) {
                    uint8_t v = (uint8_t)((b >> (6 - 2 * j)) & 3);
                    p0[4 * i + j] = (v & 1) ? 0xFF : 0;
                    p1[4 * i + j] = (v & 2) ? 0xFF : 0;
                    p2[4 * i + j] = 0;
                }
            }
            break;
        }
    }
}

// The conversions the walk found, which presentConvert makes after the marks are cleared: a
// write meanwhile marks its granule again, for the next frame.
struct Pending {
    int16_t first, h;
    Line key;
    uint16_t cbase;
};
Pending s_pend[kPresentLines];
uint8_t s_npend = 0;

// The lines of one display-list instruction, from scanline `line`: to convert when what they
// show changed, their screen bytes are dirty, or a glyph they use is.
void showLines(int line, const Line& key, bool spanDirty, uint16_t cbase, const SetUse* set)
{
    int first = line - kPresentFirst;
    int h = key.h;
    if (line + h > kLast)
        h = kLast - line;
    Line& c = s_line[first];
    const uint32_t* u = s_used[first];
    if (!spanDirty && c.mode == key.mode && c.h == key.h && c.ms == key.ms &&
        c.chbase == key.chbase && c.chactl == key.chactl &&
        !(set && set->dirty && ((u[0] & set->glyphs[0]) | (u[1] & set->glyphs[1]) |
                                (u[2] & set->glyphs[2]) | (u[3] & set->glyphs[3]))))
        return;
    c = key;
    for (int r = 1; r < h; r++)
        s_line[first + r].mode = kInvalid;
    Pending& q = s_pend[s_npend++];
    q.first = (int16_t)first;
    q.h = (int16_t)h;
    q.key = key;
    q.cbase = cbase;
}

// ---- the copper list ----------------------------------------------------------------------
// Room is checked before each line's instructions: a WAIT (two at line 255), the DLI request,
// and the colours.
const int kLineWords = 4 + 2 + 2 * kPresentColours;
uint16_t* s_cop;
uint16_t* s_copEnd;
int s_copLine;          // the Amiga line the last WAIT waited for, -1 before any

#define MOVE(reg, v) (*s_cop++ = (uint16_t)(reg), *s_cop++ = (uint16_t)(v))

// WAIT for the start of Atari scanline s (Amiga line kPresentTop + s - 8)
void waitLine(int s)
{
    int v = kPresentTop + s - kPresentFirst;
    if (v == s_copLine)
        return;
    if (v > 255 && s_copLine <= 255) {     // past line 255: wait for its end first
        *s_cop++ = 0xFFDF;
        *s_cop++ = 0xFFFE;
    }
    *s_cop++ = (uint16_t)(((v & 0xFF) << 8) | 0x07);
    *s_cop++ = 0xFFFE;
    s_copLine = v;
}

// the colour registers' bytes: COLBK, COLPF0-3, and mode 2's foreground
uint8_t s_col[kPresentColours];
void setColours(int line, const uint8_t* regs, bool all)
{
    uint8_t c[kPresentColours];
    c[0] = regs[kColbk];
    c[1] = regs[kColpf0];
    c[2] = regs[kColpf0 + 1];
    c[3] = regs[kColpf0 + 2];
    c[4] = regs[kColpf0 + 3];
    c[5] = (uint8_t)((c[3] & 0xF0) | (c[2] & 0x0F));
    bool any = all;
    for (int i = 0; i < kPresentColours && !any; i++)
        any = c[i] != s_col[i];
    if (!any)
        return;
    if (!all)
        waitLine(line);
    for (int i = 0; i < kPresentColours; i++)
        if (all || c[i] != s_col[i]) {
            MOVE(kColor00 + 2 * i, kAtariPalette[c[i]]);
            s_col[i] = c[i];
        }
    if (g_presentStats.changes < kPresentMaxChanges) {
        PresentChange& ch = g_presentChanges[g_presentStats.changes];
        ch.line = (uint8_t)line;
        for (int i = 0; i < kPresentColours; i++)
            ch.colour[i] = c[i];
    }
    g_presentStats.changes++;
}

// The copper list: the display's set-up, the top's colours, and at each DLI's scanline the
// copper interrupt and, from the line after, the colours its handler left.
const char* emitCopper(int list, bool on)
{
    const PresentInput& in = *s_in;
    s_cop = g_present.copper[list];
    s_copEnd = s_cop + kPresentCopperWords - 2;
    s_copLine = -1;
    g_presentStats.changes = 0;
    MOVE(kDiwstrt, (kPresentTop << 8) | 0x81);
    MOVE(kDiwstop, ((kPresentTop + kPresentLines) & 0xFF) << 8 | 0xC1);
    MOVE(kDdfstrt, 0x0038);
    MOVE(kDdfstop, 0x00D0);
    MOVE(kBplcon0, on ? 0x3200 : 0x0200);
    MOVE(kBplcon1, 0);
    MOVE(kBplcon2, 0);
    MOVE(kBpl1mod, 0);
    MOVE(kBpl2mod, 0);
    for (int p = 0; p < 3; p++) {
        uint32_t a = g_present.planesChip + (uint32_t)p * kPresentPlane;
        MOVE(kBpl1pth + 4 * p, a >> 16);
        MOVE(kBpl1pth + 4 * p + 2, a);
    }
    setColours(kPresentFirst, in.top, true);
    MOVE(kColor00 + 2 * 6, 0);
    MOVE(kColor00 + 2 * 7, 0);
    for (uint8_t i = 0; i < s_sigReq; i++) {
        int d = s_dliAt[i];
        if (s_cop + kLineWords > s_copEnd)
            return "the presenter: the copper list is full";
        waitLine(d);
        MOVE(kIntreq, 0x8010);
        if (i < in.dlis && i < kPresentMaxDli && d + 1 < kLast)
            setColours(d + 1, in.dli[i], false);
    }
    *s_cop++ = 0xFFFF;
    *s_cop++ = 0xFFFE;
    g_presentStats.copperWords[list] = (uint16_t)(s_cop - g_present.copper[list]);
    g_presentStats.dlis = s_sigReq;
    return 0;
}

const char* checkRegs(const uint8_t* regs)
{
    if (regs[kPrior] & 0xC0)
        return "the presenter: a GTIA mode (PRIOR bits 6-7)";
    if (regs[kChactl] & 0x04)
        return "the presenter: CHACTL's vertical reflection";
    return 0;
}

}  // namespace

extern "C" void rt_present_top()
{
    PresentInput& c = g_presentIn[g_presentCollect];
    if (c.topTaken)
        return;
    uint32_t* d = (uint32_t*)c.top;
    const uint32_t* s = (const uint32_t*)rt_chip_latch;
    for (int i = 0; i < 0x50 / 4; i++)
        d[i] = s[i];
    c.topTaken = 1;
}

extern "C" void rt_present_dli()
{
    PresentInput& c = g_presentIn[g_presentCollect];
    if (c.dlis < kPresentMaxDli) {
        uint32_t* d = (uint32_t*)c.dli[c.dlis];
        const uint32_t* s = (const uint32_t*)rt_chip_latch;
        for (int i = 0; i < 0x50 / 4; i++)
            d[i] = s[i];
    }
    if (c.dlis < 255)
        c.dlis++;
}

void presentRestart()
{
    PresentInput& c = g_presentIn[g_presentCollect];
    c.topTaken = 0;
    c.dlis = 0;
}

void presentSwap()
{
    s_in = &g_presentIn[g_presentCollect];
    g_presentCollect ^= 1;
    PresentInput& c = g_presentIn[g_presentCollect];
    c.topTaken = 0;
    c.dlis = 0;
}

namespace {

// The frame presentSwap froze, by the walk, or by the copper list alone when only colours changed.
const char* build(int list)
{
    g_presentStats.built = 0;
    int same = compareLast();
    if (same == kSame) {
        g_presentStats.unchanged++;
        return 0;
    }
    const uint8_t* regs = s_in->top;
    uint8_t dmactl = regs[kDmactl];
    bool on = (dmactl & 0x20) && (dmactl & 0x03);
    if (same == kRecolour) {
        for (uint8_t i = 0; i < s_sigUsed; i++)
            sigRegs(s_in->dli[i], s_sigDli[i]);
        sigRegs(regs, s_sigTop);
        const char* why = emitCopper(list, on);
        if (why)
            return why;
        g_presentStats.recoloured++;
        g_presentStats.built = 1;
        g_presentStats.frames++;
        return 0;
    }
    s_sigValid = false;
    s_nruns = 0;
    s_sigDlLen = 0;
    s_sigOver = false;
    s_nranges = 0;
    s_rangesOver = false;
    s_nsets = 0;
    s_nspans = 0;
    s_npend = 0;
    const char* why = checkRegs(regs);
    if (why)
        return why;
    if (on && (dmactl & 0x03) != 2)
        return "the presenter: a playfield width other than normal (DMACTL bits 0-1)";

    int line = kPresentFirst;
    uint8_t nextDli = 0;
    if (on) {
        uint16_t dl = (uint16_t)(regs[kDlistl] | regs[kDlisth] << 8);
        uint16_t ms = 0;
        while (line < kLast) {
            uint8_t ins = dlRead(dl);
            dl = dlNext(dl);
            uint8_t mode = ins & 0x0F;
            int h;
            if (mode == 1) {                // JMP, or JVB: the rest of the frame is blank
                if (ins & 0x80)
                    return "the presenter: a DLI on a jump instruction";
                if (ins & 0x40)
                    break;
                dl = (uint16_t)(dlRead(dl) | dlRead(dlNext(dl)) << 8);
                h = 1;
                Line key = {0, 1, 0, 0, 0};
                showLines(line, key, false, 0, 0);
            } else if (mode == 0) {
                h = ((ins >> 4) & 7) + 1;
                Line key = {0, (uint8_t)h, 0, 0, 0};
                showLines(line, key, false, 0, 0);
            } else {
                if (ins & 0x40) {           // LMS
                    ms = (uint16_t)(dlRead(dl) | dlRead(dlNext(dl)) << 8);
                    dl = dlNext(dlNext(dl));
                }
                if (ins & 0x30)
                    return "the presenter: HSCROL or VSCROL in a display list";
                if (mode != 2 && mode != 4 && mode != 6 && mode != 7 && mode != 8)
                    return "the presenter: an ANTIC mode other than 2, 4, 6, 7 and 8";
                h = kHeight[mode];
                uint8_t bytes = kBytes[mode];
                uint8_t chbase = mode == 8 ? (uint8_t)0 : regs[kChbase];
                uint8_t chactl = mode == 2 ? regs[kChactl] : (uint8_t)0;
                uint16_t cbase = mode <= 4 ? (uint16_t)((chbase & 0xFC) << 8)
                                           : (uint16_t)((chbase & 0xFE) << 8);
                const SetUse* set = 0;
                if (mode != 8) {
                    why = useSet(cbase, mode <= 4 ? 1024 : 512, set);
                    if (why)
                        return why;
                }
                bool dirty = spanDirty(ms, bytes);
                s_spans[s_nspans].addr = ms;
                s_spans[s_nspans].bytes = bytes;
                s_nspans++;
                Line key = {mode, (uint8_t)h, chbase, chactl, ms};
                showLines(line, key, dirty, cbase, set);
                ms = msAdd(ms, bytes);
            }
            if ((ins & 0x80) && line + h - 1 < kLast) {
                s_dliAt[nextDli] = (uint8_t)(line + h - 1);  // the DLI's scanline: the mode line's last
                if (nextDli < s_in->dlis && nextDli < kPresentMaxDli) {
                    regs = s_in->dli[nextDli];
                    sigRegs(regs, s_sigDli[nextDli]);
                    why = checkRegs(regs);
                    if (why)
                        return why;
                }
                nextDli++;
            }
            line += h;
        }
    }
    if (line < kLast) {
        Line key = {0, (uint8_t)(kLast - line), 0, 0, 0};
        showLines(line, key, false, 0, 0);
    }
    s_sigReq = nextDli;
    s_sigUsed = nextDli < s_in->dlis ? nextDli : s_in->dlis;
    if (s_sigUsed > kPresentMaxDli)
        s_sigUsed = kPresentMaxDli;
    why = emitCopper(list, on);
    if (why)
        return why;

    // the marks the walk read, and the ranges a frame that changes nothing checks
    for (uint8_t i = 0; i < s_nspans; i++) {
        uint16_t ms = s_spans[i].addr;
        uint16_t last = msAdd(ms, (uint16_t)(s_spans[i].bytes - 1));
        if (last < ms) {
            addRange((uint16_t)(ms >> 3), (uint16_t)((ms | 0x0FFF) >> 3));
            addRange((uint16_t)((ms & 0xF000) >> 3), (uint16_t)(last >> 3));
        } else
            addRange((uint16_t)(ms >> 3), (uint16_t)(last >> 3));
    }
    for (uint8_t i = 0; i < s_nsets; i++) {
        uint16_t g = s_sets[i].base >> 3;
        addRange(g, (uint16_t)(g + (s_sets[i].size >> 3) - 1));
    }
    // The marks, cleared as the longword ranges: a granule the rounding adds is no line's that
    // keeps its key, since a line reads the same bytes only while its key is the same. Past the
    // ranges' room, granule by granule.
    if (!s_rangesOver)
        for (uint8_t i = 0; i < s_nranges; i++) {
            uint32_t* p = (uint32_t*)(rt_dirty + s_ranges[i].first);
            for (uint16_t k = s_ranges[i].n; k; k--)
                *p++ = 0;
        }
    else {
        for (uint8_t i = 0; i < s_nspans; i++)
            spanClear(s_spans[i].addr, s_spans[i].bytes);
        for (uint8_t i = 0; i < s_nsets; i++) {
            uint16_t g = s_sets[i].base >> 3;
            granulesClear(g, (uint16_t)(g + (s_sets[i].size >> 3) - 1));
        }
    }
    const uint8_t* top = s_in->top;
    sigRegs(top, s_sigTop);
    s_sigDlist = (uint16_t)(top[kDlistl] | top[kDlisth] << 8);
    s_sigValid = !s_sigOver;
    g_presentStats.built = 1;
    g_presentStats.frames++;
    return 0;
}

}  // namespace

const char* presentBuild(int list)
{
    if (!s_tables)
        buildTables();
    s_npend = 0;
    return build(list);
}

void presentConvert()
{
    uint8_t n = s_npend;
    s_npend = 0;
    for (uint8_t i = 0; i < n; i++)
        convert(s_pend[i].first, s_pend[i].h, s_pend[i].key, s_pend[i].cbase);
}

const char* presentFrame(int list)
{
    const char* why = presentBuild(list);
    if (!why)
        presentConvert();
    return why;
}
