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
// - Players and missiles (buildSprites): player n on sprite n, missile n on sprite 4 + n, every
//   sprite in front of the playfield, as GTIA draws PRIOR $11 (players over the playfield, and
//   the fifth player's missiles in COLPF3 over the playfield and under the players). A
//   double-width player 2 or 3 shows its right half on sprite 4 or 6, as colour 3 of that pair.
//   Each copper list has its own sprite blocks, a word pair per scanline; a sprite's HPOS moves by
//   a copper MOVE to SPRxPOS at the first line it shows at the new position. HPOS and SIZE take
//   effect at the lines of their writes (presentPmWrite): a DLI's from the line after its own (a
//   line later for each WSYNC before it), main code's from the line it wrote on, or the next if
//   the writing instruction starts at or after cycle 28 (atari800's drawing point). Loud stops: a
//   PRIOR other than $11 with players or missiles on show (the fishbowl's $18: open work), a
//   double-width player 0 or 1, a quad-width player, a double-width player and a missile on one
//   line, double-line resolution, a PMBASE the translator does not mark (T9).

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
const uint8_t kColpm0 = 0x12, kColpf0 = 0x16, kColpf3 = 0x19, kColbk = 0x1A, kPrior = 0x1B,
              kGractl = 0x1D;
const uint8_t kDmactl = 0x40, kChactl = 0x41, kDlistl = 0x42, kDlisth = 0x43, kPmbase = 0x47,
              kChbase = 0x49;
const uint8_t kPmRegs = 0x0D;       // HPOSP0-3, HPOSM0-3, SIZEP0-3, SIZEM

// Amiga custom registers, as copper MOVE targets
const uint16_t kDiwstrt = 0x08E, kDiwstop = 0x090, kDdfstrt = 0x092, kDdfstop = 0x094;
const uint16_t kBplcon0 = 0x100, kBplcon1 = 0x102, kBplcon2 = 0x104, kBpl1mod = 0x108,
               kBpl2mod = 0x10A, kBpl1pth = 0x0E0, kColor00 = 0x180, kIntreq = 0x09C,
               kSpr0pth = 0x120, kSpr0pos = 0x140;
// The colour registers of the colour indexes (runtime.h, kPresentColours)
const uint8_t kColourReg[kPresentColours] = {0, 1, 2, 3, 4, 5, 17, 18, 21, 22, 25, 26, 27, 29, 30, 31};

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
// modes 6 and 7: a glyph byte with each pixel doubled (and a normal-width player)
uint16_t s_double[256];
// a double-width player's half: four bits, each four pixels
uint16_t s_quad[16];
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
    for (int b = 0; b < 16; b++) {
        uint16_t q = 0;
        for (int k = 0; k < 4; k++)
            if (b & (8 >> k))
                q |= (uint16_t)(0xF000 >> (4 * k));
        s_quad[b] = q;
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
// The registers a frame depends on: DMACTL, CHACTL, CHBASE, PRIOR, GRACTL, PMBASE, COLBK,
// COLPF0-3 and COLPM0-3.
const int kSigRegs = 15;
void sigRegs(const uint8_t* regs, uint8_t* out)
{
    out[0] = regs[kDmactl];
    out[1] = regs[kChactl];
    out[2] = regs[kChbase];
    out[3] = regs[kPrior];
    out[4] = regs[kGractl];
    out[5] = regs[kPmbase];
    out[6] = regs[kColbk];
    for (int i = 0; i < 4; i++) {
        out[7 + i] = regs[kColpf0 + i];
        out[11 + i] = regs[kColpm0 + i];
    }
}
// What differs from a signature: kStructure (DMACTL, CHACTL, CHBASE, PRIOR, GRACTL, PMBASE),
// kColours (the rest)
const int kSigStructure = 6;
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
// the players' and missiles' inputs of the frame built: the top's HPOS and SIZE, and the writes
uint8_t s_sigPmTop[kPmRegs];
PresentPmWrite s_sigPm[kPresentPmWrites];
uint8_t s_sigNpm;
// PM memory at PMBASE $A0 (T9 marks $A300-$A7FF), as longwords of granule marks
const uint16_t kPmGranules = (0xA000 + 0x300) >> 3, kPmLongs = (0x800 - 0x300) >> 5;

// Whether the players and missiles differ from the frame built: their registers or writes, or a
// mark in PM memory.
bool pmDiffers(const PresentInput& in)
{
    for (int r = 0; r < kPmRegs; r++)
        if (in.top[r] != s_sigPmTop[r])
            return true;
    if (in.npm != s_sigNpm || in.pmOver)
        return true;
    for (uint8_t i = 0; i < in.npm; i++) {
        const PresentPmWrite& a = in.pm[i];
        const PresentPmWrite& b = s_sigPm[i];
        if (a.dli != b.dli || a.line != b.line || a.reg != b.reg || a.value != b.value)
            return true;
    }
    const uint32_t* p = (const uint32_t*)(rt_dirty + kPmGranules);
    for (int k = 0; k < kPmLongs; k++)
        if (p[k])
            return true;
    return false;
}
void pmKeep(const PresentInput& in)
{
    for (int r = 0; r < kPmRegs; r++)
        s_sigPmTop[r] = in.top[r];
    s_sigNpm = in.npm;
    for (uint8_t i = 0; i < in.npm; i++)
        s_sigPm[i] = in.pm[i];
    uint32_t* p = (uint32_t*)(rt_dirty + kPmGranules);
    for (int k = 0; k < kPmLongs; k++)
        p[k] = 0;
}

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
    if (pmDiffers(in))
        d |= kColours;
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

// ---- players and missiles ----------------------------------------------------------------
// atari800 draws a scanline once the CPU has reached its machine cycle 28 (antic.c's SCR_C), after
// the instruction that crosses it: a register an instruction starting before cycle 28 writes
// shows on the line, one written later from the next. A DLI's writes show from the line after
// the DLI's, and from one line later for each WSYNC the handler makes before them.
const int kDrawCycle = 28;
// HPOS and SIZE by scanline: each register's values, from the line each takes effect
const int kSegs = 64;
typedef PmSeg Seg;
struct Segs {
    Seg seg[kPmRegs][kSegs];
    uint8_t n[kPmRegs];
};
Segs s_spr;     // buildSprites'
Segs s_cseg;    // the collision model's (presentPmBegin)
// The SPRxPOS moves in the display, in line order: a sprite's new HSTART from the line it first
// shows at it.
struct Pos {
    uint8_t line, sprite;
    uint16_t hstart;
};
const int kMaxPos = 128;
Pos s_pos[kMaxPos];
uint8_t s_npos;
// The colour indexes the frame shows (bit i for index i): the playfield's, and the sprites' with
// data. A DLI line moves only these.
uint16_t s_care;
// Each list's sprite blocks' lines with data, one bit a scanline: the next build into the list
// clears them.
uint32_t s_sprLines[kPresentLists][kPresentSprites][8];

// The frame's HPOS and SIZE writes as each register's values by line, in their order: a write
// takes effect no earlier than the one before it to the same register (on the A500 main code's
// line comes from the guest clock, which may wrap within a frame).
const char* pmSegments(const PresentInput& in, Segs& S)
{
    if (in.pmOver)
        return "the presenter: more HPOS and SIZE writes in a frame than it holds";
    for (int r = 0; r < kPmRegs; r++) {
        S.seg[r][0].from = kPresentFirst;
        S.seg[r][0].value = in.top[r];
        S.n[r] = 1;
    }
    for (uint8_t i = 0; i < in.npm; i++) {
        const PresentPmWrite& w = in.pm[i];
        int at = w.dli == kPresentMain ? w.line
                 : w.dli < s_sigReq ? s_dliAt[w.dli] + 1 + w.line : kLast;
        Seg* sg = S.seg[w.reg];
        uint8_t& n = S.n[w.reg];
        if (at < sg[n - 1].from)
            at = sg[n - 1].from;
        if (at >= kLast)            // after the display: the next frame's top holds it
            continue;
        if (at == sg[n - 1].from)
            sg[n - 1].value = w.value;
        else {
            if (n == kSegs)
                return "the presenter: more HPOS or SIZE values for one register than it holds";
            sg[n].from = (uint8_t)at;
            sg[n].value = w.value;
            n++;
        }
    }
    return 0;
}

// The colour index of a sprite's colour 1, 2 or 3 (runtime.h, kPresentColours)
const uint8_t kSpriteColour[kPresentSprites][3] = {
    {6, 7, 0}, {6, 7, 0}, {8, 9, 0}, {8, 9, 0}, {10, 11, 12}, {10, 11, 12}, {13, 14, 15}, {13, 14, 15}};

// The sprite blocks of copper list `list`, and the frame's SPRxPOS moves (s_pos), from the
// frame's registers, HPOS and SIZE writes, and PM memory now.
const char* buildSprites(int list)
{
    const PresentInput& in = *s_in;
    uint16_t* blocks = g_present.sprites[list];
    for (int sp = 0; sp < kPresentSprites; sp++) {
        uint16_t* blk = blocks + sp * kPresentSpriteWords + 2;
        uint32_t* bits = s_sprLines[list][sp];
        for (int k = 0; k < 8; k++) {
            uint32_t b = bits[k];
            for (int j = 0; b; j++, b >>= 1)
                if (b & 1) {
                    blk[2 * (32 * k + j)] = 0;
                    blk[2 * (32 * k + j) + 1] = 0;
                }
            bits[k] = 0;
        }
    }
    s_npos = 0;
    s_care = (1u << kPresentPfColours) - 1;
    g_presentStats.spriteLines = 0;
    const char* why = pmSegments(in, s_spr);
    if (why)
        return why;
    uint16_t cur[kPresentSprites], first[kPresentSprites];
    for (int sp = 0; sp < kPresentSprites; sp++)
        cur[sp] = first[sp] = 0xFFFF;
    uint8_t seg[kPmRegs] = {};
    const uint8_t* regs = in.top;
    uint8_t k = 0;
    for (int s = kPresentFirst; s < kLast; s++) {
        while (k < s_sigReq && s_dliAt[k] + 1 <= s) {     // a DLI's registers from the line after it
            if (k < in.dlis && k < kPresentMaxDli)
                regs = in.dli[k];
            k++;
        }
        uint8_t dmactl = regs[kDmactl], gractl = regs[kGractl];
        bool pl = (dmactl & 0x08) && (gractl & 0x02);
        bool mi = (dmactl & 0x04) && (gractl & 0x01);
        if (!pl && !mi)
            continue;
        if (!(dmactl & 0x10))
            return "the presenter: double-line players and missiles (DMACTL bit 4)";
        if ((regs[kPmbase] & 0xF8) != 0xA0)
            return "the presenter: a PMBASE other than $A0, whose memory the translator does not mark";
        const uint8_t* pm = rt_guest + 0xA000 + s;
        uint8_t g[4] = {0, 0, 0, 0}, m = 0;
        if (pl) {
            g[0] = pm[0x400];
            g[1] = pm[0x500];
            g[2] = pm[0x600];
            g[3] = pm[0x700];
        }
        if (mi)
            m = pm[0x300];
        if (!(g[0] | g[1] | g[2] | g[3] | m))
            continue;
        if ((regs[kPrior] & 0x3F) != 0x11)
            return "the presenter: a PRIOR other than $11 with players or missiles on show";
        for (int r = 0; r < kPmRegs; r++)
            while (seg[r] + 1 < s_spr.n[r] && s_spr.seg[r][seg[r] + 1].from <= s)
                seg[r]++;
        // the objects on the line: (sprite, HSTART, colour 1-3, pixels)
        struct Obj {
            uint8_t sp, colour;
            uint16_t h, word;
        } obj[10];
        int nobj = 0;
        for (int n = 0; n < 4; n++) {
            if (!g[n])
                continue;
            uint16_t h = (uint16_t)(2 * s_spr.seg[n][seg[n]].value + 32);
            uint8_t size = s_spr.seg[8 + n][seg[8 + n]].value & 3;
            uint8_t colour = (uint8_t)(1 + (n & 1));
            if (size == 0 || size == 2) {
                Obj o = {(uint8_t)n, colour, h, s_double[g[n]]};
                obj[nobj++] = o;
            } else if (size == 1 && n >= 2) {
                Obj l = {(uint8_t)n, colour, h, s_quad[g[n] >> 4]};
                Obj r = {(uint8_t)(n == 2 ? 4 : 6), 3, (uint16_t)(h + 16), s_quad[g[n] & 15]};
                obj[nobj++] = l;
                obj[nobj++] = r;
            } else
                return "the presenter: a double-width player 0 or 1, or a quad-width player";
        }
        static const uint8_t kWidth[4] = {1, 2, 1, 4};
        for (int n = 0; n < 4; n++) {
            uint8_t d = (uint8_t)((m >> (2 * n)) & 3);
            if (!d)
                continue;
            int px = 2 * kWidth[(s_spr.seg[12][seg[12]].value >> (2 * n)) & 3];     // a bit's pixels
            uint16_t ones = (uint16_t)((1u << px) - 1);
            uint16_t word = (uint16_t)(((d & 2) ? ones << (16 - px) : 0) |
                                       ((d & 1) ? ones << (16 - 2 * px) : 0));
            Obj o = {(uint8_t)(4 + n), (uint8_t)(1 + (n & 1)),
                     (uint16_t)(2 * s_spr.seg[4 + n][seg[4 + n]].value + 32), word};
            obj[nobj++] = o;
        }
        uint8_t used = 0;
        for (int i = 0; i < nobj; i++) {
            const Obj& o = obj[i];
            if (o.h >= 0x1C1 || !o.word)    // right of the display window: not shown
                continue;
            if (used & (1 << o.sp))
                return "the presenter: a double-width player and a missile on one line";
            used = (uint8_t)(used | (1 << o.sp));
            uint16_t* w = blocks + o.sp * kPresentSpriteWords + 2 + 2 * (s - kPresentFirst);
            w[0] = (o.colour & 1) ? o.word : 0;
            w[1] = (o.colour & 2) ? o.word : 0;
            s_sprLines[list][o.sp][(s - kPresentFirst) >> 5] |= 1UL << ((s - kPresentFirst) & 31);
            g_presentStats.spriteLines++;
            s_care = (uint16_t)(s_care | (1u << kSpriteColour[o.sp][o.colour - 1]));
            if (cur[o.sp] == 0xFFFF)
                first[o.sp] = o.h;
            else if (cur[o.sp] != o.h) {
                if (s_npos == kMaxPos)
                    return "the presenter: more sprite moves in a frame than it holds";
                Pos& p = s_pos[s_npos++];
                p.line = (uint8_t)s;
                p.sprite = o.sp;
                p.hstart = o.h;
            }
            cur[o.sp] = o.h;
        }
    }
    // each block's control words: from Amiga line kPresentTop to the display's end, at the
    // HSTART of its first line with data
    const uint16_t vstop = kPresentTop + kPresentLines;
    for (int sp = 0; sp < kPresentSprites; sp++) {
        uint16_t h = first[sp] == 0xFFFF ? 0 : first[sp];
        uint16_t* blk = blocks + sp * kPresentSpriteWords;
        blk[0] = (uint16_t)((kPresentTop << 8) | ((h >> 1) & 0xFF));
        blk[1] = (uint16_t)(((vstop & 0xFF) << 8) | ((kPresentTop >> 8) << 2) | ((vstop >> 8) << 1) |
                            (h & 1));
        blk[kPresentSpriteWords - 2] = 0;
        blk[kPresentSpriteWords - 1] = 0;
    }
    g_presentStats.positions = s_npos;
    return 0;
}

// ---- the copper list ----------------------------------------------------------------------
// Room is checked before each line's instructions: a WAIT (two at line 255), the sprite moves,
// the DLI request, and the colours.
const int kLineWords = 4 + 2 * kPresentSprites + 2 + 2 * kPresentColours;
uint16_t* s_cop;
uint16_t* s_copEnd;
int s_copLine;          // the Amiga line the last WAIT waited for, -1 before any
int s_moves;            // the MOVEs since that WAIT

#define MOVE(reg, v) (*s_cop++ = (uint16_t)(reg), *s_cop++ = (uint16_t)(v), s_moves++)

void countMoves()
{
    if (s_copLine >= kPresentTop && s_moves > g_presentStats.lineMoves)
        g_presentStats.lineMoves = (uint16_t)s_moves;
}

// WAIT for the start of Atari scanline s (Amiga line kPresentTop + s - 8)
void waitLine(int s)
{
    int v = kPresentTop + s - kPresentFirst;
    if (v == s_copLine)
        return;
    countMoves();
    if (v > 255 && s_copLine <= 255) {     // past line 255: wait for its end first
        *s_cop++ = 0xFFDF;
        *s_cop++ = 0xFFFE;
    }
    *s_cop++ = (uint16_t)(((v & 0xFF) << 8) | 0x07);
    *s_cop++ = 0xFFFE;
    s_copLine = v;
    s_moves = 0;
}

// the colour indexes' bytes (runtime.h, kPresentColours)
void colourBytes(const uint8_t* regs, uint8_t* c)
{
    c[0] = regs[kColbk];
    c[1] = regs[kColpf0];
    c[2] = regs[kColpf0 + 1];
    c[3] = regs[kColpf0 + 2];
    c[4] = regs[kColpf0 + 3];
    c[5] = (uint8_t)((c[3] & 0xF0) | (c[2] & 0x0F));
    const uint8_t* pm = regs + kColpm0;
    bool fifth = regs[kPrior] & 0x10;       // the missiles in COLPF3
    c[6] = pm[0];
    c[7] = pm[1];
    c[8] = pm[2];
    c[9] = pm[3];
    c[10] = fifth ? regs[kColpf3] : pm[0];
    c[11] = fifth ? regs[kColpf3] : pm[1];
    c[12] = pm[2];
    c[13] = fifth ? regs[kColpf3] : pm[2];
    c[14] = fifth ? regs[kColpf3] : pm[3];
    c[15] = pm[3];
}

uint8_t s_col[kPresentColours];
void setColours(int line, const uint8_t* regs, bool all)
{
    uint8_t c[kPresentColours];
    colourBytes(regs, c);
    bool any = all;
    for (int i = 0; i < kPresentColours && !any; i++)
        any = ((s_care >> i) & 1) && c[i] != s_col[i];
    if (!any)
        return;
    if (!all)
        waitLine(line);
    for (int i = 0; i < kPresentColours; i++)
        if (all || (((s_care >> i) & 1) && c[i] != s_col[i])) {
            MOVE(kColor00 + 2 * kColourReg[i], kAtariPalette[c[i]]);
            s_col[i] = c[i];
        }
    if (g_presentStats.changes < kPresentMaxChanges) {
        PresentChange& ch = g_presentChanges[g_presentStats.changes];
        ch.line = (uint8_t)line;
        for (int i = 0; i < kPresentColours; i++)
            ch.colour[i] = s_col[i];
    }
    g_presentStats.changes++;
}

// The copper list: the display's set-up, the sprites' pointers, the top's colours, and down the
// display, at each line in order: the sprites' moves from it, the colours of the DLI before it,
// and at a DLI's scanline the copper interrupt.
const char* emitCopper(int list, bool on)
{
    const PresentInput& in = *s_in;
    s_cop = g_present.copper[list];
    s_copEnd = s_cop + kPresentCopperWords - 2;
    s_copLine = -1;
    s_moves = 0;
    g_presentStats.changes = 0;
    g_presentStats.lineMoves = 0;
    MOVE(kDiwstrt, (kPresentTop << 8) | 0x81);
    MOVE(kDiwstop, ((kPresentTop + kPresentLines) & 0xFF) << 8 | 0xC1);
    MOVE(kDdfstrt, 0x0038);
    MOVE(kDdfstop, 0x00D0);
    MOVE(kBplcon0, on ? 0x3200 : 0x0200);
    MOVE(kBplcon1, 0);
    MOVE(kBplcon2, 0x0024);             // every sprite in front of the playfield
    MOVE(kBpl1mod, 0);
    MOVE(kBpl2mod, 0);
    for (int p = 0; p < 3; p++) {
        uint32_t a = g_present.planesChip + (uint32_t)p * kPresentPlane;
        MOVE(kBpl1pth + 4 * p, a >> 16);
        MOVE(kBpl1pth + 4 * p + 2, a);
    }
    for (int sp = 0; sp < kPresentSprites; sp++) {
        uint32_t a = g_present.spritesChip[list] + (uint32_t)(sp * kPresentSpriteWords * 2);
        MOVE(kSpr0pth + 4 * sp, a >> 16);
        MOVE(kSpr0pth + 4 * sp + 2, a);
    }
    setColours(kPresentFirst, in.top, true);
    MOVE(kColor00 + 2 * 6, 0);
    MOVE(kColor00 + 2 * 7, 0);
    uint8_t req = 0, col = 0, j = 0;
    for (int s = kPresentFirst; s < kLast; s++) {
        bool pos = j < s_npos && s_pos[j].line == s;
        bool colours = col < s_sigReq && s_dliAt[col] + 1 == s;
        bool dli = req < s_sigReq && s_dliAt[req] == s;
        if (!pos && !colours && !dli)
            continue;
        if (s_cop + kLineWords > s_copEnd)
            return "the presenter: the copper list is full";
        for (; j < s_npos && s_pos[j].line == s; j++) {
            waitLine(s);
            MOVE(kSpr0pos + 8 * s_pos[j].sprite, (kPresentTop << 8) | ((s_pos[j].hstart >> 1) & 0xFF));
        }
        if (colours) {
            if (col < in.dlis && col < kPresentMaxDli)
                setColours(s, in.dli[col], false);
            col++;
        }
        if (dli) {
            waitLine(s);
            MOVE(kIntreq, 0x8010);
            req++;
        }
    }
    countMoves();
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
    c.shown = 1;
}

void presentPmWrite(uint8_t dli, int line, int cycle, uint8_t reg, uint8_t value)
{
    PresentInput& c = g_presentIn[g_presentCollect];
    if (c.npm == kPresentPmWrites) {
        c.pmOver = 1;
        return;
    }
    PresentPmWrite& w = c.pm[c.npm++];
    w.dli = dli;
    // main code's lines 248-261 before the display has begun follow the VBI that starts the frame
    // and come before its display; once it has begun, they come after its end (before the VBI
    // that ends it)
    if (dli != kPresentMain)
        c.shown = 1;
    else if (line >= kLast)
        line = c.shown ? 255 : kPresentFirst;
    else {
        if (cycle >= kDrawCycle)
            line++;
        c.shown = 1;
    }
    w.line = (uint8_t)(line < 255 ? line : 255);
    w.reg = reg;
    w.value = value;
}

void presentPmHandler(bool dli, uint8_t reg, uint8_t value)
{
    PresentInput& c = g_presentIn[g_presentCollect];
    if (!dli) {
        if (c.topTaken)
            c.top[reg] = value;
        return;
    }
    // the handler of DLI c.dlis runs (rt_present_dli counts it after); a WSYNC in a DLI stops
    // (clock.cpp, item 20), so none came before
    presentPmWrite((uint8_t)(c.dlis < kPresentMain ? c.dlis : kPresentMain - 1), 0, 0, reg, value);
}

void presentRestart()
{
    PresentInput& c = g_presentIn[g_presentCollect];
    c.topTaken = 0;
    c.dlis = 0;
    c.npm = 0;
    c.pmOver = 0;
    c.shown = 0;
}

void presentSwap()
{
    s_in = &g_presentIn[g_presentCollect];
    g_presentCollect ^= 1;
    presentRestart();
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
        const char* why = buildSprites(list);
        if (!why)
            why = emitCopper(list, on);
        if (why) {
            s_sigValid = false;
            return why;
        }
        pmKeep(*s_in);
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
    why = buildSprites(list);
    if (!why)
        why = emitCopper(list, on);
    if (why)
        return why;
    pmKeep(*s_in);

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

namespace {
volatile bool s_abort = false;      // presentAbort
}  // namespace

const char* presentBuild(int list)
{
    if (!s_tables)
        buildTables();
    s_npend = 0;
    s_abort = false;
    return build(list);
}

void presentAbort() { s_abort = true; }

void presentConvert()
{
    uint8_t n = s_npend;
    s_npend = 0;
    for (uint8_t i = 0; i < n && !s_abort; i++)
        convert(s_pend[i].first, s_pend[i].h, s_pend[i].key, s_pend[i].cbase);
}

const char* presentSpritesFor(int list, const uint8_t* dliLines, int n)
{
    if (!s_tables)
        buildTables();
    s_sigValid = false;
    s_sigReq = (uint8_t)n;
    for (int i = 0; i < n; i++)
        s_dliAt[i] = dliLines[i];
    s_sigUsed = (uint8_t)(n < s_in->dlis ? n : s_in->dlis);
    if (s_sigUsed > kPresentMaxDli)
        s_sigUsed = kPresentMaxDli;
    const char* why = buildSprites(list);
    if (!why)
        why = emitCopper(list, false);
    return why;
}

const char* presentFrame(int list)
{
    const char* why = presentBuild(list);
    if (!why)
        presentConvert();
    return why;
}

// ---- the players' and missiles' registers by scanline, for the collision model -------------
namespace {
PmDma s_dma[kPresentMaxDli + 1];
int s_ndma;
}  // namespace

const char* presentPmBegin(const PresentInput& in)
{
    // the DMA registers: the top's, then each DLI's from the line after it (a DLI past those the
    // frame recorded keeps the registers before it)
    const uint8_t* regs = in.top;
    s_dma[0] = {(uint8_t)kPresentFirst, regs[kDmactl], regs[kGractl], regs[kPmbase]};
    s_ndma = 1;
    for (int k = 0; k < s_sigReq && k < in.dlis && k < kPresentMaxDli; k++) {
        regs = in.dli[k];
        int from = s_dliAt[k] + 1;
        PmDma& last = s_dma[s_ndma - 1];
        if (from >= kLast)
            break;
        if (regs[kDmactl] == last.dmactl && regs[kGractl] == last.gractl && regs[kPmbase] == last.pmbase)
            continue;
        if (from <= last.from)
            last = {last.from, regs[kDmactl], regs[kGractl], regs[kPmbase]};
        else
            s_dma[s_ndma++] = {(uint8_t)from, regs[kDmactl], regs[kGractl], regs[kPmbase]};
    }
    return pmSegments(in, s_cseg);
}

const PmSeg* presentPmSegs(int reg, int& n)
{
    n = s_cseg.n[reg];
    return s_cseg.seg[reg];
}

const PmDma* presentPmDmas(int& n)
{
    n = s_ndma;
    return s_dma;
}

void presentDliLines(const uint8_t* lines, int n)
{
    s_sigValid = false;
    s_sigReq = (uint8_t)n;
    for (int i = 0; i < n; i++)
        s_dliAt[i] = lines[i];
}
