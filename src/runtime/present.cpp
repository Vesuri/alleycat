// The presenter: ANTIC's playfield and GTIA's colours as Amiga bitplanes and a copper list
// (docs/runtime.md, "The presenter" and "The DLIs"; docs/architecture.md, "ANTIC playfield").
//
// The frame it presents is the guest frame that just ended: the chip registers as the VBI left
// them (rt_present_top, at the end of each VBI delivery, or before the first DLI's handler when
// a DLI preempts the deferred VBI), each DLI's handler as steps (its writes, WSYNCs and the
// cycles between them: rt_present_dli_begin, rt_present_dli_w, rt_present_dli), main code's
// HPOS and SIZE writes, and the guest memory now. The VBI delivery freezes them (presentSwap) at
// each vertical blank and, after the OS's VBI and the deferred VBI, builds the frame
// (presentBuild: the walk, the copper list, the marks cleared) and converts its lines
// (presentConvert, which the next VBI may preempt); the copper list shows from the next
// vertical blank. presentFrame does both, for the host.
//
// - The display list is walked from DLIST each frame (T9: display lists are not marked): its
//   instructions, each scanline's instruction and whether the line fetched it, the DLIs' lines.
// - The DLIs' writes are placed by atari800's line timing (presentTimeDli: the display list's
//   and the players' DMA, WSYNC's release, the drawing point at cycle 28): a write by an
//   instruction that starts before a line's cycle 28 shows on that line, a later one from the
//   next. Placed, they are the frame's bands: a register's value from a scanline on. The
//   registers code outside the DLIs changed between two DLIs (a DLI's jumps) take effect from
//   the line after the later DLI's.
// - One slot of three bitplanes per Atari scanline 8-247, 42 bytes a plane (Atari pixels
//   24-359): slot n is Amiga line 44 + n, so the copper sets the plane pointers once and the
//   modulo is 0. A normal line's 40 bytes are bytes 1-40. On the direct path (O19, no fast
//   memory) every list shows the planes the conversions write, which a conversion changes on
//   show, as the Atari shows a stored byte at its line's next fetch, but on the frame's HSCROL
//   lines: there its copper points the planes at its own, the HSCROL lines' slots packed in
//   order (s_own), which take the slots converted since that list last took them before it
//   shows (copyPlanes), so the scrolled bytes and BPLCON1's delay change together. On the copy
//   path the conversions write fast memory and every slot is a list's own, in place.
// - HSCROL (modes 2 and 4 at normal width, ANTIC's 48 bytes a line): byte b holds character
//   b + 3 - HSCROL / 4, and BPLCON1 delays the line by 2 x (HSCROL % 4) pixels, a copper MOVE
//   where it changes. The playfield shows within the normal width (frame x 32-351, as atari800
//   draws it): the pixels of bytes 0 and 40 the delay puts outside it are blank.
// - Each display-list instruction's lines are converted again when what they show changes (the
//   mode, the lines, the address, CHBASE, CHACTL, HSCROL, one change of them within the lines)
//   or a granule they read is dirty (T9): their screen bytes, or the glyphs their characters use
//   (a bitmap per line against a bitmap per character set). The marks are cleared after the
//   walk, as longwords, and before the lines are converted: a write meanwhile marks its granule
//   again for the next frame.
// - The colour indexes: 0 COLBK, 1-4 COLPF0-3, 5 mode 2's foreground (COLPF2's hue, COLPF1's
//   luminance). The border is COLOR00, COLBK, as on the Atari. The copper moves a colour at the
//   line its band starts.
// - The copper requests a copper interrupt at each DLI's own scanline (the last of its mode
//   line; entries.s's rt_level3 runs the handler).
// - A frame whose display list bytes, registers, bands and marks are those of the last frame
//   built builds nothing: the copper list on show stays (PresentStats.built 0). One that differs
//   from it only in colours, players and missiles builds the copper list and the sprites alone.
// - VSCROL (mode 4, VSCROL 0-7, as antic.c's dctr counts it): a VSCROL region's first mode line
//   shows its rows VSCROL-7, the mode line that ends the region its rows 0-VSCROL; the walk
//   takes VSCROL from the top.
// - Modes 2, 4, 6, 7 and 8 at normal width are built, HSCROL on modes 2 and 4, VSCROL on mode 4.
//   Anything else the game turns out to show is a loud stop: another mode or width, HSCROL or
//   VSCROL on another mode, VSCROL past a mode line's rows or changing within the frame, a
//   VSCROL region ended by a blank line or a jump, CHACTL's reflection, GTIA's modes, more than
//   one change of CHBASE, CHACTL or HSCROL within a mode line, a playfield DMA change within the
//   frame.
// - Players and missiles (buildSprites): player n on sprite n, missile n on sprite 4 + n, every
//   sprite in front of the playfield, as GTIA draws PRIOR $11 (players over the playfield, and
//   the fifth player's missiles in COLPF3 over the playfield and under the players). Under PRIOR
//   $18 (PF0 and PF1 over the players) maskSprites then clears, after the frame's conversions,
//   the players' bits where the planes show PF0 or PF1, and the missiles' where a player covers
//   them there. A double-width player 2 or 3 shows its right half on sprite 4 or 6, as colour 3
//   of that pair; a missile of that sprite's on its line then goes onto a free sprite of 4-7
//   (placeBesideHalves), and player 3 loses its bits under player 2's half, the missiles on
//   sprites 4 and 5 theirs under player 3's.
//   Each copper list has its own sprite blocks, a word pair per scanline; a sprite's HPOS moves by
//   a copper MOVE to SPRxPOS at the first line it shows at the new position. HPOS and SIZE take
//   effect at their bands (a DLI's writes) and at the lines of main code's writes
//   (presentPmWrite): the line it wrote on, or the next if the writing instruction starts at or
//   after cycle 28. Loud stops: a PRIOR other than $11 or $18 with players or missiles on show,
//   a double-width player 0 or 1, a quad-width player, no sprite for a missile beside a
//   double-width player's half, double-line resolution, a PMBASE the
//   translator does not mark (T9).

#include <stddef.h>

#include "runtime.h"
#include "palette.h"

// The framework's memcpy and memset copy a byte at a time: gcc's turning a copy loop into a call
// to them (as the framework's own build of them forbids) costs every frame's register copies
// several times their longword loops on the 68000.
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC optimize("no-tree-loop-distribute-patterns")
#endif

// even (entries.s): presentDliBegin compares it by words and longs
extern "C" uint8_t rt_chip_latch[0x50] __attribute__((aligned(2)));
extern "C" const uint16_t dlist_mark_ranges[][2], dlist_mark_count;

PresentTarget g_present = {};
uint16_t g_presentTop = kPresentTopPal;
// amiga/boot.gdb and tools/a500_tape.py read the lists' own planes, copper and sprites and the
// converted planes at these offsets (32-bit pointers), and the own planes' lines
static_assert(sizeof(void*) != 4 || (offsetof(PresentTarget, listPlanesChip) == 16 &&
                                     offsetof(PresentTarget, copperChip) == 40 &&
                                     offsetof(PresentTarget, spritesChip) == 64 &&
                                     offsetof(PresentTarget, planesChip) == 76 &&
                                     offsetof(PresentTarget, ownLines) == 80),
              "PresentTarget's layout, as amiga/boot.gdb reads it");
PresentInput g_presentIn[2] = {};
PresentInput* rt_present_cur = &g_presentIn[0];
uint32_t g_tabSeq = 1;
uint32_t g_dliSealChecked = 0, g_dliSealBad = 0, g_dliSeals[3];
uint32_t g_presentCollisionGeneration = 1;
alignas(4) uint8_t g_collidePmRows[kPresentPmPages][kPresentPmRowBytes];
// entries.s's dli_record (PI_*)
static_assert(offsetof(PresentInput, regs) == 0x50, "PI_REGS");
static_assert(offsetof(PresentInput, step) == 0x160, "PI_STEP");
static_assert(offsetof(PresentInput, nsteps) == 0x1960, "PI_NSTEPS");
static_assert(offsetof(PresentInput, at) == 0x1962, "PI_AT");
static_assert(offsetof(PresentInput, dlis) == 0x1964, "PI_DLIS");
static_assert(offsetof(PresentInput, nnoted) == 0x1C6A, "PI_NNOTED");
static_assert(offsetof(PresentInput, notedOver) == 0x1C6B, "PI_NOTEDOVER");
static_assert(offsetof(PresentInput, dliIdentity) == 0x2480 && sizeof(PresentDliIdentity) == 8 &&
                  offsetof(PresentDliIdentity, record) == 4, "PI_DLI_ID");
static_assert(offsetof(PresentInput, keptDlis) == 0x2580, "PI_KEPTDLIS");
static_assert(offsetof(PresentInput, tabLo) == 0x2581 && offsetof(PresentInput, tabHi) == 0x2582 &&
                  offsetof(PresentInput, tabBase) == 0x2583 &&
                  offsetof(PresentInput, tabStale) == 0x2584, "PI_TAB*");
static_assert(offsetof(PresentInput, noted) == 0x1C6C && kPresentNoted == 255, "PI_NOTED");
static_assert(offsetof(PresentInput, dli) == 0xA0 && sizeof(PresentDli) == 6 &&
                  offsetof(PresentDli, n) == 2 && offsetof(PresentDli, x0) == 4 &&
                  offsetof(PresentDli, notedFirst) == 5,
              "PI_DLI");
static_assert(offsetof(PresentInput, topTaken) == 0x1965, "PI_TOPTAKEN");
static_assert(offsetof(PresentInput, shown) == 0x1969, "PI_SHOWN");
static_assert(kPresentDliX0 == 32, "rt_dli_run's DLI start");
static_assert(sizeof(PresentStep) == 4 && kPresentMaxDli == 32 && kPresentDliSteps == 1536,
              "dli_record's sizes");
PresentStats g_presentStats = {};
bool g_presentDliIrq = true;
PresentChange g_presentChanges[kPresentMaxChanges];
uint32_t g_copperPatched;

namespace {

constexpr uint16_t doublePixels(uint8_t bits)
{
    uint16_t doubled = 0;
    for (int k = 0; k < 8; k++)
        if (bits & (0x80 >> k))
            doubled |= (uint16_t)(0xC000 >> (2 * k));
    return doubled;
}

// A glyph row in each of the three planes, indexed by the character's colour
// selector and the fetched glyph byte. Pad each entry so the 68000 can index it
// with one shift.
struct TextPlanes {
    uint16_t words[4][256][4] = {};
    constexpr TextPlanes()
    {
        for (int b = 0; b < 256; b++) {
            uint16_t pixels = doublePixels((uint8_t)b);
            for (int c = 0; c < 4; c++)
                for (int p = 0; p < 3; p++)
                    if ((c + 1) & (1 << p))
                        words[c][b][p] = pixels;
        }
    }
};
constexpr int kTextColumns = 20;
static_assert(kPresentPlane == 10080 && kPresentBytes == 42, "present_text.s plane layout");

}  // namespace

extern "C" const TextPlanes rt_present_text_planes = {};

extern "C" void rt_present_text_row(uint8_t* row, const uint16_t* chars, const uint8_t* font);

#ifndef __m68k__
extern "C" void rt_present_text_row(uint8_t* row, const uint16_t* chars, const uint8_t* font)
{
    for (int p = 0; p < 3; p++) {
        uint8_t* dest = row + p * kPresentPlane;
        dest[0] = dest[kPresentBytes - 1] = 0;
        for (int i = 0; i < kTextColumns; i++) {
            uint16_t code = chars[i];
            uint8_t glyph = font[8 * (code & 0x3F)];
            uint16_t word = rt_present_text_planes.words[code >> 8][glyph][p];
            dest[2 * i + 1] = (uint8_t)(word >> 8);
            dest[2 * i + 2] = (uint8_t)word;
        }
    }
}
#endif

namespace {

// the latch's indexes (chips.cpp)
const uint8_t kColpm0 = 0x12, kColpf0 = 0x16, kColpf3 = 0x19, kColbk = 0x1A, kPrior = 0x1B,
              kGractl = 0x1D;
const uint8_t kDmactl = 0x40, kChactl = 0x41, kDlistl = 0x42, kDlisth = 0x43, kHscrol = 0x44,
              kVscrol = 0x45, kPmbase = 0x47, kChbase = 0x49, kWsync = 0x4A;
const uint8_t kPmRegs = 0x0D;       // HPOSP0-3, HPOSM0-3, SIZEP0-3, SIZEM

// Amiga custom registers, as copper MOVE targets
const uint16_t kDiwstrt = 0x08E, kDiwstop = 0x090, kDdfstrt = 0x092, kDdfstop = 0x094;
const uint16_t kBplcon0 = 0x100, kBplcon1 = 0x102, kBplcon2 = 0x104, kBplcon3 = 0x106, kBpl1mod = 0x108,
               kBpl2mod = 0x10A, kBpl1pth = 0x0E0, kColor00 = 0x180, kIntreq = 0x09C,
               kSpr0pth = 0x120, kSpr0pos = 0x140;
// The colour registers of the colour indexes (runtime.h, kPresentColours)
constexpr uint8_t kColourReg[kPresentColours] = {0, 1, 2, 3, 4, 5, 17, 18, 21, 22, 25, 26, 27, 29, 30, 31};
// The display window: Atari pixel 24 (frame x) at Amiga HPOS $81, 336 pixels; a sprite's HSTART
// for colour clock c is 2c + 40 (Atari pixel 2c - 64).
const uint16_t kWindowStart = 0x80, kWindowStop = 0x1D1;
const int kHstart = 40;

const int kLast = kPresentFirst + kPresentLines;     // the first scanline past the display
const int kLines = 262;                              // an NTSC frame's scanlines

void copy50(uint8_t* d, const uint8_t* s)
{
    uint32_t* dd = (uint32_t*)d;
    const uint32_t* ss = (const uint32_t*)s;
    for (int i = 0; i < 0x50 / 4; i++)
        dd[i] = ss[i];
}

// What a display-list instruction's lines show, cached at its first slot: the mode, the lines,
// the glyph row of its first line (VSCROL's, at a VSCROL region's first instruction), the
// address, whether HSCROL applies, and the registers its rows read (CHBASE, CHACTL and HSCROL,
// in the parts' fields that apply), part 1 from line `split` (h when they do not change). An
// instruction that covers slots invalidates the cache of the slots after its first.
struct Part {
    uint8_t chbase, chactl, hscrol;
};
struct Line {
    uint8_t mode, h, scroll, split, row;
    Part p[2];
    uint16_t ms;
};
const uint8_t kInvalid = 0xFF;
inline bool samePart(const Part& a, const Part& b)
{
    return a.chbase == b.chbase && a.chactl == b.chactl && a.hscrol == b.hscrol;
}
inline bool sameLine(const Line& a, const Line& b)
{
    return a.mode == b.mode && a.h == b.h && a.scroll == b.scroll && a.split == b.split &&
           a.row == b.row && a.ms == b.ms && samePart(a.p[0], b.p[0]) && samePart(a.p[1], b.p[1]);
}
Line s_line[kPresentLines];
// the mode lines of s_line that show screen bytes, for presentScreenStore's scan: rebuilt when
// s_line changes (showLines), as main code's screen stores come several a frame
struct ShowLine {
    uint16_t ms;
    uint16_t at;                        // the index of its first scanline in s_line
    uint8_t bytes;
};
ShowLine s_shows[kPresentLines];
int s_nshows = 0;
bool s_showsStale = true;
// the glyphs the instruction's characters use, one bit each, at its first slot (convert's)
uint32_t s_used[kPresentLines][4];
// each slot's BPLCON1: 2 x (HSCROL % 4) for both playfields' planes on an HSCROL line, else 0
uint8_t s_delay[kPresentLines];
// the scanlines whose BPLCON1 differs from the line above's (the first's from 0), in order:
// emitCopper's BPLCON1 moves. The walk sets them with s_delay, every line in order (setDelay).
uint8_t s_delayAt[kPresentLines];
uint8_t s_ndelay;
int s_delayNext;        // the scanline the walk sets next

void delayBegin()
{
    s_ndelay = 0;
    s_delayNext = kPresentFirst;
}

void setDelay(int line, uint8_t d)
{
    uint8_t above = line == kPresentFirst ? 0 : s_delay[line - kPresentFirst - 1];
    s_delay[line - kPresentFirst] = d;
    if (d != above)
        s_delayAt[s_ndelay++] = (uint8_t)line;
    s_delayNext = line == s_delayNext ? line + 1 : kLast + 1;   // out of order: walkKeys stops
}

// mode 4: a glyph byte's four pixels as the three planes' bytes, without and with bit 7's COLPF3
uint32_t s_mode4[2][256];
// A normal-width player's byte with each pixel doubled.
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
    for (int b = 0; b < 256; b++)
        s_double[b] = doublePixels((uint8_t)b);
    for (int b = 0; b < 16; b++) {
        uint16_t q = 0;
        for (int k = 0; k < 4; k++)
            if (b & (8 >> k))
                q |= (uint16_t)(0xF000 >> (4 * k));
        s_quad[b] = q;
    }
    for (int i = 0; i < kPresentLines; i++)
        s_line[i].mode = kInvalid;
    s_showsStale = true;
    s_tables = true;
}

// ANTIC's counters: the display list's wraps at 1 KB, the screen's at 4 KB.
inline uint16_t dlNext(uint16_t a) { return (uint16_t)((a & 0xFC00) | ((a + 1) & 0x03FF)); }
inline uint16_t msAdd(uint16_t a, uint16_t n) { return (uint16_t)((a & 0xF000) | ((a + n) & 0x0FFF)); }

const uint8_t kHeight[16] = {0, 0, 8, 10, 8, 16, 8, 16, 8, 4, 4, 2, 1, 2, 1, 1};
const uint8_t kBytes[16] = {0, 0, 40, 40, 40, 40, 20, 20, 10, 10, 20, 20, 20, 40, 40, 40};
const uint8_t kScrollBytes = 48;    // a normal-width HSCROL line's (atari800's chars_read)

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

// ---- the walk's lines and the DLIs' timing --------------------------------------------------
// Each scanline's display-list instruction (0 where none), and whether the line fetched it.
uint8_t s_ir[kLines];
uint8_t s_fetched[kLines];
// The lines of a DLI instruction that ends a VSCROL region (antic.c's vscrol_off), where
// atari800 runs the CPU to cycle 4 (ANTIC_NMIST_C - 2) after the line's fetch and before its
// other DMA (markVscrolOff, from s_ir and s_fetched).
uint8_t s_vscrolOff[kLines];

void markVscrolOff()
{
    bool region = false, off = false;
    for (int y = 0; y < kLines; y++) {
        if (s_fetched[y]) {
            uint8_t ir = s_ir[y], mode = ir & 15;
            off = false;
            if (mode >= 2 && (ir & 0x20))
                region = true;
            else if (region && !(mode == 1 && (ir & 0x40))) {   // anything but a JVB ends it
                region = false;
                off = (ir & 0x80) != 0;
            }
        }
        s_vscrolOff[y] = off;
    }
}
// The DLIs' scanlines, and how many the walk found.
uint8_t s_dliAt[kPresentLines];
// each copper list's DLI scanlines, as emitCopper made it
uint8_t s_listDli[kPresentLists][kPresentMaxDli];
uint8_t s_listDlis[kPresentLists];
uint8_t s_sigReq;
// A DLI's steps' scanlines and first cycles (presentTimeDli's, for placeDlis)
uint16_t s_tLine[kPresentDliSteps];
uint8_t s_tCycle[kPresentDliSteps];

// atari800's antic.c, normal width (its library build, not cycle-exact): ANTIC_xpos at which the
// CPU draws a line, WSYNC releases it, and the line ends; the memory refresh's cycles
const int kDrawCycle = 28, kWsyncCycle = 106, kLineCycles = 114, kRefresh = 9;
// a mode's cycle tables' row: NORMAL0-2 (modes 2-5 and D-F, 6, 7 and A-C, 8 and 9), SCROLL0-2
// with HSCROL
const int8_t kMd[16] = {-1, -1, 0, 0, 0, 0, 1, 1, 2, 2, 1, 1, 1, 0, 0, 0};
// the DMA cycles a mode line steals: before the drawing point on its first line (before), its
// screen bytes after it (load, less the extra already taken for modes 2-5), and its glyphs on
// every line (font), at HSCROL h
// (a table and branches, not a switch: gcc's jump table sits in .text, where the link audit
// reads its words as instructions)
const uint8_t kDmaFixed[3][4] = {{8, 40, 16, 40}, {0, 20, 0, 20}, {0, 10, 0, 0}};
void dmaCycles(int md, int h, int& before, int& load, int& extra, int& font)
{
    if (md < 3) {
        const uint8_t* t = kDmaFixed[md];
        before = t[0];
        load = t[1];
        extra = t[2];
        font = t[3];
    } else if (md == 3) {
        before = 16; load = 47 - (h >> 2); extra = 23; font = (189 - h) >> 2;
    } else if (md == 4) {
        before = 0; load = (195 - h) >> 3; extra = 0; font = (193 - h) >> 3;
    } else {
        before = 0; load = h < 12 ? 12 : 11; extra = 0; font = 0;
    }
}

}  // namespace

const char* presentTimeDli(int line, int x0, const PresentStep* st, int n, uint8_t& dmactl,
                           uint8_t& hscrol, uint16_t* lines, uint8_t* cycles)
{
    int x = x0, y = line, i = 0, rem = -1;
    bool halt = false, first = true;
    while (i < n) {
        if (y >= kLines)
            return "the presenter: a DLI's handler runs past the frame's last scanline";
        uint8_t ir = s_ir[y];
        bool f = s_fetched[y];
        int mode = ir & 15;
        bool load = f && mode >= 2;
        int md = mode >= 2 ? kMd[mode] + (ir & 0x10 ? 3 : 0) : -1;
        if (md >= 0 && (dmactl & 3) && (dmactl & 3) != 2)
            return "the presenter: a DLI over a playfield width other than normal (the timing model)";
        if (!first) {                       // the line's start: the players' DMA, the fetch
            if (dmactl & 0x08)
                x += 4;
            if (dmactl & 0x0C)
                x += 1;
            if (f) {
                x += 1;
                if ((ir & 0x40) && mode != 0)
                    x += 2;
                if ((ir & 0x4F) == 1)
                    x += 2;
            }
            // atari800's CPU_GO(ANTIC_NMIST_C - 2) here: no instruction starts before it while
            // the players' or missiles' DMA (5 or 1 cycles) and the fetch put x past it
            if (s_vscrolOff[y] && !halt && x < 4)
                return "the presenter: a DLI's handler on a line that ends a VSCROL region, "
                       "before its cycle 4 (the timing model)";
        }
        first = false;
        int before, ld, extra, font;
        if (load && mode <= 5 && (dmactl & 3)) {
            dmaCycles(md, hscrol, before, ld, extra, font);
            x += before;
        }
        for (int pass = 0; pass < 2; pass++) {
            int lim = pass ? kLineCycles : kDrawCycle;
            if (halt && lim >= kWsyncCycle) {
                x = kWsyncCycle;
                halt = false;
            }
            while (!halt && x < lim && i < n) {
                const PresentStep& s = st[i];
                if (s.kind == kStepJump) {
                    lines[i] = (uint16_t)y;
                    cycles[i] = (uint8_t)x;
                    i++;
                    continue;
                }
                if (s.kind == kStepRun) {
                    if (rem < 0) {
                        lines[i] = (uint16_t)y;
                        cycles[i] = (uint8_t)x;
                    }
                    int r = rem >= 0 ? rem : s.cycles;
                    if (x + r <= lim) {
                        x += r;
                        rem = -1;
                        i++;
                    } else {
                        rem = r - (lim - x);
                        x = lim;
                    }
                    continue;
                }
                lines[i] = (uint16_t)y;
                cycles[i] = (uint8_t)x;
                x += s.cycles;
                if (s.kind == kStepWsync) {
                    if (x <= kWsyncCycle && lim >= kWsyncCycle)
                        x = kWsyncCycle;
                    else {
                        halt = true;
                        x = lim;
                    }
                } else if (s.kind == kStepWrite) {
                    if (s.reg == kHscrol)
                        hscrol = s.value & 15;
                    else if (s.reg == kDmactl)
                        dmactl = s.value;
                }
                i++;
            }
            if (!pass) {
                x += kRefresh;
                if (mode >= 2 && (dmactl & 3)) {
                    dmaCycles(md, hscrol, before, ld, extra, font);
                    if (load)
                        x += mode <= 5 ? ld - extra : ld;
                    if (mode < 8)
                        x += font;
                }
            }
        }
        x -= kLineCycles;
        y++;
    }
    return 0;
}

namespace {

// ---- the bands: the registers the DLIs change, by scanline -----------------------------------
struct Band {
    uint8_t line, reg, value;
};
const int kMaxBands = 640;
typedef uint32_t __attribute__((may_alias)) Long;  // bytes compared and copied as longs
alignas(4) Band s_band[kMaxBands];      // the frame presented's
uint16_t s_nband;
alignas(4) Band s_keep[kMaxBands];      // the last frame built's
uint16_t s_nkeep;
// placeDlis' fillings of s_band, and the filling s_keep holds the same bands as: while the two
// are equal, the frame presented's bands are the last frame built's
uint32_t s_bandGen = 1, s_keepGen = 0;
uint32_t s_bandLayoutGen = 1, s_bandDeltaBase;
uint32_t s_bandSourceGen = 1;            // the bands' positions and sources, independent of values
const uint8_t kStructure = 1, kColours = 2;
#ifndef PLACE_CACHE_OFF
const uint8_t kSpriteBands = 4;
#endif
uint8_t s_bandDelta;
Band s_cband[kMaxBands];        // the frame being collected's (the collision model's)
uint16_t s_ncband;

// The registers the presenter reads: HPOS and SIZE, the colours, PRIOR, GRACTL, and ANTIC's
inline bool presented(uint8_t r)
{
    return r < kPmRegs || (r >= kColpm0 && r <= kGractl) || r == kDmactl || r == kChactl ||
           r == kHscrol || r == kVscrol || r == kPmbase || r == kChbase;
}
// The ones a change of which rebuilds the frame: the walk's and the checks'
inline bool structural(uint8_t r)
{
    return r == kDmactl || r == kChactl || r == kChbase || r == kHscrol || r == kVscrol ||
           r == kPrior || r == kGractl || r == kPmbase;
}

// placeDlis' cache of each DLI's bands, one for the frame presented's (s_band) and one for the
// collision model's (s_cband): a DLI whose steps, first cycle, and DMACTL and HSCROL on entry
// are those of the DLI at its index when the cache was filled, over the same walk (s_walk: its
// lines' instructions and fetches, and the DLIs' scanlines), has the same bands and leaves the
// same DMACTL and HSCROL. Its bands are kept in line order, as placing them one by one after
// the bands of their line puts them. PLACE_CACHE_OFF times and places every DLI (a matched
// measurement; tests/place_cache_diff.py's reference).
// The bands are a function of the walk, DMACTL and HSCROL at the top, and the DLIs' first
// cycles and steps, wherever their slots; placeDlis alone writes them. A call whose walk, top
// and DLIs are the last call's leaves the last call's bands (PlaceFrame). The frame stores the
// record identities and the cache stores the steps of untagged DLIs. A call that places records its
// frame only when it places every DLI without a stop.
static_assert(sizeof(PresentStep) == sizeof(Long), "a step is a long");
struct DliPlaced {
    uint16_t walk, first, n, nb;                     // walk 0: empty
    uint8_t x0, dmactl, hscrol, dmactlOut, hscrolOut;
    uint32_t timing;
};
struct PlaceFrame {
    uint16_t walk, nout;                             // walk 0: no call, or one that stopped
    uint8_t ndli, dmactl, hscrol;
    bool tagged;                                    // compare tagged records by identity
    bool grouped;                                   // bands of each DLI are adjacent, in DLI order
    PresentDli dli[kPresentMaxDli];
    uint32_t record[kPresentMaxDli];                 // a tagged record's raw values may be stale
    uint16_t firstBand[kPresentMaxDli + 1];          // only when grouped, including the end
    uint16_t source[kMaxBands];                      // the last frame's placed writes, in order
};
struct PlaceCache {
    DliPlaced dli[kPresentMaxDli];
    PlaceFrame frame;                                // the last call's
    uint32_t tabSeq;                                 // its input's tabSeq and tabBase
    int8_t tabBase;
    Long step[kPresentDliSteps];                     // the steps, at their frame's indices
    Band band[kPresentDliSteps];                     // a DLI's bands, from its first step's index
    uint16_t source[kPresentDliSteps];                // step index within the DLI, for each band
};
PlaceCache s_picturePlace, s_collisionPlace;
uint16_t s_walk = 1;        // s_ir, s_fetched and s_dliAt's generation: a walk sets them anew

uint16_t pokeEnd(const PresentStep& st)
{
    return (uint16_t)((st.kind & 0x7F) << 8 | st.reg);
}

// The timing model consumes runs and writes. Decode the compact suffix only on a placement
// miss and keep its source indices in the original input. The largest bounded handler
// executes 256 instructions, each at most seven base cycles.
const int kDecodedSteps = 2 * kPresentPokeLimit + 256 * 7 / 255 + 0x50;
PresentStep s_decoded[kDecodedSteps];
uint8_t s_recordIndex[kDecodedSteps];
static_assert(kDecodedSteps <= 256, "a decoded step's source index fits a byte");

int decodePokes(const PresentStep* st, uint16_t n)
{
    uint16_t at = 0;
    int ns = 0;
    for (uint16_t i = 0; i < n; i++) {
        const PresentStep& s = st[i];
        if (!s.compact()) {
            if (ns == kDecodedSteps)
                return -1;
            s_recordIndex[ns] = (uint8_t)i;
            s_decoded[ns++] = s;
            continue;
        }
        uint8_t cycles = (s.cycles & 0x80) ? 5 : 4;
        uint16_t end = pokeEnd(s);
        while (end > at + cycles) {
            uint16_t gap = (uint16_t)(end - at - cycles);
            uint8_t run = gap > 255 ? (uint8_t)255 : (uint8_t)gap;
            if (ns == kDecodedSteps)
                return -1;
            s_decoded[ns++] = {kStepRun, 0, 0, run};
            at = (uint16_t)(at + run);
        }
        uint8_t reg = s.writeReg();
        if (ns == kDecodedSteps)
            return -1;
        s_recordIndex[ns] = (uint8_t)i;
        s_decoded[ns++] = {reg == kWsync ? kStepWsync : kStepWrite, reg, s.value, cycles};
        at = (uint16_t)(at + cycles);
    }
    return ns;
}

void newWalk()
{
    if (!++s_walk)
        s_walk = 1;
}

bool samePlaced(const DliPlaced& c, const Long* cached, const PresentDli& d,
                uint8_t dmactl, uint8_t hscrol, const Long* st, bool knownTiming)
{
#if defined(PLACE_CACHE_OFF)
    (void)c;
    (void)cached;
    (void)d;
    (void)dmactl;
    (void)hscrol;
    (void)st;
    (void)knownTiming;
    return false;
#else
    if (c.walk != s_walk || c.first != d.first || c.n != d.n || c.x0 != d.x0 ||
        c.dmactl != dmactl || c.hscrol != hscrol)
        return false;
    if (knownTiming)
        return true;
    for (uint16_t i = d.n; i; i--)
        if (*cached++ != *st++)
            return false;
    return true;
#endif
}

// The timing model reads the values of DMACTL and HSCROL. Every other value can change
// without moving the write, including the colour and HPOS bytes that slots will carry.
#ifndef PLACE_CACHE_OFF
bool sameTiming(const DliPlaced& c, const PresentStep* was, const PresentDli& d,
                uint8_t dmactl, uint8_t hscrol, const PresentStep* now)
{
    if (c.walk != s_walk || c.first != d.first || c.n != d.n || c.x0 != d.x0 ||
        c.dmactl != dmactl || c.hscrol != hscrol)
        return false;
    for (uint16_t i = d.n; i; i--, was++, now++) {
        Long diff = *(const Long*)was ^ *(const Long*)now;
        if (presentTimingChanged(diff, *now))
            return false;
    }
    return true;
}
#endif

// whether frame `in`'s DLIs (first slot, first cycle and steps) and its DMACTL and HSCROL are
// the last call's, over the same walk
bool sameFrame(const PlaceCache& pc, const PresentInput& in, int ndli, uint8_t dmactl,
               uint8_t hscrol)
{
#if defined(PLACE_CACHE_OFF)
    (void)pc;
    (void)in;
    (void)ndli;
    (void)dmactl;
    (void)hscrol;
    return false;
#else
    const PlaceFrame& f = pc.frame;
    if (f.walk != s_walk || f.ndli != ndli || f.dmactl != dmactl || f.hscrol != hscrol)
        return false;
    // each DLI's first slot and steps, and its first cycle, the last call's (first and n as a
    // long), each DLI's slots after the one before's, as the frame appends them (a frame that
    // has them otherwise is placed)
    static_assert(offsetof(PresentDli, first) == 0 && offsetof(PresentDli, n) == 2, "first, n");
    const PresentDli* d = in.dli;
    const PresentDli* e = f.dli;
    const PresentDli* last = d + ndli;
    const PresentDliIdentity* id = in.dliIdentity;
    const uint32_t* record = f.record;
    uint16_t lo = ndli ? d->first : 0, end = lo;
    for (; d != last; d++, e++) {
        if (*(const Long*)d != *(const Long*)e || d->x0 != e->x0 || d->first < end)
            return false;
        end = (uint16_t)(d->first + d->n);
        if (f.tagged) {
            uint32_t was = *record++, now = (id++)->record;
            if (was != now)
                return false;
            if (!now) {
                if (end > kPresentDliSteps)
                    return false;
                const Long* oldSteps = pc.step + d->first;
                const Long* newSteps = (const Long*)(in.step + d->first);
                for (uint16_t i = d->n; i; i--)
                    if (*oldSteps++ != *newSteps++)
                        return false;
            }
        }
    }
    if (f.tagged)
        return true;
    // Then the steps from the first DLI's slot to the last one's end, as one block: the last
    // call left each DLI's steps at its slots. A slot between two DLIs', which the last call did
    // not leave, can only make the frame differ.
    if (end > kPresentDliSteps)
        return false;
    const Long* now = (const Long*)(in.step + lo);
    const Long* was = pc.step + lo;
    for (int16_t i = (int16_t)(end - lo); --i >= 0;)        // gcc: cmpm.l (not unrolled)
        if (*now++ != *was++)
            return false;
    return true;
#endif
}

#ifndef PLACE_CACHE_OFF
bool refreshFrame(PlaceCache& pc, const PresentInput& in, int ndli, uint8_t dmactl,
                  uint8_t hscrol, Band* out, uint8_t& delta)
{
    PlaceFrame& f = pc.frame;
    if (f.walk != s_walk || f.ndli != ndli || f.dmactl != dmactl || f.hscrol != hscrol)
        return false;
    uint16_t end = 0;
    int firstChanged = ndli, pastChanged = 0;
    for (int k = 0; k < ndli; k++) {
        const PresentDli& d = in.dli[k];
        DliPlaced& c = pc.dli[k];
        if (d.first < end || d.first + d.n > kPresentDliSteps ||
            c.walk != s_walk || c.first != d.first || c.n != d.n || c.x0 != d.x0 ||
            c.dmactl != dmactl || c.hscrol != hscrol)
            return false;
        const PresentDliIdentity& id = in.dliIdentity[k];
        if (!id.timing || id.timing != c.timing) {
            const PresentStep* now = in.step + d.first;
            Long* was = pc.step + d.first;
            for (uint16_t i = d.n; i; i--, now++, was++) {
                Long next = *(const Long*)now;
                if (presentTimingChanged(*was ^ next, *now)) {
                    // Earlier palette values may already have been refreshed for this DLI.
                    c.walk = 0;
                    return false;
                }
                if (*was != next)
                    *was = next;
            }
            c.timing = id.timing;
        }
        if (!id.record || f.record[k] != id.record) {
            if (firstChanged == ndli)
                firstChanged = k;
            pastChanged = k + 1;
            f.record[k] = id.record;
        }
        f.tagged |= id.record != 0;
        end = (uint16_t)(d.first + d.n);
        dmactl = c.dmactlOut;
        hscrol = c.hscrolOut;
    }
    if (firstChanged == ndli)
        return true;
    uint16_t first = f.grouped ? f.firstBand[firstChanged] : 0;
    uint16_t last = f.grouped ? f.firstBand[pastChanged] : f.nout;
    for (uint16_t i = first; i < last; i++) {
        uint8_t value = in.step[f.source[i]].value;
        if (out[i].value == value)
            continue;
        out[i].value = value;
        uint8_t reg = out[i].reg;
        delta |= structural(reg) ? kStructure : kColours;
        if (reg < kPmRegs || reg == kPrior || reg == kDmactl || reg == kGractl || reg == kPmbase)
            delta |= kSpriteBands;
    }
    return true;
}
#endif

// Frame `in`'s DLIs' steps placed at the walk's lines (the DLIs the walk found and the frame
// recorded), as bands in line order: a DLI's jumps from the line after its own, its writes
// from the line they show on.
const char* placeDlis(const PresentInput& in, Band* out, uint16_t& nout)
{
    nout = 0;
    if (in.stepOver)
        return "the presenter: more DLI steps in a frame than it holds";
    PlaceCache& pc = out == s_cband ? s_collisionPlace : s_picturePlace;
    uint8_t dmactl = in.top[kDmactl], hscrol = (uint8_t)(in.top[kHscrol] & 15);
    int ndli = in.dlis < s_sigReq ? in.dlis : s_sigReq;
    if (ndli > kPresentMaxDli)
        ndli = kPresentMaxDli;
    PlaceFrame& f = pc.frame;
#ifndef PLACE_CACHE_OFF
    // a frame whose DLIs are the same table records as the last call's, over the same walk and
    // top (tabSeq: runtime.h), is the last call's without a look at its DLIs
    if (in.tabSeq && in.tabSeq == pc.tabSeq && in.tabBase == pc.tabBase && f.walk == s_walk &&
        f.ndli == ndli && f.dmactl == dmactl && f.hscrol == hscrol) {
#ifdef DLI_TABLE_CHECK
        g_dliSealChecked++;
        if (!sameFrame(pc, in, ndli, dmactl, hscrol))
            g_dliSealBad++;
#endif
        g_presentStats.placedFrames++;
        nout = f.nout;
        return 0;
    }
#endif
    pc.tabSeq = 0;
    if (sameFrame(pc, in, ndli, dmactl, hscrol)) {
        pc.tabSeq = in.tabSeq;
        pc.tabBase = in.tabBase;
        g_presentStats.placedFrames++;
        nout = f.nout;
        return 0;
    }
#ifndef PLACE_CACHE_OFF
    uint8_t delta = 0;
    if (refreshFrame(pc, in, ndli, dmactl, hscrol, out, delta)) {
        pc.tabSeq = in.tabSeq;
        pc.tabBase = in.tabBase;
        if (!delta) {
            g_presentStats.placedFrames++;
            nout = f.nout;
            return 0;
        }
        if (out == s_band) {
            s_bandDeltaBase = s_bandGen;
            s_bandDelta = (uint8_t)(delta & (kStructure | kColours));
            s_bandGen++;
            if (delta & kSpriteBands)
                s_bandLayoutGen++;
        }
        g_presentStats.placedKept += ndli;
        nout = f.nout;
        return 0;
    }
#endif
    if (out == s_band) {
        s_bandGen++;
        s_bandLayoutGen++;
        s_bandSourceGen++;
        s_bandDeltaBase = 0;
    }
    f.walk = 0;
    f.tagged = false;
    f.grouped = true;
    f.ndli = (uint8_t)ndli;
    f.dmactl = dmactl;
    f.hscrol = hscrol;
    for (int k = 0; k < ndli; k++) {
        f.firstBand[k] = nout;
        const PresentDli& d = in.dli[k];
        const PresentStep* st = in.step + d.first;
        int L = s_dliAt[k];
        DliPlaced& c = pc.dli[k];
        Band* b = pc.band + d.first;
        uint16_t* source = pc.source + d.first;
        const PresentDliIdentity& id = in.dliIdentity[k];
        bool knownTiming = id.timing && c.timing == id.timing;
        if (samePlaced(c, pc.step + d.first, d, dmactl, hscrol, (const Long*)st, knownTiming)) {
            g_presentStats.placedKept++;
#ifndef PLACE_CACHE_OFF
        } else if (sameTiming(c, (const PresentStep*)(pc.step + d.first), d, dmactl, hscrol, st)) {
            g_presentStats.placedKept++;
            const Long* from = (const Long*)st;
            Long* to = pc.step + d.first;
            for (uint16_t i = d.n; i; i--)
                *to++ = *from++;
#endif
        } else {
            g_presentStats.placed++;
            // the slots this DLI fills are no other DLI's any more
            c.walk = 0;
            for (int o = 0; o < kPresentMaxDli; o++) {
                DliPlaced& e = pc.dli[o];
                if (e.walk && e.first < d.first + d.n && d.first < e.first + e.n)
                    e.walk = 0;
            }
            c.dmactl = dmactl;
            c.hscrol = hscrol;
            for (uint16_t i = 0; i < d.n; i++)
                if (st[i].kind == kStepJump) {
                    if (st[i].reg == kDmactl)
                        dmactl = st[i].value;
                    else if (st[i].reg == kHscrol)
                        hscrol = (uint8_t)(st[i].value & 15);
                }
            const bool compact = d.n && st[d.n - 1].compact();
            const PresentStep* timed = compact ? s_decoded : st;
            int ntimed = compact ? decodePokes(st, d.n) : d.n;
            if (ntimed < 0)
                return "the presenter: a Copper generator passed its decoded step bound";
            const char* why = presentTimeDli(L, d.x0, timed, ntimed, dmactl, hscrol, s_tLine, s_tCycle);
            if (why)
                return why;
            uint16_t nb = 0;
            for (uint16_t i = 0; i < ntimed; i++) {
                const PresentStep& s = timed[i];
                if ((s.kind != kStepJump && s.kind != kStepWrite) || !presented(s.reg))
                    continue;
                int at = s.kind == kStepJump ? L + 1 : s_tLine[i] + (s_tCycle[i] >= kDrawCycle ? 1 : 0);
                if (at >= kLast)            // after the display: the next frame's top holds it
                    continue;
                // in line order, after the bands of its line already placed
                uint16_t j = nb++;
                while (j && b[j - 1].line > at) {
                    b[j] = b[j - 1];
                    source[j] = source[j - 1];
                    j--;
                }
                source[j] = compact ? s_recordIndex[i] : i;
                b[j].line = (uint8_t)at;
                b[j].reg = s.reg;
            }
            const Long* from = (const Long*)st;
            Long* to = pc.step + d.first;
            for (uint16_t i = d.n; i; i--)
                *to++ = *from++;
            c.first = d.first;
            c.n = d.n;
            c.nb = nb;
            c.x0 = d.x0;
            c.dmactlOut = dmactl;
            c.hscrolOut = hscrol;
            c.walk = s_walk;
        }
        c.timing = id.timing;
        f.record[k] = id.record;
        f.tagged |= id.record != 0;
        dmactl = c.dmactlOut;
        hscrol = c.hscrolOut;
        if (nout + c.nb > kMaxBands)
            return "the presenter: more DLI register changes in a frame than it holds";
        if (!c.nb)
            continue;
        if (!nout || out[nout - 1].line <= b[0].line) {     // after every band placed
            for (uint16_t i = 0; i < c.nb; i++) {
                f.source[nout] = (uint16_t)(d.first + source[i]);
                out[nout++] = {b[i].line, b[i].reg, st[source[i]].value};
            }
            continue;
        }
        f.grouped = false;
        for (uint16_t i = 0; i < c.nb; i++) {               // among them, after its line's
            uint16_t j = nout++;
            while (j && out[j - 1].line > b[i].line) {
                out[j] = out[j - 1];
                f.source[j] = f.source[j - 1];
                j--;
            }
            out[j] = {b[i].line, b[i].reg, st[source[i]].value};
            f.source[j] = (uint16_t)(d.first + source[i]);
        }
    }
    for (int k = 0; k < ndli; k++)
        f.dli[k] = in.dli[k];
    f.firstBand[ndli] = nout;
    f.nout = nout;
    f.walk = s_walk;
    pc.tabSeq = in.tabSeq;
    pc.tabBase = in.tabBase;
    return 0;
}

// The registers by scanline, from the top and the bands.
struct Cursor {
    uint8_t regs[0x50];
    const Band* b;
    const Band* end;
    void begin(const uint8_t* top, const Band* bands, uint16_t n)
    {
        copy50(regs, top);
        b = bands;
        end = bands + n;
    }
    // the bands to line `line`; whether any took effect
    bool to(int line)
    {
        bool any = false;
        for (; b < end && b->line <= line; b++) {
            regs[b->reg] = b->value;
            any = true;
        }
        return any;
    }
};

// The bands of COLPM0 to PRIOR (the registers colourBytes reads), in line order (s_colBand,
// splitBands'): emitCopper's colours by line, each band against the registers the ones before it
// leave, from the top's. A line whose bands change none moves no colour (setColours, after the
// last line that had one, left s_col as every colour s_care names).
static_assert(kColpm0 + 4 == kColpf0 && kColpf0 + 3 == kColpf3 && kColpf3 + 1 == kColbk &&
              kColbk + 1 == kPrior, "colourBytes' registers are COLPM0 to PRIOR");
const int kColourRegs = kPrior - kColpm0 + 1;
Band s_colBand[kMaxBands + kPresentColWrites];     // with main code's colour writes
uint16_t s_colSource[kMaxBands + kPresentColWrites]; // byte offsets in PresentInput
uint16_t s_ncolBand;
const char* checkRegs(const uint8_t* regs)
{
    if (regs[kPrior] & 0xC0)
        return "the presenter: a GTIA mode (PRIOR bits 6-7)";
    if (regs[kChactl] & 0x04)
        return "the presenter: CHACTL's vertical reflection";
    return 0;
}

// The bands' own checks: the top's and every band's registers, and the playfield's DMA (its
// enable and width) and VSCROL the same over the frame (the walk takes VSCROL from the top).
const char* checkBands(const uint8_t* top, const Band* b, uint16_t n)
{
    uint8_t regs[0x50];
    copy50(regs, top);
    const char* why = checkRegs(regs);
    for (uint16_t i = 0; i < n && !why; i++) {
        if (b[i].reg == kDmactl && ((b[i].value ^ top[kDmactl]) & 0x23))
            return "the presenter: the playfield's DMA changes within a frame (DMACTL in a DLI)";
        if (b[i].reg == kVscrol && ((b[i].value ^ top[kVscrol]) & 15))
            return "the presenter: VSCROL changes within a frame";
        regs[b[i].reg] = b[i].value;
        why = checkRegs(regs);
    }
    return why;
}

// ---- the last frame built, for the frames that change nothing -----------------------------
// The registers a frame depends on: DMACTL, CHACTL, CHBASE, PRIOR, GRACTL, PMBASE, HSCROL,
// VSCROL, COLBK, COLPF0-3 and COLPM0-3.
const int kSigRegs = 17;
void sigRegs(const uint8_t* regs, uint8_t* out)
{
    out[0] = regs[kDmactl];
    out[1] = regs[kChactl];
    out[2] = regs[kChbase];
    out[3] = regs[kPrior];
    out[4] = regs[kGractl];
    out[5] = regs[kPmbase];
    out[6] = regs[kHscrol];
    out[7] = regs[kVscrol];
    out[8] = regs[kColbk];
    for (int i = 0; i < 4; i++) {
        out[9 + i] = regs[kColpf0 + i];
        out[13 + i] = regs[kColpm0 + i];
    }
}
// What differs from a signature: kStructure (DMACTL to VSCROL), kColours (the rest)
const int kSigStructure = 8;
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
// The frame presented's bands the same as the last frame built's, compared as longs, rounded
// up into the arrays' room: keepBuilt copies the same longs, and bytes past the last band that
// differ leave the bands to bandDiff
static_assert(kMaxBands * sizeof(Band) % sizeof(Long) == 0, "the bands' room is whole longs");
uint16_t bandLongs(uint16_t n) { return (uint16_t)((n * sizeof(Band) + 3) / sizeof(Long)); }
bool sameBands()
{
    if (s_nband != s_nkeep)
        return false;
    const Long* a = (const Long*)s_band;
    const Long* b = (const Long*)s_keep;
    for (uint16_t k = bandLongs(s_nband); k; k--)
        if (*a++ != *b++)
            return false;
    return true;
}
// The bands against the last frame built's: kStructure when a structural register's bands
// differ, kColours when others do.
uint8_t bandDiff(const Band* a, uint16_t na, const Band* b, uint16_t nb)
{
    // bands of the same lines and registers, band for band (most frames): one pass
    if (na == nb) {
        uint8_t d = 0;
        uint16_t k = 0;
        for (; k < na; k++) {
            if (a[k].line != b[k].line || a[k].reg != b[k].reg)
                break;
            if (a[k].value != b[k].value) {
                if (structural(a[k].reg))
                    return kStructure;
                d = kColours;
            }
        }
        if (k == na)
            return d;
    }
    uint16_t i = 0, j = 0;
    for (;;) {
        while (i < na && !structural(a[i].reg))
            i++;
        while (j < nb && !structural(b[j].reg))
            j++;
        if (i == na || j == nb)
            break;
        if (a[i].line != b[j].line || a[i].reg != b[j].reg || a[i].value != b[j].value)
            return kStructure;
        i++;
        j++;
    }
    if (i != na || j != nb)
        return kStructure;
    bool any = na != nb;
    for (uint16_t k = 0; k < na && !any; k++)
        any = a[k].line != b[k].line || a[k].reg != b[k].reg || a[k].value != b[k].value;
    return any ? kColours : 0;
}
// the display list's bytes the walk read, as runs of consecutive addresses
const int kSigDl = 256, kSigRuns = 8;
struct Run {
    uint16_t addr;
    uint16_t at, n;     // their bytes: s_sigDl[at..at + n)
    bool marked;
};
uint8_t s_sigDl[kSigDl];
Run s_runs[kSigRuns];
uint8_t s_nruns;
uint16_t s_sigDlLen;
bool s_sigOver;
uint8_t s_sigTop[kSigRegs];
uint16_t s_sigDlist;
bool s_sigValid = false;
bool s_sigDliIrq;
// the granules the frame reads, rounded out to longwords (4 granules)
struct Range {
    uint16_t first, n;  // the first granule (a multiple of 4), and the longwords
};
const int kRanges = 16;
Range s_ranges[kRanges];
uint8_t s_nranges;
bool s_rangesOver;
// main code's HPOS and SIZE in the frame built: the top's, and the writes
uint8_t s_sigPmTop[kPmRegs];
PresentPmWrite s_sigPm[kPresentPmWrites];
uint8_t s_sigNpm;
// main code's colour writes in the frame built
PresentColWrite s_sigCol[kPresentColWrites];
uint16_t s_sigNcol;
// PM memory at PMBASE $A0 (T9 marks $A300-$A7FF), as longwords of granule marks
const uint16_t kPmGranules = (0xA000 + 0x300) >> 3, kPmLongs = (0x800 - 0x300) >> 5;
bool s_pmChanged;

bool granulesDirty(uint16_t first, uint16_t last);
void granulesClear(uint16_t first, uint16_t last);

bool dlistChanged()
{
    for (uint8_t i = 0; i < s_nruns; i++) {
        const Run& r = s_runs[i];
        if (r.marked && !granulesDirty(r.addr >> 3, (uint16_t)(r.addr + r.n - 1) >> 3))
            continue;
        const uint8_t* b = s_sigDl + r.at;
        const uint8_t* g = rt_guest + r.addr;
        for (uint16_t k = r.n; k; k--)
            if (*g++ != *b++)
                return true;
    }
    return false;
}

// A run partly outside the translator's marked ranges still compares all its bytes. Clear
// only after the pixel walk has consumed any overlapping marks.
void keepDlist()
{
    for (uint8_t i = 0; i < s_nruns; i++) {
        Run& r = s_runs[i];
        uint16_t last = (uint16_t)(r.addr + r.n - 1);
        r.marked = false;
        for (uint16_t k = 0; k < dlist_mark_count; k++) {
            if (r.addr >= dlist_mark_ranges[k][0] && last <= dlist_mark_ranges[k][1]) {
                r.marked = true;
                granulesClear(r.addr >> 3, last >> 3);
                break;
            }
        }
    }
}

// Whether main code's players and missiles differ from the frame built: their registers or
// writes, or a mark in PM memory.
bool pmDiffers(const PresentInput& in)
{
    if (s_pmChanged)
        return true;
    for (int r = 0; r < kPmRegs; r++)
        if (in.top[r] != s_sigPmTop[r])
            return true;
    if (in.npm != s_sigNpm || in.pmOver)
        return true;
    for (uint8_t i = 0; i < in.npm; i++) {
        const PresentPmWrite& a = in.pm[i];
        const PresentPmWrite& b = s_sigPm[i];
        if (a.line != b.line || a.reg != b.reg || a.value != b.value)
            return true;
    }
    const uint32_t* p = (const uint32_t*)(rt_dirty + kPmGranules);
    for (int k = 0; k < kPmLongs; k++)
        if (p[k])
            return true;
    return false;
}
// Whether main code's colour writes differ from the frame built's.
bool colDiffers(const PresentInput& in)
{
    if (in.ncol != s_sigNcol)
        return true;
    for (uint16_t i = 0; i < in.ncol; i++) {
        const PresentColWrite& a = in.col[i];
        const PresentColWrite& b = s_sigCol[i];
        if (a.line != b.line || a.reg != b.reg || a.value != b.value)
            return true;
    }
    return false;
}
void keepPmInput(const PresentInput& in)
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

// The frame built: its main-code writes, PM memory's marks cleared, and its bands.
void keepBuilt(const PresentInput& in)
{
    s_sigNcol = in.ncol;
    for (uint16_t i = 0; i < in.ncol; i++)
        s_sigCol[i] = in.col[i];
    keepPmInput(in);
    const Long* from = (const Long*)s_band;
    Long* to = (Long*)s_keep;
    for (uint16_t k = bandLongs(s_nband); k; k--)
        *to++ = *from++;
    s_nkeep = s_nband;
    s_keepGen = s_bandGen;
    sigRegs(in.top, s_sigTop);
    s_sigDliIrq = g_presentDliIrq;
}

uint8_t dlRead(uint16_t a)
{
    uint8_t v = guestRead(a);
    if (s_sigDlLen == kSigDl) {
        s_sigOver = true;
        return v;
    }
    Run* r = s_nruns ? &s_runs[s_nruns - 1] : 0;
    if (!r || r->addr + r->n != a) {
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

// What this frame shares with the last one built: kSame when its registers, display list,
// bands and marks are the same, kPmOnly for a PM input difference alone, kRecolour when
// the colours or DLI delivery can differ, kRedraw when its pixels need checking, else
// kRebuild. Bands use the last walk's lines, which hold while its display list does.
const int kRebuild = 0, kRedraw = 1, kRecolour = 2, kSame = 3, kPmOnly = 4;
int compareLast()
{
    const PresentInput& in = *s_in;
    if (!s_sigValid)
        return kRebuild;
    const uint8_t* top = in.top;
    if ((uint16_t)(top[kDlistl] | top[kDlisth] << 8) != s_sigDlist || dlistChanged())
        return kRebuild;
    uint8_t d = sigDiff(top, s_sigTop);
    if (d & kStructure)
        return kRebuild;
    if (placeDlis(in, s_band, s_nband))
        return kRebuild;            // the walk finds the stop again
    if (s_keepGen != s_bandGen || s_nband != s_nkeep) {     // the same bands differ in nothing
        if (s_bandDeltaBase == s_keepGen && s_nband == s_nkeep)
            d |= s_bandDelta;
        else if (sameBands())
            s_keepGen = s_bandGen;
        else
            d |= bandDiff(s_band, s_nband, s_keep, s_nkeep);
    }
    if (d & kStructure)
        return kRedraw;
    for (uint8_t i = 0; i < s_nranges; i++) {
        const uint32_t* p = (const uint32_t*)(rt_dirty + s_ranges[i].first);
        uint16_t k = s_ranges[i].n;
        for (; k >= 4; k -= 4, p += 4)
            if (p[0] | p[1] | p[2] | p[3])
                return kRedraw;
        for (; k; k--)
            if (*p++)
                return kRedraw;
    }
    if (d || s_sigDliIrq != g_presentDliIrq || colDiffers(in))
        return kRecolour;
    return pmDiffers(in) ? kPmOnly : kSame;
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

inline uint16_t charBase(uint8_t mode, uint8_t chbase)
{
    return mode <= 4 ? (uint16_t)((chbase & 0xFC) << 8) : (uint16_t)((chbase & 0xFE) << 8);
}

// The last walk's HSCROL slots (O19): each slot's index in the lists' own planes plus 1, 0 for
// none, their count, and a count of the changes of them (a list's own planes hold another walk's slots
// while its s_listOwnGen is another).
uint8_t s_own[kPresentLines];
uint8_t s_nown = 0;
uint16_t s_ownGen = 1;
uint16_t s_listOwnGen[kPresentLists];
const int kPlaneRowWords = (kPresentLines + 31) / 32;
uint32_t s_planeOwnRows[kPlaneRowWords]; // scanlines with storage in each Copper list

// The planes' writes so far, counted: a list's sprites masked against the planes (maskSprites)
// hold while it is the same.
uint32_t s_planeGen = 1;

// Each list's slots whose planes are not yet the converted planes', a bit a slot (bit s & 31 of
// long s >> 5): a conversion sets them for every list, and a list built takes them (copyPlanes)
// before it shows.
uint32_t s_planesStale[kPresentLists][kPlaneRowWords];

struct RowMasks {
    uint32_t low[33];
    constexpr RowMasks() : low{} {
        for (int i = 1; i <= 32; i++)
            low[i] = low[i - 1] * 2 + 1;
    }
};
constexpr RowMasks kRowMasks;

template <class Use>
void planeRowMasks(int first, int end, Use use)
{
    for (int row = first; row < end;) {
        int word = row >> 5;
        int base = word * 32;
        int stop = end < base + 32 ? end : base + 32;
        use(word, kRowMasks.low[stop - base] ^ kRowMasks.low[row - base]);
        row = stop;
    }
}

// A mode line's screen bytes as ANTIC fetched them, kept when main code first stores into one of
// them after the fetch (presentScreenStore, T17 point 4), at its first slot: the frame's input
// they were kept for (the input and its count), the line's address and bytes.
struct RowSnap {
    const PresentInput* in;
    uint16_t frame, ms;
    uint8_t bytes;
    uint8_t b[kScrollBytes];
};
RowSnap s_snap[kPresentLines];

// The `h` scanlines of a mode line from slot `first` (h already cut at the display's end).
void convert(int first, int h, const Line& key)
{
    uint8_t* p0 = g_present.planes + first * kPresentBytes;
    s_planeGen++;
    planeRowMasks(first, first + h, [](int word, uint32_t rows) {
        rows &= s_planeOwnRows[word];
        if (rows)
            for (auto& list : s_planesStale)
                list[word] |= rows;
    });
    g_presentStats.converted += (uint32_t)h;
    if (key.mode == 0) {
        for (int p = 0; p < 3; p++) {
            uint16_t* q = (uint16_t*)(p0 + p * kPresentPlane);
            for (int i = 0; i < h * kPresentBytes / 2; i++)
                q[i] = 0;
        }
        return;
    }
    uint8_t codes[kScrollBytes];
    uint8_t bytes = key.scroll ? kScrollBytes : kBytes[key.mode];
    fetch(key.ms, bytes, codes);
    // the bytes as ANTIC fetched them, when main code stored into them after the fetch: its
    // DLIs' HSCROL, read as of their scanline, and its bytes then come from the same instant. A
    // byte memory no longer holds is marked again (the build cleared its mark), so that the next
    // build converts the line anew.
    const RowSnap& snap = s_snap[first];
    if (snap.in == s_in && snap.frame == s_in->frame && snap.ms == key.ms && snap.bytes == bytes)
        for (uint8_t i = 0; i < bytes; i++)
            if (codes[i] != snap.b[i]) {
                codes[i] = snap.b[i];
                rt_dirty[msAdd(key.ms, i) >> 3] = 0xFF;
            }
    uint32_t* used = s_used[first];
    for (int k = 0; k < 4; k++)
        used[k] = 0;
    if (key.mode == 6 || key.mode == 7) {
        uint16_t chars[kTextColumns];
        for (int i = 0; i < kTextColumns; i++) {
            uint8_t code = codes[i];
            uint8_t glyph = code & 0x3F;
            used[glyph >> 5] |= 1UL << (glyph & 31);
            chars[i] = (uint16_t)(((code >> 6) << 8) | glyph);
        }
        int shift = key.mode == 7;
        for (int r = 0; r < h; r++, p0 += kPresentBytes) {
            const Part& pt = key.p[r < key.split ? 0 : 1];
            const uint8_t* font = rt_guest + charBase(key.mode, pt.chbase) + (r >> shift);
            rt_present_text_row(p0, chars, font);
        }
        return;
    }
    if (key.mode != 8) {
        for (uint8_t i = 0; i < bytes; i++) {
            uint8_t g = codes[i] & 0x7F;
            used[g >> 5] |= 1UL << (g & 31);
        }
    }
    for (int r = 0; r < h; r++, p0 += kPresentBytes) {
        uint8_t* p1 = p0 + kPresentPlane;
        uint8_t* p2 = p1 + kPresentPlane;
        const Part& pt = key.p[r < key.split ? 0 : 1];
        // the bytes b0-40 hold the line's characters, codes[b + off]; the rest are blank
        int b0 = 1, off = -1;
        if (key.scroll) {
            b0 = 0;
            off = 3 - (pt.hscrol >> 2);
        }
        p0[0] = p1[0] = p2[0] = 0;
        p0[41] = p1[41] = p2[41] = 0;
        uint16_t cbase = charBase(key.mode, pt.chbase);
        switch (key.mode) {
        case 2: {
            const uint8_t* font = rt_guest + (uint16_t)(cbase + r);
            for (int b = b0; b <= 40; b++) {
                uint8_t c = codes[b + off];
                uint8_t g = font[(c & 0x7F) << 3];
                if (c & 0x80) {
                    if (pt.chactl & 1)
                        g = 0;
                    if (pt.chactl & 2)
                        g = (uint8_t)~g;
                }
                p0[b] = 0xFF;
                p1[b] = (uint8_t)~g;
                p2[b] = g;
            }
            break;
        }
        case 4: {
            const uint8_t* font = rt_guest + (uint16_t)(cbase + key.row + r);
            for (int b = b0; b <= 40; b++) {
                uint8_t c = codes[b + off];
                uint32_t t = s_mode4[c >> 7][font[(c & 0x7F) << 3]];
                p0[b] = (uint8_t)t;
                p1[b] = (uint8_t)(t >> 8);
                p2[b] = (uint8_t)(t >> 16);
            }
            break;
        }
        case 8:
            for (int i = 0; i < 10; i++) {
                uint8_t b = codes[i];
                for (int j = 0; j < 4; j++) {
                    uint8_t v = (uint8_t)((b >> (6 - 2 * j)) & 3);
                    p0[1 + 4 * i + j] = (v & 1) ? 0xFF : 0;
                    p1[1 + 4 * i + j] = (v & 2) ? 0xFF : 0;
                    p2[1 + 4 * i + j] = 0;
                }
            }
            break;
        }
        if (key.scroll) {           // within the normal width: byte 0's last 2k, byte 40's first 8 - 2k
            uint8_t m = (uint8_t)((1 << (2 * (pt.hscrol & 3))) - 1);
            p0[0] &= m;
            p1[0] &= m;
            p2[0] &= m;
            p0[40] &= (uint8_t)~m;
            p1[40] &= (uint8_t)~m;
            p2[40] &= (uint8_t)~m;
        }
    }
}

// The conversions the walk found, which presentConvert makes after the marks are cleared: a
// write meanwhile marks its granule again, for the next frame.
struct Pending {
    int16_t first, h;
    Line key;
};
Pending s_pend[kPresentLines];
uint8_t s_npend = 0;

inline bool setHits(const SetUse* set, const uint32_t* u)
{
    return set && set->dirty && ((u[0] & set->glyphs[0]) | (u[1] & set->glyphs[1]) |
                                 (u[2] & set->glyphs[2]) | (u[3] & set->glyphs[3]));
}

// The lines of one display-list instruction, from scanline `line`: to convert when what they
// show changed, their screen bytes are dirty, or a glyph they use is (of either part's set).
void showLines(int line, const Line& key, bool spanDirty, const SetUse* set0, const SetUse* set1)
{
    int first = line - kPresentFirst;
    int h = key.h;
    if (line + h > kLast)
        h = kLast - line;
    Line& c = s_line[first];
    const uint32_t* u = s_used[first];
    if (!spanDirty && c.mode != kInvalid && sameLine(c, key) && !setHits(set0, u) &&
        !setHits(set1, u))
        return;
    c = key;
    for (int r = 1; r < h; r++)
        s_line[first + r].mode = kInvalid;
    s_showsStale = true;
    Pending& q = s_pend[s_npend++];
    q.first = (int16_t)first;
    q.h = (int16_t)h;
    q.key = key;
}

// ---- players and missiles ----------------------------------------------------------------
// HPOS and SIZE by scanline: each register's values, from the line each takes effect
const int kSegs = 64;
typedef PmSeg Seg;
struct Segs {
    alignas(2) Seg seg[kPmRegs][kSegs];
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
// data. A band moves only these.
uint16_t s_care;
// Occupied rows in each list's sprite blocks, one bit per scanline.
uint32_t s_sprLines[kPresentLists][kPresentSprites][8];

// Register `reg`'s value from line `at` on (at no earlier than its last segment's).
const char* segAdd(Segs& S, uint8_t reg, int at, uint8_t value)
{
    Seg* sg = S.seg[reg];
    uint8_t& n = S.n[reg];
    if (at < sg[n - 1].from)
        at = sg[n - 1].from;
    if (at >= kLast)                // after the display: the next frame's top holds it
        return 0;
    if (at == sg[n - 1].from) {
        sg[n - 1].value = value;
        return 0;
    }
    if (n == kSegs)
        return "the presenter: more HPOS or SIZE values for one register than it holds";
    sg[n].from = (uint8_t)at;
    sg[n].value = value;
    n++;
    return 0;
}

// The frame's HPOS and SIZE as each register's values by line, from the top's: the bands' and
// main code's writes in line order, a band before main code's writes of its line. A main-code
// write takes effect no earlier than the one before it to the same register (on the A500 its
// line comes from the guest clock, which may wrap within a frame).
const char* pmSegments(const PresentInput& in, const Band* bands, uint16_t nbands, Segs& S)
{
    if (in.pmOver)
        return "the presenter: more HPOS and SIZE writes in a frame than it holds";
    for (int r = 0; r < kPmRegs; r++) {
        S.seg[r][0].from = kPresentFirst;
        S.seg[r][0].value = in.top[r];
        S.n[r] = 1;
    }
    uint8_t lastAt[kPmRegs];
    for (int r = 0; r < kPmRegs; r++)
        lastAt[r] = kPresentFirst;
    uint16_t b = 0;
    for (int i = 0; i <= in.npm; i++) {
        int at = 0x7FFF;
        if (i < in.npm) {
            const PresentPmWrite& w = in.pm[i];
            at = w.line < lastAt[w.reg] ? lastAt[w.reg] : w.line;
            lastAt[w.reg] = (uint8_t)at;
        }
        for (; b < nbands && bands[b].line <= at; b++)
            if (bands[b].reg < kPmRegs) {
                const char* why = segAdd(S, bands[b].reg, bands[b].line, bands[b].value);
                if (why)
                    return why;
            }
        if (i < in.npm) {
            const char* why = segAdd(S, in.pm[i].reg, at, in.pm[i].value);
            if (why)
                return why;
        }
    }
    return 0;
}

// The colour index of a sprite's colour 1, 2 or 3 (runtime.h, kPresentColours)
constexpr uint8_t kSpriteColour[kPresentSprites][3] = {
    {6, 7, 0}, {6, 7, 0}, {8, 9, 0}, {8, 9, 0}, {10, 11, 12}, {10, 11, 12}, {13, 14, 15}, {13, 14, 15}};

// PM memory as main code left it at its last pacing wait, laid out as page $A0 ($A300-$A7FF
// used), and where buildSprites reads PM memory: there when it was taken since the last build,
// else in guest memory (presentBuild).
alignas(4) uint8_t s_pmSnap[0x800];
bool s_pmFresh = false;     // taken since the last build
bool s_pmSnapped = false;   // the last build read it
const uint8_t* s_pmBase = 0;
const int kPmRowBytes = kPresentPmRowBytes;
struct alignas(4) PmRows {
    uint8_t row[kPresentPmPages][kPmRowBytes]; // PM page, missiles first
    uint8_t pages;                           // bits 3-7, as in rt_pm_pages
};
PmRows s_pmWaitRows, s_pmLiveRows, s_pmSnapRows;
alignas(4) uint8_t s_pmListRows[kPresentLists][kPmRowBytes]; // union for sprites sharing a row
PmRows s_pmObjectRows[kPresentLists];
alignas(4) uint8_t s_pmLast[0x500];                          // last source selected by the presenter
uint32_t s_pmGroups[kPresentPmPages];                         // nonempty groups of 8 rows
bool s_pmAll = true;

inline void pmMark(uint8_t* rows, int row)
{
    rows[row >> 3] |= (uint8_t)(1u << (row & 7));
}

inline bool pmMarked(const uint8_t* rows, int row)
{
    return rows[row >> 3] & (1u << (row & 7));
}

struct PmRowOffsets {
    uint32_t packed[256];
    constexpr PmRowOffsets() : packed{} {
        for (int bits = 1; bits < 256; bits++) {
            int shift = 0;
            for (int row = 0; row < 8; row++)
                if (bits & (1 << row)) {
                    packed[bits] |= (uint32_t)(row + 1) << shift;
                    shift += 4;
                }
        }
    }
};
constexpr PmRowOffsets kPmRowOffsets;

template <bool Clear = false>
int firstMarkedRow(const uint32_t* rows, int from, int to)
{
    int k = from >> 5;
    uint32_t bits = (Clear ? ~rows[k] : rows[k]) >> (from & 31);
    while (!bits) {
        from = ++k * 32;
        if (from >= to)
            return to;
        bits = Clear ? ~rows[k] : rows[k];
    }
    if (!(bits & 0xFFFF)) {
        from += 16;
        bits >>= 16;
    }
    if (!(bits & 0xFF)) {
        from += 8;
        bits >>= 8;
    }
    for (; !(bits & 1); bits >>= 1)
        from++;
    return from < to ? from : to;
}

template <class Use>
void pmRows(const uint8_t* rows, Use use)
{
    for (int base = 0; base < 256; base += 32, rows += 4) {
        if (!*(const Long*)rows)
            continue;
        for (int b = 0; b < 4; b++)
            for (uint32_t offsets = kPmRowOffsets.packed[rows[b]]; offsets; offsets >>= 4)
                use(base + 8 * b + (int)(offsets & 15) - 1);
    }
}

void collectPmRows(bool atWait)
{
    uint8_t pages = s_pmAll ? 0xF8 : rt_pm_pages;
    if (!pages)
        return;
    for (int page = 0; page < kPresentPmPages; page++) {
        if (!(pages & (8u << page)))
            continue;
        Long* incoming = (Long*)rt_pm_rows[page];
        Long* live = (Long*)s_pmLiveRows.row[page];
        Long* wait = (Long*)s_pmWaitRows.row[page];
        Long* collide = (Long*)g_collidePmRows[page];
        for (int k = 0; k < kPmRowBytes / 4; k++) {
            Long marked = incoming[k];
            Long rows = s_pmAll ? 0xFFFFFFFF : marked;
            live[k] |= rows;
            wait[k] |= rows;
            collide[k] |= marked;
            incoming[k] = 0;
        }
    }
    s_pmLiveRows.pages |= pages;
    s_pmWaitRows.pages |= pages;
    s_pmAll = false;
    rt_pm_pages = 0;
    if (atWait)
        rt_pm_pending = -1;
    else if (rt_pm_pending >= 0) {
        int page = rt_pm_pending >> 8;
        // VERTB can fall between the mark and its store.
        pmMark(rt_pm_rows[page], (uint8_t)rt_pm_pending);
        rt_pm_pages = (uint8_t)(8u << page);
    }
}

// Compare marked bytes of one page, and apply the changed bits to each list a granule at a time.
__attribute__((noinline)) bool selectPmPage(int page, uint8_t* rows, uint8_t* other, bool restoreLive)
{
    const uint8_t* source = s_pmBase + 0x300 + page * 0x100;
    uint8_t* last = s_pmLast + page * 0x100;
    uint8_t* display = rt_dirty + kPmGranules + page * kPmRowBytes;
    uint32_t occupied = s_pmGroups[page];
    bool changed = false;
    for (int group = 0; group < kPmRowBytes; group += 4) {
        Long& marked = *(Long*)(rows + group);
        if (!marked)
            continue;
        for (int byte = group; byte < group + 4; byte++) {
            uint8_t bits = 0;
            for (uint32_t offsets = kPmRowOffsets.packed[rows[byte]]; offsets; offsets >>= 4) {
                int bit = (int)(offsets & 15) - 1;
                int row = 8 * byte + bit;
                uint8_t value = source[row];
                if (value == last[row])
                    continue;
                last[row] = value;
                bits |= (uint8_t)(1u << bit);
            }
            if (!bits)
                continue;
            const Long* selected = (const Long*)(last + 8 * byte);
            uint32_t bit = 1u << byte;
            if (selected[0] | selected[1])
                occupied |= bit;
            else
                occupied &= ~bit;
            if (restoreLive)
                display[byte] = 0xFF;
            for (auto& object : s_pmObjectRows)
                object.row[page][byte] |= bits;
            for (auto& list : s_pmListRows)
                list[byte] |= bits;
            other[byte] |= bits;
            changed = true;
        }
        marked = 0;
    }
    s_pmGroups[page] = occupied;
    return changed;
}

void selectPmRows(bool snapped, bool restoreLive)
{
    PmRows& rows = snapped ? s_pmSnapRows : s_pmLiveRows;
    PmRows& other = snapped ? s_pmLiveRows : s_pmSnapRows;
    s_pmChanged = false;
    if (!rows.pages)
        return;
    for (int page = 0; page < kPresentPmPages; page++) {
        uint8_t pageBit = (uint8_t)(8u << page);
        if ((rows.pages & pageBit) && selectPmPage(page, rows.row[page], other.row[page], restoreLive)) {
            for (auto& object : s_pmObjectRows)
                object.pages |= pageBit;
            other.pages |= pageBit;
            s_pmChanged = true;
        }
    }
    rows.pages = 0;
}

// Skip empty groups of eight rows before reading the selected PM bytes. The first and final
// groups can cross a sprite register band's boundary, so clip the scan to the span.
template <bool P, bool M>
int pmScanOf(int s, int stop, uint32_t occupied)
{
    int end = (stop + 7) >> 3;
    for (int group = s >> 3; group < end; group++) {
        group = firstMarkedRow(&occupied, group, end);
        if (group == end)
            break;
        int first = group * 8, last = first + 8;
        if (s < first)
            s = first;
        if (last > stop)
            last = stop;
        for (; s < last; s++) {
            const uint8_t* p = s_pmBase + s;
            if ((P ? p[0x400] | p[0x500] | p[0x600] | p[0x700] : 0) | (M ? p[0x300] : 0))
                return s;
        }
    }
    return stop;
}

__attribute__((noinline)) int pmScan(int s, int stop, bool pl, bool mi)
{
    if (!pl)
        return pmScanOf<false, true>(s, stop, s_pmGroups[0]);
    uint32_t players = s_pmGroups[1] | s_pmGroups[2] | s_pmGroups[3] | s_pmGroups[4];
    return mi ? pmScanOf<true, true>(s, stop, players | s_pmGroups[0])
              : pmScanOf<true, false>(s, stop, players);
}

// A missile's word on its sprite by its two PM bits (bit 1 the left pixel pair), for each of
// SIZEM's widths: a bit 1, 2, 1 or 4 colour clocks, two Amiga pixels a clock.
struct MissileWords {
    uint16_t w[4][4];
    constexpr MissileWords() : w()
    {
        constexpr uint8_t kWidth[4] = {1, 2, 1, 4};
        for (int k = 0; k < 4; k++) {
            int px = 2 * kWidth[k];     // a bit's pixels
            uint16_t ones = (uint16_t)((1u << px) - 1);
            for (int d = 0; d < 4; d++)
                w[k][d] = (uint16_t)(((d & 2) ? ones << (16 - px) : 0) |
                                     ((d & 1) ? ones << (16 - 2 * px) : 0));
        }
    }
};
constexpr MissileWords kMissileWords;

// 1 << n, and kSpriteColour's bits in s_care (a variable shift costs the 68000 2 cycles a bit)
const uint32_t kBit32[32] = {
    1UL << 0, 1UL << 1, 1UL << 2, 1UL << 3, 1UL << 4, 1UL << 5, 1UL << 6, 1UL << 7,
    1UL << 8, 1UL << 9, 1UL << 10, 1UL << 11, 1UL << 12, 1UL << 13, 1UL << 14, 1UL << 15,
    1UL << 16, 1UL << 17, 1UL << 18, 1UL << 19, 1UL << 20, 1UL << 21, 1UL << 22, 1UL << 23,
    1UL << 24, 1UL << 25, 1UL << 26, 1UL << 27, 1UL << 28, 1UL << 29, 1UL << 30, 1UL << 31};
constexpr uint16_t kSpriteCare[kPresentSprites][3] = {
    {1u << 6, 1u << 7, 1u << 0}, {1u << 6, 1u << 7, 1u << 0}, {1u << 8, 1u << 9, 1u << 0},
    {1u << 8, 1u << 9, 1u << 0}, {1u << 10, 1u << 11, 1u << 12}, {1u << 10, 1u << 11, 1u << 12},
    {1u << 13, 1u << 14, 1u << 15}, {1u << 13, 1u << 14, 1u << 15}};
constexpr bool careIsColour()
{
    for (int sp = 0; sp < kPresentSprites; sp++)
        for (int c = 0; c < 3; c++)
            if (kSpriteCare[sp][c] != (1u << kSpriteColour[sp][c]))
                return false;
    return true;
}
static_assert(careIsColour(), "kSpriteCare is kSpriteColour's bits");

// ---- the sprites a list already holds ------------------------------------------------------
// A list's sprite blocks are built again only when what they come from changed since that list's
// last build: the marked PM rows, the HPOS and SIZE values by line
// (s_spr), and the registers by line that enable, check and place the objects (the top's and the
// bands' DMACTL, GRACTL, PRIOR and PMBASE). Otherwise the blocks stay, and the moves (s_pos), the
// colours shown (s_care) and the counts are that build's.
const int kSprSig = 1024;
struct SprKeep {
    bool valid;
    int simple;                    // visible sprites and missile width, -1 for the general layout
    uint8_t count[kPresentSprites]; // data rows of each sprite before any playfield mask
    uint16_t nsig;
    alignas(4) uint8_t sig[kSprSig];
    Pos pos[kMaxPos];
    uint16_t first[kPresentSprites];
    uint8_t npos;
    uint8_t inWindow;               // sprites with an occupied span that can reach the window
    uint16_t care, lines;
    bool masked;                    // its build placed objects under PRIOR $18 (maskSprites)
    uint32_t planeGen;              // s_planeGen as maskSprites masked them, 0 if it has not
};
SprKeep s_sprKeep[kPresentLists];
int s_completeList = -1;          // last list to finish conversion for publication

// Under PRIOR $18 (GTIA's PF0 and PF1 over the players), each object buildSprites placed: its
// slot, its sprite (bit 7 for a player or a player's half) and its HSTART, in line order. After
// the frame's conversions maskSprites clears, at each pixel the playfield shows as PF0 or PF1,
// the players' bits and the bits of the missiles a player covers there: as atari800 draws PRIOR
// $18 (antic.c's ANTIC_SetPrior and pm_lookup_table, PL_11), a player's pixel there shows the
// playfield, a missile's alone COLPF3 (the fifth player) over any playfield.
struct MaskJob {
    uint8_t row, sp;
    uint16_t h;
};
const uint8_t kMaskPlayer = 0x80;
MaskJob s_mask[kPresentSprites * kPresentLines];
uint16_t s_nmask;
int s_maskList = -1;            // the list whose sprites maskSprites masks, -1 for none
alignas(4) uint8_t s_sprSig[kSprSig];

// The registers by line buildSprites' lines read (HPOS and SIZE come from the segments): only
// their bands end a scan, and they are what the sprites come from with the segments.
Band s_pmBand[kMaxBands];       // the frame's bands of those registers, in line order
uint16_t s_npmBand;
Band s_hpBand[kMaxBands];       // its bands of HPOS and SIZE, in line order (pmSegments')
uint16_t s_nhpBand;
uint16_t s_hpSource[kMaxBands], s_pmSource[kMaxBands]; // indexes in s_band

// The frame's bands split into the lists that read them: s_hpBand, s_pmBand and s_colBand,
// each in line order (a band of a register no list reads in none), again only when
// placeDlis changed their positions or sources, or main code's writes changed lines or registers.
// Sprite values can then be refreshed at their saved indexes. s_colBand has main code's colour
// writes among the bands, a band before main code's writes of its line.
uint32_t s_splitGen = 0, s_splitSourceGen;
uint32_t s_splitSerial;
uint16_t s_splitN;
uint16_t s_splitCol;
uint16_t s_mainColourKeys[kPresentColWrites];

uint16_t mainColourKey(const PresentColWrite& w)
{
    return (uint16_t)(w.line << 8 | w.reg);
}

bool sameMainColourSlots(const PresentInput& in)
{
    if (in.ncol != s_splitCol)
        return false;
    for (uint16_t k = 0; k < in.ncol; k++)
        if (mainColourKey(in.col[k]) != s_mainColourKeys[k])
            return false;
    return true;
}

void splitBands()
{
    const PresentInput& in = *s_in;
    if (s_splitSourceGen == s_bandSourceGen && s_splitN == s_nband && sameMainColourSlots(in)) {
        if (s_splitGen != s_bandLayoutGen) {
            bool fifthChanged = false;
            for (uint16_t k = 0; k < s_nhpBand; k++)
                s_hpBand[k].value = s_band[s_hpSource[k]].value;
            for (uint16_t k = 0; k < s_npmBand; k++) {
                Band& b = s_pmBand[k];
                uint8_t value = s_band[s_pmSource[k]].value;
                if (b.reg == kPrior && ((b.value ^ value) & 0x10))
                    fifthChanged = true;
                b.value = value;
            }
            if (fifthChanged)
                s_splitSerial++;
            s_splitGen = s_bandLayoutGen;
        }
        return;
    }
    s_splitGen = s_bandLayoutGen;
    s_splitSourceGen = s_bandSourceGen;
    s_splitSerial++;
    s_splitN = s_nband;
    s_splitCol = in.ncol;
    const PresentColWrite* w = in.col;
    const PresentColWrite* we = in.col + in.ncol;
    Band* hp = s_hpBand;
    Band* pm = s_pmBand;
    Band* col = s_colBand;
    uint16_t band = 0, write = offsetof(PresentInput, col) + offsetof(PresentColWrite, value);
    const uint16_t* source = s_picturePlace.frame.source;
    uint16_t nhp = 0, npm = 0, ncol = 0, nmain = 0;
    for (const Band* b = s_band, *e = s_band + s_nband;; b++, band++) {
        for (; w < we && (b == e || w->line < b->line); w++) {
            *col++ = {w->line, w->reg, w->value};
            s_mainColourKeys[nmain++] = mainColourKey(*w);
            s_colSource[ncol] = write;
            write += sizeof(PresentColWrite);
            ncol++;
        }
        if (b == e)
            break;
        uint8_t r = b->reg, k = (uint8_t)(r - kColpm0);
        if (k < kColourRegs) {      // the colours first: most bands
            *col++ = *b;
            s_colSource[ncol] = (uint16_t)(offsetof(PresentInput, step) +
                source[band] * sizeof(PresentStep) + offsetof(PresentStep, value));
            ncol++;
            if (r != kPrior)
                continue;
        } else if (r < kPmRegs) {
            *hp++ = *b;
            s_hpSource[nhp++] = band;
            continue;
        } else if (r != kDmactl && r != kGractl && r != kPmbase)
            continue;
        *pm++ = *b;
        s_pmSource[npm++] = band;
    }
    s_nhpBand = nhp;
    s_npmBand = npm;
    s_ncolBand = ncol;
}

// What a list's sprites come from, but PM memory, into s_sprSig: its length, -1 if it does not fit.
int sprSig(const PresentInput& in, int simple)
{
    static const uint8_t kRegs[4] = {kDmactl, kGractl, kPrior, kPmbase};
    int n = 0;
    if (simple < 0) {
        for (int i = 0; i < 4; i++)
            s_sprSig[n++] = in.top[kRegs[i]];
        if (s_npmBand > (kSprSig - 4) / 3)
            return -1;
        for (const Band* b = s_pmBand, *e = s_pmBand + s_npmBand; b < e; b++) {
            s_sprSig[n++] = b->line;
            s_sprSig[n++] = b->reg;
            s_sprSig[n++] = b->value;
        }
        if (n & 1)
            s_sprSig[n++] = 0;
    }
    const int highest = simple < 0 ? kPmRegs : kPresentSprites;
    for (int r = 0; r < highest; r++) {
        if (simple >= 0 && !(simple & (1 << r)))
            continue;
        int k = s_spr.n[r];
        if (n + 2 + 2 * k > kSprSig)
            return -1;
        s_sprSig[n++] = (uint8_t)k;
        s_sprSig[n++] = 0;
        typedef uint16_t __attribute__((may_alias)) Word;
        static_assert(sizeof(Seg) == sizeof(Word), "a PM segment is one word");
        const Word* from = (const Word*)s_spr.seg[r];
        Word* to = (Word*)(s_sprSig + n);
        for (int j = k; j; j--)
            *to++ = *from++;
        n += 2 * k;
    }
    return n;
}

}  // namespace

extern "C" {
alignas(4) uint8_t rt_pm_rows[kPresentPmPages][kPmRowBytes];
uint8_t rt_pm_pages;
int16_t rt_pm_pending = -1;
}
void presentPmMemory() { s_pmAll = true; }

namespace {
void showsFresh()
{
    if (s_showsStale) {
        s_nshows = 0;
        for (int i = 0; i < kPresentLines; i++) {
            const Line& L = s_line[i];
            if (L.mode == kInvalid || L.mode == 0)
                continue;           // no mode line's first slot, or blank
            ShowLine& w = s_shows[s_nshows++];
            w.ms = L.ms;
            w.at = (uint16_t)i;
            w.bytes = L.scroll ? kScrollBytes : kBytes[L.mode];
        }
        s_showsStale = false;
    }
}
}  // namespace

bool presentScreenShown(uint16_t addr)
{
    const PresentInput& c = presentCollecting();
    showsFresh();
    for (int i = 0; i < s_nshows; i++) {
        const ShowLine& L = s_shows[i];
        if ((addr & 0xF000) != (L.ms & 0xF000) || ((addr - L.ms) & 0x0FFF) >= L.bytes)
            continue;
        const RowSnap& r = s_snap[L.at];
        if (!(r.in == &c && r.frame == c.frame))
            return true;
    }
    return false;
}

void presentScreenStore(uint16_t addr, uint16_t pos)
{
    const PresentInput& c = presentCollecting();
    showsFresh();
    bool unkept = false;
    for (int i = 0; i < s_nshows; i++) {
        const ShowLine& L = s_shows[i];
        // the line shows the byte: its address in the line's bytes, with ANTIC's 4 KB wrap
        if ((addr & 0xF000) != (L.ms & 0xF000) || ((addr - L.ms) & 0x0FFF) >= L.bytes)
            continue;
        RowSnap& r = s_snap[L.at];
        if (r.in == &c && r.frame == c.frame)
            continue;               // kept already in this frame
        int s = L.at + kPresentFirst;
        if (keepPos(s, kDrawCycle) > pos) {
            unkept = true;          // not fetched yet: memory's bytes are its
            continue;
        }
        r.in = &c;
        r.frame = c.frame;
        r.ms = L.ms;
        r.bytes = L.bytes;
        fetch(L.ms, r.bytes, r.b);
        g_keepStats.rows++;
    }
    if (!unkept)
        keepDone(addr);
}

void presentPmWait()
{
    collectPmRows(true);
    s_pmFresh = true;
    if (!s_pmWaitRows.pages)
        return;
    uint8_t* snap = s_pmSnap + 0x300;
    const uint8_t* g = rt_guest + 0xA300;
    uint8_t* marks = rt_dirty + kPmGranules;
    for (int page = 0; page < kPresentPmPages; page++) {
        uint8_t pageBit = (uint8_t)(8u << page);
        if (!(s_pmWaitRows.pages & pageBit))
            continue;
        int first = page * 0x100;
        pmRows(s_pmWaitRows.row[page], [&](int row) {
            int k = first + row;
            uint8_t v = g[k];
            if (v != snap[k]) {
                snap[k] = v;
                marks[k >> 3] = 0xFF;
                pmMark(s_pmSnapRows.row[page], row);
                s_pmSnapRows.pages |= pageBit;
            }
        });
        for (int k = 0; k < kPmRowBytes / 4; k++)
            ((Long*)s_pmWaitRows.row[page])[k] = 0;
    }
    s_pmWaitRows.pages = 0;
}

namespace {

const uint8_t kPrior11 = 1, kPrior18 = 2;

// What buildSprites' lines between two bands of the registers they read place from: those
// registers' checks, the segments, and what the lines placed so far gives.
struct SpanCtx {
    uint16_t* blocks;           // the list's sprite blocks
    uint32_t* listBits;         // its lines with data (s_sprLines)
    const uint8_t* dirty;       // null to redraw every row
    uint16_t ph[4], mh[4];      // the players' and missiles' HSTART
    const uint16_t* mword[4];   // each missile's words by its two bits (kMissileWords)
    uint8_t pmode[4];           // 0 normal or quad-size width, 1 double-width (2, 3), 2 a stop
    uint8_t wide;               // the players whose pmode is 2, a bit each
    bool pl, mi;                // players on, missiles on
    bool draw, masked;          // this row needs words, any objects are under PRIOR $18
    uint8_t prior;              // PRIOR: kPrior11, kPrior18 (the objects recorded for the mask), 0 another
    uint16_t cur[kPresentSprites], first[kPresentSprites];      // each sprite's HSTART, its first
    uint8_t colours[kPresentSprites];   // each sprite's colours 1-3 shown, a bit each
    uint8_t count[kPresentSprites];
    uint8_t seg[kPmRegs];       // each HPOS and SIZE register's segment (s_spr) the values are of
    int nextSeg;                // the first line a register's next segment starts at
};

// c's segments and the objects' values from them at line s, a data line at or past nextSeg
__attribute__((noinline)) void spanSegments(SpanCtx& c, int s)
{
    c.nextSeg = kLast;
    for (int r = 0; r < kPmRegs; r++) {
        uint8_t k = c.seg[r];
        while (k + 1 < s_spr.n[r] && s_spr.seg[r][k + 1].from <= s)
            k++;
        c.seg[r] = k;
        if (k + 1 < s_spr.n[r] && s_spr.seg[r][k + 1].from < c.nextSeg)
            c.nextSeg = s_spr.seg[r][k + 1].from;
    }
    uint8_t sizem = s_spr.seg[12][c.seg[12]].value;
    c.wide = 0;
    for (int n = 0; n < 4; n++) {
        c.ph[n] = (uint16_t)(2 * s_spr.seg[n][c.seg[n]].value + kHstart);
        uint8_t size = s_spr.seg[8 + n][c.seg[8 + n]].value & 3;
        c.pmode[n] = (size == 0 || size == 2) ? 0 : (size == 1 && n >= 2) ? 1 : 2;
        if (c.pmode[n] == 2)
            c.wide = (uint8_t)(c.wide | 1 << n);
        c.mh[n] = (uint16_t)(2 * s_spr.seg[4 + n][c.seg[4 + n]].value + kHstart);
        c.mword[n] = kMissileWords.w[(sizem >> (2 * n)) & 3];
    }
}

// A word of an object at HSTART from, as the pixels of a window at HSTART to
inline uint16_t shiftTo(uint16_t w, int from, int to)
{
    int d = from - to;
    return d >= 16 || d <= -16 ? 0 : d >= 0 ? (uint16_t)(w >> d) : (uint16_t)(w << -d);
}

// A line's missiles beside a double-width player's right half (sprite 4 or 6, colour 3, the
// halves' bits): PRIOR $11 and $18 both show the fifth player, so every missile is COLPF3, colour
// 1 and 2 of sprites 4-7 (colourBytes). A missile whose own sprite holds a half (displaced, its
// HSTART dh and word dw by its sprite - 4) goes onto a free one of them, the furthest back first;
// none free is a stop. Then the objects in front of a half that GTIA puts behind it lose their
// bits under it: player 3 (sprite 3) under player 2's half (GTIA's player 2 over player 3), and
// the missiles on sprites 4 and 5 under player 3's half (the players over the missiles).
template <class Put>
__attribute__((noinline)) const char* placeBesideHalves(SpanCtx& c, uint16_t* rowWords,
                                                        uint8_t& used, uint8_t halves,
                                                        uint8_t displaced, const uint16_t* dh,
                                                        const uint16_t* dw, Put& put)
{
    static_assert((0x11 & 0x18 & 0x10) != 0, "the PRIORs shown have the fifth player");
    for (int n = 0; n < 4; n++) {
        if (!(displaced & 1 << n))
            continue;
        int t = 7;
        while (t >= 4 && (used & 1 << t))
            t--;
        if (t < 4)
            return "the presenter: no sprite for a missile beside a double-width player";
        put(t, (t & 1) ? 2 : 1, dh[n], dw[n]);
    }
    if (!c.draw)
        return 0;
    if ((halves & 0x10) && (used & 0x08)) {
        uint16_t* w = rowWords + 3 * kPresentSpriteWords;
        uint16_t s = shiftTo(rowWords[4 * kPresentSpriteWords], c.cur[4], c.cur[3]);
        w[0] = (uint16_t)(w[0] & ~s);
        w[1] = (uint16_t)(w[1] & ~s);
    }
    if (halves & 0x40) {
        uint16_t half = rowWords[6 * kPresentSpriteWords];
        for (int t = 4; t < 6; t++)
            if (used & ~halves & 1 << t) {
                uint16_t* w = rowWords + t * kPresentSpriteWords;
                uint16_t s = shiftTo(half, c.cur[6], c.cur[t]);
                w[0] = (uint16_t)(w[0] & ~s);
                w[1] = (uint16_t)(w[1] & ~s);
            }
    }
    return 0;
}

// Lines s to stop - 1 into c's sprite blocks: each line's PM bytes after a line with data (the
// line after one mostly has data too), the scan (pmScan) only past an empty line. A function of
// its own, its values in registers and c.
__attribute__((noinline)) const char* spanLines(SpanCtx& c, int s, int stop)
{
    const uint8_t* base = s_pmBase;
    const bool pl = c.pl, mi = c.mi;
    for (;;) {
        const uint8_t* pm = base + s;
        uint8_t g0 = 0, g1 = 0, g2 = 0, g3 = 0, m = 0;
        if (pl) {
            g0 = pm[0x400];
            g1 = pm[0x500];
            g2 = pm[0x600];
            g3 = pm[0x700];
        }
        if (mi)
            m = pm[0x300];
        if (!(g0 | g1 | g2 | g3 | m)) {
            if (++s >= stop)
                return 0;
            s = pmScan(s, stop, pl, mi);
            if (s == stop)
                return 0;
            continue;
        }
        if (!c.prior)
            return "the presenter: a PRIOR other than $11 or $18 with players or missiles on show";
        if (s >= c.nextSeg)
            spanSegments(c, s);
        // the objects on the line in order, players 0-3 (a double-width one's halves) and then
        // missiles 0-3: each onto its sprite's words, unless right of the display window. What
        // depends on the line alone is taken once: its words' offset, its bit in s_sprLines.
        int row = s - kPresentFirst;
        uint16_t* rowWords = c.blocks + 2 + 2 * row;
        uint32_t* rowBits = c.listBits + (row >> 5);
        uint32_t bit = kBit32[row & 31];
        c.draw = !c.dirty || pmMarked(c.dirty, s);
        uint8_t used = 0, halves = 0, displaced = 0;
        uint16_t dh[4], dw[4];      // a displaced missile's HSTART and word, by its sprite - 4
        const char* bad = 0;
        auto put = [&](int sp, int colour, uint16_t h, uint16_t word) {
            if (h >= kWindowStop || !word)
                return;
            uint8_t b1 = (uint8_t)(1 << sp);
            if (used & b1) {        // a missile on a player's half (the halves come first)
                int n = (sp - 4) & 3;   // sp is 4-7 here: only a half takes a sprite of them
                displaced = (uint8_t)(displaced | 1 << n);
                dh[n] = h;
                dw[n] = word;
                return;
            }
            used = (uint8_t)(used | b1);
            if (c.draw) {
                uint16_t* w = rowWords + sp * kPresentSpriteWords;
                w[0] = (colour & 1) ? word : 0;
                w[1] = (colour & 2) ? word : 0;
                rowBits[sp * 8] |= bit;
            }
            c.colours[sp] = (uint8_t)(c.colours[sp] | (1 << (colour - 1)));
            c.count[sp]++;
            if (c.prior == kPrior18) {
                c.masked = true;
                if (c.draw) {
                    MaskJob& q = s_mask[s_nmask++];
                    q.row = (uint8_t)row;
                    q.sp = (uint8_t)(sp | (sp < 4 || colour == 3 ? kMaskPlayer : 0));
                    q.h = h;
                }
            }
            uint16_t cu = c.cur[sp];
            if (cu != h) {
                if (cu == 0xFFFF)
                    c.first[sp] = h;
                else {
                    if (s_npos == kMaxPos) {
                        bad = "the presenter: more sprite moves in a frame than it holds";
                        return;
                    }
                    Pos& q = s_pos[s_npos++];
                    q.line = (uint8_t)s;
                    q.sprite = (uint8_t)sp;
                    q.hstart = h;
                }
                c.cur[sp] = h;
            }
        };
        // a stop for a player's width comes before any object of its line is placed
        if (c.wide && ((g0 && c.pmode[0] == 2) || (g1 && c.pmode[1] == 2) ||
                       (g2 && c.pmode[2] == 2) || (g3 && c.pmode[3] == 2)))
            return "the presenter: a double-width player 0 or 1, or a quad-width player";
        // a player's colour 1 or 2 (its sprite's pair: odd players colour 2)
        static const uint8_t kPlayerColour[4] = {1, 2, 1, 2};
        if (g0)
            put(0, kPlayerColour[0], c.ph[0], s_double[g0]);
        if (g1 && !bad)
            put(1, kPlayerColour[1], c.ph[1], s_double[g1]);
        if (g2 && !bad) {
            if (c.pmode[2] == 0)
                put(2, kPlayerColour[2], c.ph[2], s_double[g2]);
            else {
                put(2, kPlayerColour[2], c.ph[2], s_quad[g2 >> 4]);
                if (!bad) {
                    put(4, 3, (uint16_t)(c.ph[2] + 16), s_quad[g2 & 15]);
                    halves = (uint8_t)(halves | (used & 0x10));
                }
            }
        }
        if (g3 && !bad) {
            if (c.pmode[3] == 0)
                put(3, kPlayerColour[3], c.ph[3], s_double[g3]);
            else {
                put(3, kPlayerColour[3], c.ph[3], s_quad[g3 >> 4]);
                if (!bad) {
                    put(6, 3, (uint16_t)(c.ph[3] + 16), s_quad[g3 & 15]);
                    halves = (uint8_t)(halves | (used & 0x40));
                }
            }
        }
        if (m && !bad) {
            if (m & 0x03)
                put(4, 1, c.mh[0], c.mword[0][m & 3]);
            if ((m & 0x0C) && !bad)
                put(5, 2, c.mh[1], c.mword[1][(m >> 2) & 3]);
            if ((m & 0x30) && !bad)
                put(6, 1, c.mh[2], c.mword[2][(m >> 4) & 3]);
            if ((m & 0xC0) && !bad)
                put(7, 2, c.mh[3], c.mword[3][m >> 6]);
        }
        if (halves && !bad) {
            const char* why = placeBesideHalves(c, rowWords, used, halves, displaced, dh, dw, put);
            if (why)
                bad = why;
        }
        if (bad)
            return bad;
        if (++s >= stop)
            return 0;
    }
}

void clearSpriteRows(int list, const uint8_t* dirty)
{
    typedef uint32_t __attribute__((aligned(2), may_alias)) EvenLong;
    uint16_t* blocks = g_present.sprites[list];
    if (dirty) {
        pmRows(dirty, [&](int line) {
            int row = line - kPresentFirst;
            if (row < 0 || row >= kPresentLines)
                return;
            uint32_t bit = kBit32[row & 31];
            for (int sp = 0; sp < kPresentSprites; sp++) {
                uint32_t& rows = s_sprLines[list][sp][row >> 5];
                if (rows & bit) {
                    rows &= ~bit;
                    uint16_t* w = blocks + sp * kPresentSpriteWords + 2 + 2 * row;
                    *(EvenLong*)w = 0;
                }
            }
        });
        return;
    }
    for (int sp = 0; sp < kPresentSprites; sp++) {
        uint16_t* blk = blocks + sp * kPresentSpriteWords + 2;
        uint32_t* bits = s_sprLines[list][sp];
        for (int k = 0; k < 8; k++) {
            uint32_t b = bits[k];
            if (!b)
                continue;
            bits[k] = 0;
            // the lines with data, a byte of the mask at a time (an empty byte skipped whole)
            uint16_t* row = blk + 2 * 32 * k;
            for (; b; b >>= 8, row += 16) {
                for (uint32_t offsets = kPmRowOffsets.packed[(uint8_t)b]; offsets; offsets >>= 4) {
                    int j = (int)(offsets & 15) - 1;
                    *(EvenLong*)(row + 2 * j) = 0;
                }
            }
        }
    }
}

const char* drawSpriteSpans(int list, const uint8_t* dirty, SprKeep& keep, uint16_t* first)
{
    const PresentInput& in = *s_in;
    uint16_t* blocks = g_present.sprites[list];
    clearSpriteRows(list, dirty);
    s_npos = 0;
    s_nmask = 0;
    s_care = (1u << kPresentPfColours) - 1;
    g_presentStats.spriteLines = 0;
    SpanCtx c;
    c.blocks = blocks;
    c.listBits = s_sprLines[list][0];
    c.dirty = dirty;
    c.masked = false;
    for (int sp = 0; sp < kPresentSprites; sp++) {
        c.cur[sp] = c.first[sp] = 0xFFFF;
        c.colours[sp] = c.count[sp] = 0;
    }
    // From one band of the registers the lines read to the next (the objects' enables and
    // checks again there), spanLines places the lines; the segments and the objects' values from
    // them are taken at a data line where one starts (spanSegments, the first data line's too).
    // Each loud stop is the one the line would meet, at the same line.
    for (int r = 0; r < kPmRegs; r++)
        c.seg[r] = 0;
    c.nextSeg = 0;
    // The lines read DMACTL, GRACTL, PMBASE and PRIOR of the registers by line (s_pmBand).
    uint8_t dmactl = in.top[kDmactl], gractl = in.top[kGractl], pmbase = in.top[kPmbase];
    uint8_t prior = in.top[kPrior];
    const Band* bp = s_pmBand;
    const Band* bend = s_pmBand + s_npmBand;
    bool regsNew = true;
    for (int s = kPresentFirst; s < kLast; ) {
        for (; bp < bend && bp->line <= s; ) {
            regsNew = true;
            uint8_t r = bp->reg, v = bp->value;
            if (r == kDmactl)
                dmactl = v;
            else if (r == kGractl)
                gractl = v;
            else if (r == kPmbase)
                pmbase = v;
            else
                prior = v;
            bp++;
        }
        if (regsNew) {
            regsNew = false;
            c.pl = (dmactl & 0x08) && (gractl & 0x02);
            c.mi = (dmactl & 0x04) && (gractl & 0x01);
            if (c.pl || c.mi) {
                if (!(dmactl & 0x10))
                    return "the presenter: double-line players and missiles (DMACTL bit 4)";
                if ((pmbase & 0xF8) != 0xA0)
                    return "the presenter: a PMBASE other than $A0, whose memory the translator does not mark";
            }
            uint8_t p = prior & 0x3F;
            c.prior = p == 0x11 ? kPrior11 : p == 0x18 ? kPrior18 : 0;
        }
        int stop = bp < bend && bp->line < kLast ? bp->line : kLast;
        if (c.pl || c.mi) {
            const char* why = spanLines(c, s, stop);
            if (why)
                return why;
        }
        s = stop;
    }
    for (int sp = 0; sp < kPresentSprites; sp++) {
        first[sp] = c.first[sp];
        keep.count[sp] = c.count[sp];
        for (int col = 0; col < 3; col++)
            if (c.colours[sp] & (1 << col))
                s_care = (uint16_t)(s_care | kSpriteCare[sp][col]);
    }
    keep.masked = c.masked;
    s_maskList = s_nmask ? list : -1;
    return 0;
}

// The PM group map skips empty groups. Clip the first and last groups to this segment,
// and on the missile page test just this object's bits.
bool spriteRowsOccupied(int sp, int from, int to)
{
    int page = sp < 4 ? sp + 1 : 0;
    const uint8_t* pm = s_pmBase + 0x300 + 0x100 * page;
    uint8_t mask = sp < 4 ? 0xFF : (uint8_t)(3u << (2 * (sp - 4)));
    uint32_t groups = s_pmGroups[page];
    int end = (to + 7) >> 3;
    for (int group = from >> 3; group < end; group++) {
        group = firstMarkedRow(&groups, group, end);
        if (group == end)
            break;
        int first = group * 8, last = first + 8;
        for (int row = from > first ? from : first; row < last && row < to; row++)
            if (pm[row] & mask)
                return true;
    }
    return false;
}

// Normal-width players and unmasked missiles have a fixed sprite and colour on each
// occupied row. Empty rows do not constrain width or visibility.
int simpleSpriteKey(const PresentInput& in)
{
    uint8_t dma = in.top[kDmactl], ctl = in.top[kGractl];
    if (s_npmBand || (in.top[kPrior] & 0x3F) != 0x11 || !(dma & 0x10) ||
        (in.top[kPmbase] & 0xF8) != 0xA0)
        return -1;
    int active = ((dma & 8) && (ctl & 2) ? 0x0F : 0) | ((dma & 4) && (ctl & 1) ? 0xF0 : 0);
    if ((active & 0xF0) && s_spr.n[12] != 1)
        return -1;
    for (int sp = 0; sp < kPresentSprites; sp++) {
        if (!(active & (1 << sp)))
            continue;
        if (sp < 4) {
            const Seg* size = s_spr.seg[8 + sp];
            int n = s_spr.n[8 + sp];
            for (int k = 0; k < n; k++)
                if ((size[k].value & 1) &&
                    spriteRowsOccupied(sp, size[k].from, k + 1 < n ? size[k + 1].from : kLast))
                    return -1;
        }
        const Seg* hp = s_spr.seg[sp];
        bool visible = 2 * hp[0].value + kHstart < kWindowStop;
        int n = s_spr.n[sp];
        int k = 1;
        while (k < n && (2 * hp[k].value + kHstart < kWindowStop) == visible)
            k++;
        if (k < n) {
            bool occupied = false;
            for (int j = 0; j < n; j++) {
                if (!spriteRowsOccupied(sp, hp[j].from, j + 1 < n ? hp[j + 1].from : kLast))
                    continue;
                bool shown = 2 * hp[j].value + kHstart < kWindowStop;
                if (occupied && visible != shown)
                    return -1;
                visible = shown;
                occupied = true;
            }
        }
        if (!visible)
            active &= ~(1 << sp);
    }
    return active | (s_spr.seg[12][0].value << 8);
}

// The first position and the moves needed on occupied rows, in order for one sprite.
template <class Use>
bool spritePositions(int list, int sp, Use use)
{
    const Seg* hp = s_spr.seg[sp];
    int n = s_spr.n[sp];
    if (n == 1)
        return use(kPresentFirst, (uint16_t)(2 * hp[0].value + kHstart));
    uint16_t last = 0xFFFF;
    for (int k = 0; k < n; k++) {
        uint16_t h = (uint16_t)(2 * hp[k].value + kHstart);
        if (h == last)
            continue;
        int end = k + 1 < n ? hp[k + 1].from - kPresentFirst : kPresentLines;
        int row = firstMarkedRow(s_sprLines[list][sp], hp[k].from - kPresentFirst, end);
        if (row == end)
            continue;
        if (!use(row + kPresentFirst, h))
            return false;
        last = h;
    }
    return true;
}

bool positionInWindow(uint16_t h)
{
    return h + 16 > kWindowStart && h < kWindowStop;
}

bool spriteInWindow(int sp)
{
    const Seg* hp = s_spr.seg[sp];
    int n = s_spr.n[sp];
    for (int k = 0; k < n; k++)
        if (positionInWindow((uint16_t)(2 * hp[k].value + kHstart)) &&
            spriteRowsOccupied(sp, hp[k].from, k + 1 < n ? hp[k + 1].from : kLast))
            return true;
    return false;
}

// A PM-only frame can leave the last complete list on show. In the simple layout every
// object owns its words. A wholly clipped object can change without affecting another.
__attribute__((noinline)) bool spritesUnchanged(int list, int key)
{
    const SprKeep& keep = s_sprKeep[list];
    if (!keep.valid || keep.simple < 0)
        return false;
    const PmRows& dirty = s_pmObjectRows[list];
    for (int sp = 0; sp < kPresentSprites; sp++) {
        int bit = 1 << sp;
        if (!(keep.inWindow & bit)) {
            if ((key & bit) && spriteInWindow(sp))
                return false;
            continue;
        }
        if (!(key & bit))
            return false;
        bool player = sp < 4;
        int shift = 2 * (sp & 3), page = player ? sp + 1 : 0;
        int size = (key >> (8 + shift)) & 3, was = (keep.simple >> (8 + shift)) & 3;
        // SIZEM codes 0 and 2 expand the same pixels.
        if (!player && size != was && (size | was) != 2)
            return false;
        if (dirty.pages & (8u << page)) {
            const uint16_t* expand = player ? s_double : kMissileWords.w[size];
            const uint8_t* pm = s_pmBase + 0x300 + 0x100 * page;
            const uint16_t* words = g_present.sprites[list] + sp * kPresentSpriteWords + 2 + (sp & 1);
            bool same = true;
            pmRows(dirty.row[page], [&](int line) {
                int row = line - kPresentFirst;
                if (same && row >= 0 && row < kPresentLines) {
                    uint8_t value = player ? pm[line] : (pm[line] >> shift) & 3;
                    same = words[2 * row] == expand[value];
                }
            });
            if (!same)
                return false;
        }
        const Pos* move = keep.pos;
        const Pos* end = move + keep.npos;
        bool first = true;
        if (!spritePositions(list, sp, [&](int line, uint16_t h) {
                if (first) {
                    first = false;
                    return keep.first[sp] == h;
                }
                while (move != end && move->sprite != sp)
                    move++;
                if (move == end || move->line != line || move->hstart != h)
                    return false;
                move++;
                return true;
            }))
            return false;
        while (move != end && move->sprite != sp)
            move++;
        if (first || move != end)
            return false;
    }
    return true;
}

template <class Expand>
bool patchSpriteObject(int list, int sp, const uint8_t* dirty, uint8_t& count, Expand expand)
{
    uint16_t* words = g_present.sprites[list] + sp * kPresentSpriteWords + 2 + (sp & 1);
    uint32_t* rows = s_sprLines[list][sp];
    const bool occupied = count != 0;
    bool rowsChanged = false;
    pmRows(dirty, [&](int line) {
        int row = line - kPresentFirst;
        if (row < 0 || row >= kPresentLines)
            return;
        uint16_t word = expand(line);
        uint16_t& old = words[2 * row];
        if (word == old)
            return;
        bool was = old != 0;
        old = word;
        if (word && was)
            return;
        rowsChanged = true;
        uint32_t bit = kBit32[row & 31];
        uint32_t& occupancy = rows[row >> 5];
        if (word) {
            occupancy |= bit;
            count++;
        } else {
            occupancy &= ~bit;
            count--;
        }
    });
    return s_spr.n[sp] == 1 ? occupied != (count != 0) : rowsChanged;
}

__attribute__((noinline)) bool patchSpriteRows(int list, int key, SprKeep& keep)
{
    const PmRows& dirty = s_pmObjectRows[list];
    bool placementChanged = false;
    for (int sp = 0; sp < 4; sp++) {
        if ((key & (1 << sp)) && (dirty.pages & (16u << sp))) {
            const uint8_t* pm = s_pmBase + 0x400 + 0x100 * sp;
            placementChanged |= patchSpriteObject(list, sp, dirty.row[sp + 1], keep.count[sp],
                                                   [&](int line) { return s_double[pm[line]]; });
        }
        int missile = sp + 4;
        if ((key & (1 << missile)) && (dirty.pages & 8)) {
            int shift = 2 * sp;
            const uint8_t* pm = s_pmBase + 0x300;
            const uint16_t* words = kMissileWords.w[(key >> (8 + shift)) & 3];
            placementChanged |= patchSpriteObject(list, missile, dirty.row[0], keep.count[missile],
                                                   [&](int line) { return words[(pm[line] >> shift) & 3]; });
        }
    }
    return placementChanged;
}

const char* placeSimpleSprites(int list, const SprKeep& keep, uint16_t* first)
{
    s_npos = 0;
    s_care = (1u << kPresentPfColours) - 1;
    for (int sp = 0; sp < kPresentSprites; sp++) {
        first[sp] = 0xFFFF;
        if (!keep.count[sp])
            continue;
        s_care = (uint16_t)(s_care | kSpriteCare[sp][sp & 1]);
        if (!spritePositions(list, sp, [&](int line, uint16_t h) {
            if (first[sp] == 0xFFFF)
                first[sp] = h;
            else {
                if (s_npos == kMaxPos)
                    return false;
                int j = s_npos++;
                while (j && s_pos[j - 1].line > line) {
                    s_pos[j] = s_pos[j - 1];
                    j--;
                }
                s_pos[j] = {(uint8_t)line, (uint8_t)sp, h};
            }
            return true;
        }))
            return "the presenter: more sprite moves in a frame than it holds";
    }
    return 0;
}

const char* prepareSprites(int& key)
{
    const PresentInput& in = *s_in;
    splitBands();
    const char* why = pmSegments(in, s_hpBand, s_nhpBand, s_spr);
    if (!why)
        key = simpleSpriteKey(in);
    return why;
}

void useSpritePlacement(const SprKeep& keep)
{
    for (int k = 0; k < keep.npos; k++)
        s_pos[k] = keep.pos[k];
    s_npos = keep.npos;
    s_care = keep.care;
}

// A list owns its sprite words and the Copper MOVEs that supply its positions.
const char* buildSprites(int list, int key)
{
    const PresentInput& in = *s_in;
    const char* why;
    SprKeep& keep = s_sprKeep[list];
    int nsig = sprSig(in, key);
    const uint8_t* dirty = s_pmListRows[list];
    bool same = keep.valid && keep.simple == key && nsig == keep.nsig;
    int longs = nsig > 0 ? nsig / 4 : 0;
    const Long* sig = (const Long*)s_sprSig;
    Long* was = (Long*)keep.sig;
    for (int k = 0; same && k < longs; k++)
        same = sig[k] == was[k];
    for (int k = 4 * longs; same && k < nsig; k++)
        same = s_sprSig[k] == keep.sig[k];
    // A masked buffer can keep its untouched rows only while the planes still match them.
    bool maskSame = !keep.masked || (keep.planeGen == s_planeGen && s_npend == 0);
    if (same && maskSame) {
        Long marked = 0;
        for (int k = 0; k < kPmRowBytes / 4; k++)
            marked |= ((const Long*)dirty)[k];
        if (!marked) {
            useSpritePlacement(keep);
            g_presentStats.spriteLines = keep.lines;
            g_presentStats.positions = s_npos;
            g_presentStats.spritesKept++;
            s_maskList = -1;
            return 0;
        }
    }
    uint16_t first[kPresentSprites];
    bool placementSame = false;
    if (keep.valid && key >= 0 && keep.simple == key) {
        bool moved = patchSpriteRows(list, key, keep);
        placementSame = same && !moved;
        why = 0;
        if (placementSame)
            useSpritePlacement(keep);
        else
            why = placeSimpleSprites(list, keep, first);
    } else
        why = drawSpriteSpans(list, same && maskSame ? dirty : 0, keep, first);
    keep.valid = false;
    if (why)
        return why;
    if (s_nmask && s_maskList >= 0)
        keep.planeGen = 0;

    uint16_t nlines = 0;
    for (int sp = 0; sp < kPresentSprites; sp++)
        nlines = (uint16_t)(nlines + keep.count[sp]);
    g_presentStats.spriteLines = nlines;
    g_presentStats.positions = s_npos;
    if (!placementSame) {
        const uint16_t vstop = g_presentTop + kPresentLines;
        for (int sp = 0; sp < kPresentSprites; sp++) {
            uint16_t h = first[sp] == 0xFFFF ? 0 : first[sp];
            uint16_t* blk = g_present.sprites[list] + sp * kPresentSpriteWords;
            uint16_t pos = (uint16_t)((g_presentTop << 8) | ((h >> 1) & 0xFF));
            uint16_t ctl = (uint16_t)(((vstop & 0xFF) << 8) | ((g_presentTop >> 8) << 2) |
                                      ((vstop >> 8) << 1) | (h & 1));
            if (blk[0] != pos)
                blk[0] = pos;
            if (blk[1] != ctl)
                blk[1] = ctl;
        }
    }
    if (nsig >= 0) {
        if (!same) {
            for (int k = 0; k < longs; k++)
                was[k] = sig[k];
            for (int k = 4 * longs; k < nsig; k++)
                keep.sig[k] = s_sprSig[k];
            keep.nsig = (uint16_t)nsig;
        }
        if (!placementSame) {
            keep.inWindow = 0;
            for (int sp = 0; sp < kPresentSprites; sp++) {
                keep.first[sp] = first[sp];
                if (positionInWindow(first[sp]))
                    keep.inWindow |= (uint8_t)(1u << sp);
            }
            for (int k = 0; k < s_npos; k++) {
                keep.pos[k] = s_pos[k];
                if (positionInWindow(s_pos[k].hstart))
                    keep.inWindow |= (uint8_t)(1u << s_pos[k].sprite);
            }
            keep.npos = s_npos;
            keep.care = s_care;
        }
        keep.lines = nlines;
        keep.simple = key;
        keep.valid = true;
        for (int k = 0; k < kPmRowBytes / 4; k++)
            ((Long*)s_pmListRows[list])[k] = 0;
        PmRows& dirtyObjects = s_pmObjectRows[list];
        for (int page = 0; page < kPresentPmPages; page++)
            if (dirtyObjects.pages & (8u << page))
                for (int k = 0; k < kPmRowBytes / 4; k++)
                    ((Long*)dirtyObjects.row[page])[k] = 0;
        dirtyObjects.pages = 0;
    }
    return 0;
}

// Pixels i0 to i0 + 15 of a slot's line (0 the window's first, MSB first) that the playfield
// shows as PF0 or PF1 (colour index 1 or 2: plane 0 or plane 1 alone), none outside the line.
inline uint16_t pf01(const uint8_t* p0, int i0)
{
    int at = i0 + 128;              // a non-negative shift and byte
    int b = (at >> 3) - 16, sh = at & 7;
    uint32_t v = 0;
    for (int k = 0; k < 3; k++, b++) {
        v <<= 8;
        if (b >= 0 && b < kPresentBytes) {
            const uint8_t* p = p0 + b;
            v |= (uint8_t)((p[0] ^ p[kPresentPlane]) & ~p[2 * kPresentPlane]);
        }
    }
    return (uint16_t)(v << sh >> 8);
}

// The objects of list s_maskList's sprites that PRIOR $18 shows the playfield over (s_mask),
// against the planes as the frame's conversions left them; its sprites then hold while the
// planes do (SprKeep.planeGen).
void maskSprites()
{
    int list = s_maskList;
    s_maskList = -1;
    if (list < 0)
        return;
    uint16_t* blocks = g_present.sprites[list];
    const MaskJob* j = s_mask;
    const MaskJob* end = s_mask + s_nmask;
    while (j < end) {
        uint8_t row = j->row;
        const MaskJob* e = j;
        while (e < end && e->row == row)
            e++;
        const uint8_t* line = g_present.planes + row * kPresentBytes;
        int delay = s_delay[row] & 15;          // BPLCON1's delay of the planes, in pixels
        uint16_t* rowWords = blocks + 2 + 2 * row;
        // the line's players' bits, before any is cleared: what covers a missile
        uint16_t pw[kPresentSprites], ph[kPresentSprites];
        int np = 0;
        for (const MaskJob* k = j; k < e; k++)
            if (k->sp & kMaskPlayer) {
                const uint16_t* w = rowWords + (k->sp & 7) * kPresentSpriteWords;
                pw[np] = (uint16_t)(w[0] | w[1]);
                ph[np++] = k->h;
            }
        for (const MaskJob* k = j; k < e; k++) {
            uint16_t f = pf01(line, k->h - 0x80 - delay);
            if (!f)
                continue;
            if (!(k->sp & kMaskPlayer)) {
                uint16_t p = 0;
                for (int i = 0; i < np; i++)
                    p = (uint16_t)(p | shiftTo(pw[i], ph[i], k->h));
                f &= p;
            }
            uint16_t* w = rowWords + (k->sp & 7) * kPresentSpriteWords;
            w[0] = (uint16_t)(w[0] & ~f);
            w[1] = (uint16_t)(w[1] & ~f);
        }
        j = e;
    }
    s_sprKeep[list].planeGen = s_planeGen;
}

// ---- the copper list ----------------------------------------------------------------------
// Room is checked before each line's instructions: a WAIT (two at line 255), BPLCON1, the sprite
// moves, the DLI request, and the colours.
const int kLineWords = 4 + 12 + 2 + 2 * kPresentSprites + 2 + 2 * kPresentColours;
uint16_t* s_cop;
uint16_t* s_copEnd;
int s_copLine;          // the Amiga line the last WAIT waited for, -1 before any
int s_moves;            // the MOVEs since that WAIT

#define MOVE(reg, v) (*s_cop++ = (uint16_t)(reg), *s_cop++ = (uint16_t)(v), s_moves++)

// The source of a colour byte is a top register or a band value. Mode 2 merges the low
// nibble of one with the high nibble of another. The slot is the MOVE's data word.
struct ColourSlot {
    int16_t offset, lo, hi;
    uint16_t colour;
};
struct ColourLine {
    uint16_t end, line;                    // one past this line's slots, and its scanline
};
static_assert(sizeof(PresentInput) < 32768 && 2 * kPresentCopperWords < 32768,
              "Copper template slots and sources use signed word indexes");
const int kColourSlots = 512;
struct CopperTemplate {
    ColourSlot colour[kColourSlots];
    ColourLine colourLine[kPresentLines + 1]; // top and at most one group per display line
    uint16_t pos[kMaxPos];
    uint16_t delay[kPresentLines];
    uint16_t ownPlane[kPresentLines];       // first data word of each list-owned pointer group
    uint16_t positions[kMaxPos];
    uint16_t bands[kMaxBands + kPresentColWrites];
    uint16_t sources[kMaxBands + kPresentColWrites];
    uint32_t splitSerial;
    uint8_t delays[kPresentLines], dlis[kPresentLines];
    uint16_t ncolour, ncolourLine, nband, care, top, ownGen, moves;
    uint16_t sprites;                       // the eight pairs of sprite pointer MOVEs
    uint8_t npos, ndelay, ndli, nownPlane;
    bool irq, on, fifth, valid;
};
CopperTemplate s_template;
bool s_recordTemplate;
uint16_t* s_copBase;

#ifndef COPPER_TEMPLATE_OFF
bool s_templateReady[kPresentLists];
uint8_t s_paletteCurrent;              // lists with the last built palette and template

inline uint8_t colourSource(int16_t source);

uint16_t colourBandKey(uint16_t k)
{
    const Band& b = s_colBand[k];
    int fifth = b.reg == kPrior ? (colourSource(s_colSource[k]) & 0x10) << 3 : 0;
    return (uint16_t)(b.line << 8 | b.reg | fifth);
}

uint16_t positionKey(const Pos& p) { return (uint16_t)(p.line << 8 | p.sprite); }
#endif

uint16_t spritePosition(const Pos& p)
{
    return (uint16_t)(g_presentTop << 8 | ((p.hstart >> 1) & 0xFF));
}

void countMoves()
{
    if (s_copLine >= g_presentTop && s_moves > g_presentStats.lineMoves)
        g_presentStats.lineMoves = (uint16_t)s_moves;
}

// WAIT for the start of Atari scanline s (Amiga line g_presentTop + s - 8)
void waitLine(int s)
{
    int v = g_presentTop + s - kPresentFirst;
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

// the colour indexes' bytes (the full emitter, including its change suppression)
constexpr void colourBytes(const uint8_t* regs, uint8_t* c)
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

struct ColourSources {
    uint8_t reg[2][kPresentColours];
    uint16_t copper[kPresentColours];
    constexpr ColourSources() : reg{}, copper{} {
        // Tag each GTIA register with its index in the source array. All tags fit in
        // the low nibble, so mode 2 selects its luminance register here.
        static_assert(kColourRegs <= 16, "colour source tags fit in a nibble");
        uint8_t tags[0x50] = {};
        for (uint8_t i = 0; i < kColourRegs; i++)
            tags[kColpm0 + i] = i;
        tags[kPrior] = 0;
        colourBytes(tags, reg[0]);
        tags[kPrior] = 0x10;
        colourBytes(tags, reg[1]);
        for (int i = 0; i < kPresentColours; i++)
            copper[i] = (uint16_t)(kColor00 + 2 * kColourReg[i]);
    }
};
constexpr ColourSources kColourSources{};

// Each of COLPM0 to PRIOR's colour indexes (bit i for index i): those whose bytes colourBytes
// changes when the register's every bit flips, the other registers distinct, under PRIOR's
// fifth player and without. A colour byte selects and mixes bits, so these are all it reads.
struct RegColours {
    uint16_t m[kColourRegs];
    constexpr RegColours() : m()
    {
        for (int f = 0; f < 2; f++)
            for (int r = 0; r < kColourRegs; r++) {
                uint8_t a[0x50] = {}, b[0x50] = {};
                uint8_t ca[kPresentColours] = {}, cb[kPresentColours] = {};
                for (int k = 0; k < kColourRegs; k++)
                    a[kColpm0 + k] = (uint8_t)(17 * k + 1);
                a[kPrior] = f ? 0x10 : 0;
                for (int k = 0; k < 0x50; k++)
                    b[k] = a[k];
                b[kColpm0 + r] = (uint8_t)~a[kColpm0 + r];
                colourBytes(a, ca);
                colourBytes(b, cb);
                for (int i = 0; i < kPresentColours; i++)
                    if (ca[i] != cb[i])
                        m[r] = (uint16_t)(m[r] | 1u << i);
            }
    }
};
constexpr RegColours kRegColours{};
static_assert(kRegColours.m[kColpf0 + 1 - kColpm0] == (1u << 2 | 1u << 5),
              "COLPF1 gives colours 2 and 5 (mode 2's)");

alignas(4) uint8_t s_col[kPresentColours];     // copied as longs into the change record
PresentChange* s_nextChange;

void clearChanges()
{
    g_presentStats.changes = 0;
    s_nextChange = g_presentChanges;
}

void recordChange(int line)
{
    if (s_nextChange < g_presentChanges + kPresentMaxChanges) {
        PresentChange& ch = *s_nextChange++;
        ch.line = (uint8_t)line;
        static_assert(kPresentColours == 4 * sizeof(Long), "the colours are four longs");
        Long* d = (Long*)ch.colour;
        const Long* c = (const Long*)s_col;
        d[0] = c[0];
        d[1] = c[1];
        d[2] = c[2];
        d[3] = c[3];
    }
    g_presentStats.changes++;
}

inline uint8_t colourSource(int16_t source)
{
    return ((const uint8_t*)s_in)[source];
}

__attribute__((always_inline)) inline uint8_t slotColour(const ColourSlot& slot)
{
    uint8_t lo = colourSource(slot.lo);
    return slot.hi ? (uint8_t)((lo & 15) | (colourSource(slot.hi) & 0xF0)) : lo;
}

// Reserve every MOVE the source registers can change, even if this frame has equal colours.
// Overwritten writes on the same line give one source, the last write in the frame's order.
void templateColours(int line, const uint16_t* source, bool fifth, uint16_t care)
{
    if (!care)
        return;
    bool changed = line == 0;
    if (line)
        waitLine(line);
    const uint8_t* reg = kColourSources.reg[fifth];
    ColourSlot* next = s_template.colour + s_template.ncolour;
    const ColourSlot* end = s_template.colour + kColourSlots;
    for (int base = 0; care; base += 8, care >>= 8) {
        for (uint32_t offsets = kPmRowOffsets.packed[(uint8_t)care]; offsets; offsets >>= 4) {
            uint16_t i = (uint16_t)(base + (int)(offsets & 15) - 1);
            uint16_t lo = source[reg[i]];
            uint16_t hi = i == 5 ? source[kColpf0 + 2 - kColpm0] : 0;
            ColourSlot slot = {(int16_t)(2 * (s_cop - s_copBase + 1)), (int16_t)lo, (int16_t)hi, i};
            if (next < end)
                *next++ = slot;
            else
                s_template.valid = false;
            uint8_t value = slotColour(slot);
            MOVE(kColourSources.copper[i], kAtariPalette[value]);
            if (s_col[i] != value) {
                s_col[i] = value;
                changed = true;
            }
        }
    }
    uint16_t scanline = (uint16_t)(line ? line : kPresentFirst);
    s_template.ncolour = (uint16_t)(next - s_template.colour);
    s_template.colourLine[s_template.ncolourLine++] = {s_template.ncolour, scanline};
    if (changed)
        recordChange(scanline);
}

// the top's colours: every one, at the display's first WAIT
void setAllColours(int line, const uint8_t* regs)
{
    colourBytes(regs, s_col);
    for (int i = 0; i < kPresentColours; i++)
        MOVE(kColor00 + 2 * kColourReg[i], kAtariPalette[s_col[i]]);
    recordChange(line);
}

// a band line's colours: in one pass, each colour s_care names that its changed registers'
// colours (`changed`, kRegColours') name and that changed, after the line's WAIT before the
// first; the others are s_col's still (a call: inline, it leaves emitCopper's loop out of
// registers)
__attribute__((noinline)) void setColours(int line, const uint8_t* regs, uint16_t changed)
{
    uint8_t c[kPresentColours];
    colourBytes(regs, c);
    static_assert(kPresentColours == 16, "a care bit a colour");
    const uint8_t* now = c;
    uint8_t* was = s_col;
    const uint8_t* reg = kColourReg;
    bool moved = false;
    for (uint16_t care = (uint16_t)(s_care & changed); care;
         care = (uint16_t)(care >> 1), now++, was++, reg++) {
        if (!(care & 1) || *now == *was)
            continue;
        if (!moved)
            waitLine(line);
        moved = true;
        MOVE(kColor00 + 2 * *reg, kAtariPalette[*now]);
        *was = *now;
    }
    if (moved)
        recordChange(line);
}

// The planes' pointers: the list's (s_ptList) at its top and at the lines where the HSCROL
// slots begin and end (s_switchAt), and their high words as the list sets them.
int s_ptList;
uint16_t s_ptHigh[3];
uint8_t s_switchAt[kPresentLines];
uint8_t s_nswitch = 0;

// Plane p's row of slot `slot` as list s_ptList shows it: its own planes' on an HSCROL slot,
// else the converted planes'.
inline uint32_t planeAt(int slot, int p)
{
    return s_own[slot]
               ? g_present.listPlanesChip[s_ptList] + (uint32_t)p * g_present.ownLines * kPresentBytes +
                     (uint32_t)(s_own[slot] - 1) * kPresentBytes
               : g_present.planesChip + (uint32_t)p * kPresentPlane + (uint32_t)slot * kPresentBytes;
}

inline void emitPlanePointers(int slot, bool first)
{
    if (s_recordTemplate && s_own[slot]) {
        static_assert(kPresentLines <= 255, "at most one plane pointer group per line");
        s_template.ownPlane[s_template.nownPlane++] = (uint16_t)(s_cop - s_copBase + 1);
    }
    for (int p = 0; p < 3; p++) {
        uint32_t a = planeAt(slot, p);
        if (first || s_recordTemplate || (uint16_t)(a >> 16) != s_ptHigh[p]) {
            MOVE(kBpl1pth + 4 * p, a >> 16);
            s_ptHigh[p] = (uint16_t)(a >> 16);
        }
        MOVE(kBpl1pth + 4 * p + 2, a);
    }
}

// The copper list: the display's set-up, the sprites' pointers, the top's colours, and down the
// display, at each line in order: the planes' pointers where the HSCROL slots begin and end,
// BPLCON1 where it changes, the sprites' moves from it, the
// colours of the bands from it, and at a DLI's scanline the copper interrupt.
const char* emitCopper(int list, bool on)
{
    const PresentInput& in = *s_in;
    // the DLIs' scanlines this list makes, for their evaluation while the copper runs it (T17)
    for (uint8_t k = 0; k < s_sigReq && k < kPresentMaxDli; k++)
        s_listDli[list][k] = s_dliAt[k];
    s_listDlis[list] = s_sigReq;
    s_cop = g_present.copper[list];
    s_copBase = s_cop;
    s_copEnd = s_cop + kPresentCopperWords - 2;
    s_copLine = -1;
    s_moves = 0;
    clearChanges();
    g_presentStats.lineMoves = 0;
    MOVE(kDiwstrt, (g_presentTop << 8) | 0x81);
    MOVE(kDiwstop, ((g_presentTop + kPresentLines) & 0xFF) << 8 | (kWindowStop & 0xFF));
    MOVE(kDdfstrt, 0x0038);
    MOVE(kDdfstop, 0x00D8);
    // ECSENA, and BPLCON3's BRDRBLNK (PF2OF at its reset value): on ECS and AGA the border is
    // black; the A500's OCS ignores both, and its border is COLOR00
    MOVE(kBplcon0, on ? 0x3201 : 0x0201);
    MOVE(kBplcon1, 0);
    MOVE(kBplcon2, 0x0024);             // every sprite in front of the playfield
    MOVE(kBplcon3, 0x0C20);
    MOVE(kBpl1mod, 0);
    MOVE(kBpl2mod, 0);
    s_ptList = list;
    s_template.nownPlane = 0;
    emitPlanePointers(0, true);
    if (s_recordTemplate)
        s_template.sprites = (uint16_t)(s_cop - s_copBase + 1);
    for (int sp = 0; sp < kPresentSprites; sp++) {
        uint32_t a = g_present.spritesChip[list] + (uint32_t)(sp * kPresentSpriteWords * 2);
        MOVE(kSpr0pth + 4 * sp, a >> 16);
        MOVE(kSpr0pth + 4 * sp + 2, a);
    }
    uint16_t source[kColourRegs];
    if (s_recordTemplate) {
        for (int i = 0; i < kColourRegs; i++)
            source[i] = (uint16_t)(kColpm0 + i);
        s_template.ncolour = s_template.ncolourLine = 0;
        templateColours(0, source, in.top[kPrior] & 0x10, 0xFFFF);
    } else
        setAllColours(kPresentFirst, in.top);
    MOVE(kColor00 + 2 * 6, 0);
    MOVE(kColor00 + 2 * 7, 0);
    uint8_t regs[0x50];
    copy50(regs, in.top);
    // buildSprites split the bands: it runs before every emitCopper
    const Band* cb = s_colBand;
    const Band* ce = s_colBand + s_ncolBand;
    uint16_t cbIndex = 0;
    // Each kind's next line: a delay change, a sprite's move, a colour change, a DLI. Each pass
    // takes the lowest and what is due there (at least one thing, so the passes end).
    uint8_t req = 0, j = 0, dk = 0, sk = 0;
    int nr = s_nswitch ? s_switchAt[0] : kLast;
    int nd = s_ndelay ? s_delayAt[0] : kLast;
    int np = s_npos ? s_pos[0].line : kLast;
    int nb = cb < ce ? cb->line : kLast;
    int nq = s_sigReq ? s_dliAt[0] : kLast;
    for (;;) {
        int s = nd < np ? nd : np;
        if (nr < s)
            s = nr;
        if (nb < s)
            s = nb;
        if (nq < s)
            s = nq;
        if (s >= kLast)
            break;
        if (s_cop + kLineWords > s_copEnd)
            return "the presenter: the copper list is full";
        if (nr == s) {          // into or out of the own planes: first, before the line's fetch
            waitLine(s);
            emitPlanePointers(s - kPresentFirst, false);
            sk++;
            nr = sk < s_nswitch ? s_switchAt[sk] : kLast;
        }
        if (nd == s) {
            waitLine(s);
            if (s_recordTemplate)
                s_template.delay[dk] = (uint16_t)(s_cop - s_copBase + 1);
            MOVE(kBplcon1, s_delay[s - kPresentFirst]);
            dk++;
            nd = dk < s_ndelay ? s_delayAt[dk] : kLast;
        }
        if (np == s) {
            for (; j < s_npos && s_pos[j].line == s; j++) {
                waitLine(s);
                if (s_recordTemplate)
                    s_template.pos[j] = (uint16_t)(s_cop - s_copBase + 1);
                MOVE(kSpr0pos + 8 * s_pos[j].sprite, spritePosition(s_pos[j]));
            }
            np = j < s_npos ? s_pos[j].line : kLast;
        }
        if (nb == s) {
            uint16_t changed = 0;
            for (; cb < ce && cb->line == s; cb++, cbIndex++) {
                uint16_t offset = s_colSource[cbIndex];
                uint8_t value = colourSource(offset);
                if (s_recordTemplate) {
                    int r = cb->reg - kColpm0;
                    source[r] = offset;
                    regs[cb->reg] = value;
                    changed = (uint16_t)(changed | kRegColours.m[r]);
                } else if (regs[cb->reg] != value) {
                    regs[cb->reg] = value;
                    changed = (uint16_t)(changed | kRegColours.m[cb->reg - kColpm0]);
                }
            }
            if (s_recordTemplate)
                templateColours(s, source, regs[kPrior] & 0x10, (uint16_t)(changed & s_care));
            else if (changed)
                setColours(s, regs, changed);
            nb = cb < ce ? cb->line : kLast;
        }
        if (nq == s) {
            if (g_presentDliIrq) {      // the handler runs at a copper interrupt
                waitLine(s);
                MOVE(kIntreq, 0x8010);
            }
            req++;
            nq = req < s_sigReq ? s_dliAt[req] : kLast;
        }
    }
    countMoves();
    *s_cop++ = 0xFFFF;
    *s_cop++ = 0xFFFE;
    g_presentStats.copperWords[list] = (uint16_t)(s_cop - g_present.copper[list]);
    g_presentStats.dlis = s_sigReq;
    g_presentStats.bands = s_nband;
    g_presentStats.steps = s_in->nsteps;
    return 0;
}

#ifndef COPPER_TEMPLATE_OFF
__attribute__((noinline)) bool templateMatches(bool on)
{
    CopperTemplate& t = s_template;
    if (!t.valid || t.on != on || t.irq != g_presentDliIrq || t.top != g_presentTop ||
        t.ownGen != s_ownGen || t.nband != s_ncolBand || t.care != s_care ||
        t.npos != s_npos || t.ndelay != s_ndelay || t.ndli != s_sigReq ||
        t.fifth != bool(s_in->top[kPrior] & 0x10))
        return false;
    if (t.splitSerial != s_splitSerial) {
        for (uint16_t k = 0; k < t.nband; k++)
            if (t.bands[k] != colourBandKey(k) || t.sources[k] != s_colSource[k])
                return false;
        t.splitSerial = s_splitSerial;
    }
    for (uint8_t k = 0; k < t.npos; k++)
        if (t.positions[k] != positionKey(s_pos[k]))
            return false;
    for (uint8_t k = 0; k < t.ndelay; k++)
        if (t.delays[k] != s_delayAt[k])
            return false;
    for (uint8_t k = 0; k < t.ndli; k++)
        if (t.dlis[k] != s_dliAt[k])
            return false;
    return true;
}

void keepTemplate(bool on)
{
    CopperTemplate& t = s_template;
    t.on = on;
    t.irq = g_presentDliIrq;
    t.top = g_presentTop;
    t.ownGen = s_ownGen;
    t.nband = s_ncolBand;
    t.care = s_care;
    t.npos = s_npos;
    t.ndelay = s_ndelay;
    t.ndli = s_sigReq;
    t.fifth = s_in->top[kPrior] & 0x10;
    t.splitSerial = s_splitSerial;
    for (uint16_t k = 0; k < t.nband; k++) {
        t.bands[k] = colourBandKey(k);
        t.sources[k] = s_colSource[k];
    }
    for (uint8_t k = 0; k < t.npos; k++)
        t.positions[k] = positionKey(s_pos[k]);
    for (uint8_t k = 0; k < t.ndelay; k++)
        t.delays[k] = s_delayAt[k];
    for (uint8_t k = 0; k < t.ndli; k++)
        t.dlis[k] = s_dliAt[k];
}

__attribute__((noinline)) void patchPalette(uint16_t* words)
{
    const CopperTemplate& t = s_template;
    clearChanges();
    const ColourSlot* s = t.colour;
    bool changed = true;
    for (const ColourLine* line = t.colourLine, *end = line + t.ncolourLine; line < end; line++) {
        for (const ColourSlot* e = t.colour + line->end; s < e; s++) {
            uint8_t value = slotColour(*s);
            uint16_t& word = *(uint16_t*)((uint8_t*)words + s->offset);
            uint16_t rgb = kAtariPalette[value];
            if (word != rgb)
                word = rgb;
            uint8_t& colour = s_col[s->colour];
            if (colour != value) {
                colour = value;
                changed = true;
            }
        }
        if (changed)
            recordChange(line->line);
        changed = false;
    }
}

__attribute__((noinline)) void patchCopper(int list)
{
    uint16_t* words = g_present.copper[list];
    const CopperTemplate& t = s_template;
    const uint8_t bit = (uint8_t)(1u << list);
    if (!(s_paletteCurrent & bit)) {
        patchPalette(words);
        s_paletteCurrent |= bit;
    }
    for (uint8_t k = 0; k < t.npos; k++) {
        uint16_t value = spritePosition(s_pos[k]);
        if (words[t.pos[k]] != value)
            words[t.pos[k]] = value;
    }
    for (uint8_t k = 0; k < t.ndelay; k++) {
        uint16_t value = s_delay[t.delays[k] - kPresentFirst];
        if (words[t.delay[k]] != value)
            words[t.delay[k]] = value;
    }
    g_presentStats.lineMoves = t.moves;
    g_presentStats.dlis = s_sigReq;
    g_presentStats.bands = s_nband;
    g_presentStats.steps = s_in->nsteps;
}

// A recorded pointer group has both words of each address, even at a plane switch. Rebase
// the copied list's own planes and sprites. The shared addresses stay as emitted.
__attribute__((noinline)) bool copyCopperTemplate(int list)
{
    int from = 0;
    while (from < kPresentLists && !s_templateReady[from])
        from++;
    if (from == kPresentLists)
        return false;
    uint16_t n = g_presentStats.copperWords[from];
    uint16_t* words = g_present.copper[list];
    typedef uint32_t __attribute__((aligned(2), may_alias)) EvenLong;
    const EvenLong* src = (const EvenLong*)g_present.copper[from];
    EvenLong* dst = (EvenLong*)words;
    for (uint16_t k = n / 2; k; k--)
        *dst++ = *src++;
    uint32_t delta = g_present.listPlanesChip[list] - g_present.listPlanesChip[from];
    for (uint8_t k = 0; k < s_template.nownPlane; k++) {
        uint16_t* plane = words + s_template.ownPlane[k];
        for (int p = 0; p < 3; p++, plane += 4) {
            uint32_t a = ((uint32_t)plane[0] << 16 | plane[2]) + delta;
            plane[0] = (uint16_t)(a >> 16);
            plane[2] = (uint16_t)a;
        }
    }
    uint16_t* sprite = words + s_template.sprites;
    uint32_t addr = g_present.spritesChip[list];
    for (int sp = 0; sp < kPresentSprites; sp++, sprite += 4, addr += kPresentSpriteWords * 2) {
        sprite[0] = (uint16_t)(addr >> 16);
        sprite[2] = (uint16_t)addr;
    }
    g_presentStats.copperWords[list] = n;
    for (uint8_t k = 0; k < s_listDlis[from] && k < kPresentMaxDli; k++)
        s_listDli[list][k] = s_listDli[from][k];
    s_listDlis[list] = s_listDlis[from];
    if (s_paletteCurrent & (1u << from))
        s_paletteCurrent |= (uint8_t)(1u << list);
    return true;
}
#endif

__attribute__((noinline)) const char* buildCopper(int list, bool on, bool samePalette)
{
#ifndef COPPER_TEMPLATE_OFF
    if (!samePalette)
        s_paletteCurrent = 0;
    if (!templateMatches(on)) {
        for (int l = 0; l < kPresentLists; l++)
            s_templateReady[l] = false;
        s_paletteCurrent = 0;
        keepTemplate(on);
    }
    if (s_templateReady[list] || copyCopperTemplate(list)) {
        s_templateReady[list] = true;
        patchCopper(list);
        g_copperPatched++;
        return 0;
    }
    s_recordTemplate = s_template.valid = true;
    const char* why = emitCopper(list, on);
    s_recordTemplate = false;
    if (!why && s_template.valid) {
        s_templateReady[list] = true;
        s_paletteCurrent = (uint8_t)(1u << list);
        s_template.moves = g_presentStats.lineMoves;
        return 0;
    }
    s_template.valid = false;
#else
    (void)samePalette;
#endif
    return emitCopper(list, on);
}

// ---- the frame's input, as it is collected ----------------------------------------------------
// The registers a DLI's jumps carry: those the presenter reads (presented()), but for HPOS and
// SIZE, which main code's writes carry with their lines; a list, which each DLI's start checks.
const uint8_t kJumpRegs[] = {0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1A, 0x1B, 0x1C, 0x1D,
                             kDmactl, kChactl, kHscrol, kVscrol, kPmbase, kChbase};
static_assert(sizeof kJumpRegs == 18 && kDmactl == 0x40 && kChactl == 0x41 && kHscrol == 0x44 &&
                  kVscrol == 0x45 && kPmbase == 0x47 && kChbase == 0x49,
              "presentDliBegin's compare covers kJumpRegs");

// A step the collision model reads (PresentInput.noted).
inline bool noted(uint8_t kind, uint8_t reg)
{
    if (reg == kDmactl || reg == kGractl || reg == kPmbase)
        return kind == kStepWrite || kind == kStepJump;
    return kind == kStepWrite && reg <= 12;
}

__attribute__((always_inline)) inline void addStep(PresentInput& c, uint8_t kind, uint8_t reg,
                                                   uint8_t value, uint8_t cycles)
{
    if (c.nsteps == kPresentDliSteps) {
        c.stepOver = 1;
        return;
    }
    if (noted(kind, reg)) {
        if (c.nnoted == kPresentNoted)
            c.notedOver = 1;
        else
            c.noted[c.nnoted++] = c.nsteps;
    }
    PresentStep& s = c.step[c.nsteps++];
    s.kind = kind;
    s.reg = reg;
    s.value = value;
    s.cycles = cycles;
}

}  // namespace

extern "C" void rt_present_top()
{
    PresentInput& c = presentCollecting();
    if (c.topTaken)
        return;
    copy50(c.top, rt_chip_latch);
    copy50(c.regs, rt_chip_latch);
    c.topTaken = 1;
    g_presentCollisionGeneration++;
}

void presentDliBegin(uint8_t x0)
{
    PresentInput& c = presentCollecting();
    c.shown = 1;
    if (c.dlis >= kPresentMaxDli)
        return;
    presentTableCut(c, c.dlis);
    c.dliIdentity[c.dlis] = {};
    PresentDli& d = c.dli[c.dlis];
    d.first = c.nsteps;
    d.n = 0;
    d.x0 = x0;
    d.notedFirst = c.nnoted;
    c.at = 0;
    // most DLIs find no register changed: the registers compared as words and longs first (the
    // latch and PresentInput.regs are even: entries.s, the 68000's words and longs)
    const uint8_t* l = rt_chip_latch;
    const uint8_t* g = c.regs;
    typedef const uint32_t L32;
    typedef const uint16_t L16;
    if (*(L32*)(l + 0x12) == *(L32*)(g + 0x12) && *(L32*)(l + 0x16) == *(L32*)(g + 0x16) &&
        *(L32*)(l + 0x1A) == *(L32*)(g + 0x1A) && *(L16*)(l + kDmactl) == *(L16*)(g + kDmactl) &&
        *(L16*)(l + kHscrol) == *(L16*)(g + kHscrol) && l[kPmbase] == g[kPmbase] &&
        l[kChbase] == g[kChbase])
        return;
    for (uint8_t i = 0; i < sizeof kJumpRegs; i++) {
        uint8_t r = kJumpRegs[i], v = rt_chip_latch[r];
        if (v != c.regs[r]) {
            addStep(c, kStepJump, r, v, 0);
            c.regs[r] = v;
        }
    }
}

extern "C" void rt_present_dli_begin() { presentDliBegin(kPresentDliX0); }

bool presentNoted(const PresentStep& s) { return noted(s.kind, s.reg); }

void presentDliStep(uint16_t at, uint8_t kind, uint8_t reg, uint8_t value, uint8_t cycles)
{
    PresentInput& c = presentCollecting();
    if (c.dlis >= kPresentMaxDli)
        return;
    while (at > c.at) {
        uint16_t r = (uint16_t)(at - c.at);
        uint8_t n = r > 255 ? (uint8_t)255 : (uint8_t)r;
        addStep(c, kStepRun, 0, 0, n);
        c.at = (uint16_t)(c.at + n);
    }
    addStep(c, kind, reg, value, cycles);
    c.at = (uint16_t)(c.at + cycles);
    if (kind == kStepWrite)
        c.regs[reg] = value;
}

void presentDliPokes(PresentStep* end, bool notes)
{
    PresentInput& c = presentCollecting();
    PresentStep* first = c.step + c.nsteps;
    if (notes) {
        for (const PresentStep* p = first; p < end; p++) {
            uint8_t reg = p->writeReg();
            if (reg == kWsync)
                continue;
            c.regs[reg] = p->value;
            if (noted(kStepWrite, reg)) {
                if (c.nnoted == kPresentNoted)
                    c.notedOver = 1;
                else
                    c.noted[c.nnoted++] = (uint16_t)(p - c.step);
            }
        }
    } else {
        // The proof rules out collision-visible writes. Take the latch's jump registers
        // in groups, as presentDliBegin compares them before the next handler.
        typedef uint32_t __attribute__((aligned(2), may_alias)) EvenLong;
        for (int r = kColpm0; r <= kColbk; r += 4)
            *(EvenLong*)(c.regs + r) = *(const EvenLong*)(rt_chip_latch + r);
        *(uint16_t*)(c.regs + kDmactl) = *(const uint16_t*)(rt_chip_latch + kDmactl);
        *(uint16_t*)(c.regs + kHscrol) = *(const uint16_t*)(rt_chip_latch + kHscrol);
        c.regs[kPmbase] = rt_chip_latch[kPmbase];
        c.regs[kChbase] = rt_chip_latch[kChbase];
    }
    if (first != end)
        c.at = pokeEnd(end[-1]);
    c.nsteps = (uint16_t)(end - c.step);
}

extern "C" void rt_present_dli_w(uint32_t end, uint32_t w)
{
    uint8_t cycles = (uint8_t)(w >> 16), reg = (uint8_t)(w >> 8), value = (uint8_t)w;
    uint16_t at = end >= cycles ? (uint16_t)(end - cycles) : (uint16_t)0;
    presentDliStep(at, reg == kWsync ? kStepWsync : kStepWrite, reg, value, cycles);
}

// A DLI's indexed chip store (entries.s, rt_chip_wx_t: STA abs,X or abs,Y, 5 cycles) after the
// register's entry has latched it: placed as rt_present_dli_w's when the presenter reads the
// register (translator/chips.py DLI_TIMED), let pass for POKEY's sound, else a stop.
extern "C" void rt_present_dli_wx(uint32_t end, uint32_t addr)
{
    uint8_t page = (uint8_t)(addr >> 8), r;
    if (page == 0xD0)
        r = (uint8_t)(addr & 0x1F);
    else if (page == 0xD2)
        r = (uint8_t)(0x20 | (addr & 0x0F));
    else if (page == 0xD4)
        r = (uint8_t)(0x40 | (addr & 0x0F));
    else
        r = 0xFF;
    if (r != 0xFF && presented(r) && r != 0x1C) {
        rt_present_dli_w(end, (uint32_t)5 << 16 | (uint32_t)r << 8 | rt_chip_latch[r]);
        return;
    }
    if (r >= 0x20 && r <= 0x28)
        return;
    rt_stop_service("an indexed chip store in a DLI the presenter does not place");
}

extern "C" void rt_present_dli()
{
    PresentInput& c = presentCollecting();
    if (c.dlis < kPresentMaxDli)
        c.dli[c.dlis].n = (uint16_t)(c.nsteps - c.dli[c.dlis].first);
    if (c.dlis < 255)
        c.dlis++;
    c.shown = 1;
}

void presentPmWrite(int line, int cycle, uint8_t reg, uint8_t value)
{
    PresentInput& c = presentCollecting();
    if (c.npm == kPresentPmWrites) {
        c.pmOver = 1;
        return;
    }
    PresentPmWrite& w = c.pm[c.npm++];
    // main code's lines 248-261 before the display has begun follow the VBI that starts the frame
    // and come before its display; once it has begun, they come after its end (before the VBI
    // that ends it)
    if (line >= kLast)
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

// A main-code colour write at the guest time's line and cycle, as presentPmWrite takes its line:
// before the display has begun, into its first line; after its end, none (the next VBI's shadows
// make the next frame's top). Entries.s records only a change of the latch (which the DLIs'
// writes change too); a write on the line of its register's last replaces that one's value. Once
// main code's guest time has passed the display's end, none (it runs ahead of the display; its
// next frame's writes are the next frame's).
void presentColWrite(int line, int cycle, uint8_t reg, uint8_t value)
{
    PresentInput& c = presentCollecting();
    if (c.colPast)
        return;
    if (line >= kLast) {
        if (c.shown) {
            c.colPast = 1;
            return;
        }
        line = kPresentFirst;
    } else {
        if (cycle >= kDrawCycle)
            line++;
        c.shown = 1;
        if (line >= kLast) {
            c.colPast = 1;
            return;
        }
    }
    if (c.ncol && line < c.col[c.ncol - 1].line)
        line = c.col[c.ncol - 1].line;
    int k = reg - kColpm0;
    int16_t at = c.colAt[k];
    if (at >= 0 && at < c.ncol && c.col[at].line == line) {   // (an input never restarted has 0s)
        c.col[at].value = value;
        return;
    }
    if (c.ncol == kPresentColWrites) {
        c.colOver = 1;
        return;
    }
    c.colAt[k] = (int16_t)c.ncol;
    PresentColWrite& w = c.col[c.ncol++];
    w.line = (uint8_t)line;
    w.reg = reg;
    w.value = value;
}

void presentPmVbi(uint8_t reg, uint8_t value)
{
    PresentInput& c = presentCollecting();
    if (c.topTaken && c.top[reg] != value) {
        c.top[reg] = value;
        if (noted(kStepWrite, reg))
            g_presentCollisionGeneration++;
    }
}

void presentRestart()
{
    PresentInput& c = presentCollecting();
    c.topTaken = 0;
    c.keptDlis = c.dlis;
    c.dlis = 0;
    c.nsteps = 0;
    c.at = 0;
    c.npm = 0;
    c.pmOver = 0;
    c.ncol = 0;
    c.colOver = 0;
    c.colPast = 0;
    for (int k = 0; k < kPresentColRegs; k++)
        c.colAt[k] = -1;
    c.stepOver = 0;
    c.shown = 0;
    c.frame++;
    g_presentCollisionGeneration++;
    c.nnoted = 0;
    c.notedOver = 0;
    c.tabSeq = 0;               // a collecting buffer's DLIs change
}

// The finished buffer's tabSeq (runtime.h): g_tabSeq when its DLIs are all its table range's,
// from step 0, and no record of theirs changed since the batches copied it (none stale).
void presentTableSeal(PresentInput& c)
{
    uint32_t seq = 0;
    int n = c.dlis, v0 = c.tabBase;
    if (n && c.tabLo == 0 && c.tabHi >= n && c.dli[0].first == 0 && v0 >= 0 &&
        v0 + n <= 32) {                 // the counter values a record has
        uint32_t mask = (n == 32 ? ~0u : (1u << n) - 1) << v0;
        if (!(c.tabStale & mask))
#ifdef DLI_TABLE_PLANT
            seq = 1;                    // the plant: a seal blind to the records' changes
#else
            seq = g_tabSeq;
#endif
    }
    c.tabSeq = seq;
#ifdef DLI_TABLE_CHECK
    g_dliSeals[seq ? 0 : n && c.tabLo == 0 && c.tabHi >= n && c.dli[0].first == 0 ? 1 : 2]++;
#endif
}

void presentSwap()
{
    presentTableSeal(*rt_present_cur);
    s_in = rt_present_cur;
    rt_present_cur = rt_present_cur == &g_presentIn[0] ? &g_presentIn[1] : &g_presentIn[0];
    presentRestart();
}

namespace {

// A display-list instruction the walk found: its first scanline, lines, IR, screen bytes, the
// glyph row of its first line, and its address.
struct Ins {
    uint8_t line, h, ir, bytes, row;
    uint16_t ms;
};
Ins s_ins[kPresentLines];
uint8_t s_nins;

// The walk's first part: the display list's instructions, each scanline's instruction and
// fetch, and the DLIs' lines. A VSCROL region (antic.c's vscrol_flag: consecutive mode lines
// with IR bit 5), on mode 4 with VSCROL v of 0-7 (the top's; checkBands stops on a change):
// its first instruction shows its rows v-7, the ones after all 8, and the mode line that ends
// it (the first without bit 5) its rows 0-v. A blank line or a jump that ends one stops.
const char* walkList(const uint8_t* regs, bool on)
{
    newWalk();
    for (int l = 0; l < kLines; l++)
        s_ir[l] = s_fetched[l] = 0;
    s_nins = 0;
    s_sigReq = 0;
    uint8_t nextDli = 0;
    int line = kPresentFirst;
    const uint8_t vscrol = regs[kVscrol] & 15;
    bool region = false;
    if (on) {
        uint16_t dl = (uint16_t)(regs[kDlistl] | regs[kDlisth] << 8);
        uint16_t ms = 0;
        while (line < kLast) {
            uint8_t ins = dlRead(dl);
            dl = dlNext(dl);
            uint8_t mode = ins & 0x0F;
            int h;
            uint8_t bytes = 0, row = 0;
            s_fetched[line] = 1;
            if (mode < 2 && region && !(mode == 1 && (ins & 0x40)))
                return "the presenter: a VSCROL region ended by a blank line or a jump";
            if (mode == 1) {                // JMP, or JVB: the rest of the frame is blank
                if (ins & 0x80)
                    return "the presenter: a DLI on a jump instruction";
                if (ins & 0x40) {
                    for (int l = line; l < kLast; l++)
                        s_ir[l] = ins;
                    break;
                }
                dl = (uint16_t)(dlRead(dl) | dlRead(dlNext(dl)) << 8);
                h = 1;
            } else if (mode == 0) {
                h = ((ins >> 4) & 7) + 1;
            } else {
                if (ins & 0x40) {           // LMS
                    ms = (uint16_t)(dlRead(dl) | dlRead(dlNext(dl)) << 8);
                    dl = dlNext(dlNext(dl));
                }
                if (mode != 2 && mode != 4 && mode != 6 && mode != 7 && mode != 8)
                    return "the presenter: an ANTIC mode other than 2, 4, 6, 7 and 8";
                if ((ins & 0x10) && mode != 2 && mode != 4)
                    return "the presenter: HSCROL on an ANTIC mode other than 2 and 4";
                h = kHeight[mode];
                if ((ins & 0x20) || region) {
                    if (mode != 4)
                        return "the presenter: VSCROL on an ANTIC mode other than 4";
                    if (vscrol >= kHeight[mode])
                        return "the presenter: VSCROL past a mode line's rows";
                    if (!(ins & 0x20)) {            // the region's end: its rows 0-v
                        h = vscrol + 1;
                        region = false;
                    } else if (!region) {           // its first: its rows v-7
                        row = vscrol;
                        h -= vscrol;
                        region = true;
                    }
                }
                bytes = (ins & 0x10) ? kScrollBytes : kBytes[mode];
            }
            Ins& in = s_ins[s_nins++];
            in.line = (uint8_t)line;
            in.h = (uint8_t)(line + h > kLast ? kLast - line : h);
            in.ir = ins;
            in.bytes = bytes;
            in.row = row;
            in.ms = ms;
            if (bytes)
                ms = msAdd(ms, bytes);
            for (int l = line; l < line + h && l < kLast; l++)
                s_ir[l] = ins;
            if ((ins & 0x80) && line + h - 1 < kLast)
                s_dliAt[nextDli++] = (uint8_t)(line + h - 1);  // the DLI's scanline: the mode line's last
            line += h;
        }
    }
    markVscrolOff();
    s_sigReq = nextDli;
    return 0;
}

// A row's registers, as the instruction's mode reads them.
inline Part partOf(uint8_t ir, const uint8_t* regs)
{
    uint8_t mode = ir & 15;
    Part p;
    p.chbase = mode == 8 ? (uint8_t)0 : regs[kChbase];
    p.chactl = mode == 2 ? regs[kChactl] : (uint8_t)0;
    p.hscrol = (ir & 0x10) ? (uint8_t)(regs[kHscrol] & 15) : (uint8_t)0;
    return p;
}

// The walk's last part: each instruction's key from the registers by line (one change of them
// within its lines at most), its marks, and the slots' BPLCON1.
const char* walkKeys()
{
    delayBegin();
    uint8_t was[kPresentLines];
    for (int s = 0; s < kPresentLines; s++) {
        was[s] = s_own[s];
        s_own[s] = 0;
    }
    s_nown = 0;
    bool all = g_present.ownLines == kPresentLines;   // the copy path: every slot, in place
    if (all)
        for (int s = 0; s < kPresentLines; s++)
            s_own[s] = ++s_nown;
    Cursor cu;
    cu.begin(s_in->top, s_band, s_nband);
    int line = kPresentFirst;
    for (uint8_t k = 0; k < s_nins; k++) {
        const Ins& in = s_ins[k];
        uint8_t mode = in.ir & 15;
        line = in.line + in.h;
        if (mode < 2) {
            Line key = {0, in.h, 0, in.h, 0, {{0, 0, 0}, {0, 0, 0}}, 0};
            showLines(in.line, key, false, 0, 0);
            for (int r = 0; r < in.h; r++)
                setDelay(in.line + r, 0);
            continue;
        }
        cu.to(in.line);
        Line key;
        key.mode = mode;
        key.h = in.h;
        key.scroll = (in.ir & 0x10) ? 1 : 0;
        key.split = key.h;
        key.row = in.row;
        key.ms = in.ms;
        key.p[0] = key.p[1] = partOf(in.ir, cu.regs);
        for (int r = 1; r < in.h; r++)
            if (cu.to(in.line + r)) {
                Part p = partOf(in.ir, cu.regs);
                if (samePart(p, key.p[key.split == key.h ? 0 : 1]))
                    continue;
                if (key.split != key.h)
                    return "the presenter: CHBASE, CHACTL or HSCROL changes twice within a mode line";
                key.split = (uint8_t)r;
                key.p[1] = p;
            }
        const SetUse* set[2] = {0, 0};
        if (mode != 8)
            for (int i = 0; i < 2; i++) {
                const char* why = useSet(charBase(mode, key.p[i].chbase), mode <= 4 ? 1024 : 512, set[i]);
                if (why)
                    return why;
            }
        bool dirty = spanDirty(in.ms, in.bytes);
        s_spans[s_nspans].addr = in.ms;
        s_spans[s_nspans].bytes = in.bytes;
        s_nspans++;
        showLines(in.line, key, dirty, set[0], set[1] == set[0] ? 0 : set[1]);
        if (key.scroll && !all)
            for (int r = 0; r < in.h; r++) {
                if (s_nown == g_present.ownLines)
                    return "the presenter: more HSCROL scanlines than the lists' own planes hold";
                s_own[in.line + r - kPresentFirst] = ++s_nown;
            }
        for (int r = 0; r < in.h; r++) {
            uint8_t hs = key.p[r < key.split ? 0 : 1].hscrol;
            uint8_t d = (uint8_t)(2 * (hs & 3));
            setDelay(in.line + r, key.scroll ? (uint8_t)(d | d << 4) : (uint8_t)0);
        }
    }
    if (line < kLast) {
        Line key = {0, (uint8_t)(kLast - line), 0, (uint8_t)(kLast - line), 0, {{0, 0, 0}, {0, 0, 0}}, 0};
        showLines(line, key, false, 0, 0);
        for (int l = line; l < kLast; l++)
            setDelay(l, 0);
    }
    if (s_delayNext != kLast)
        return "the presenter: the walk's lines are not every scanline in order";
    // where the planes' pointers change: the HSCROL slots' runs' first and next lines
    s_nswitch = 0;
    bool changed = false;
    for (int s = 0; s < kPresentLines; s++) {
        changed |= was[s] != s_own[s];
        if (s && !s_own[s] != !s_own[s - 1])
            s_switchAt[s_nswitch++] = (uint8_t)(s + kPresentFirst);
    }
    if (changed) {
        s_ownGen++;
        for (auto& word : s_planeOwnRows)
            word = 0;
        int first = 0;
        for (uint8_t k = 0; k <= s_nswitch; k++) {
            int end = k < s_nswitch ? s_switchAt[k] - kPresentFirst : kPresentLines;
            if (s_own[first])
                planeRowMasks(first, end, [](int word, uint32_t rows) { s_planeOwnRows[word] |= rows; });
            first = end;
        }
    }
    return 0;
}

bool s_copperOn, s_samePalette;

// Prepare the frozen frame's walk and sprites while guest memory and the walk are stable.
const char* build(int list)
{
    g_presentStats.built = 0;
    if (s_in->colOver)
        return "the presenter: more colour changes by main code in a frame than it holds";
    int same = compareLast();
    if (same == kSame) {
        g_presentStats.unchanged++;
        return 0;
    }
    const uint8_t* regs = s_in->top;
    uint8_t dmactl = regs[kDmactl];
    bool on = s_copperOn = (dmactl & 0x20) && (dmactl & 0x03);
    s_samePalette = same == kPmOnly;
    if (same == kRecolour || same == kPmOnly) {
        // checkBands passes: its registers are structural(), whose bands and top are the last
        // frame built's, and that frame passed it
        int key;
        const char* why = prepareSprites(key);
        if (!why && same == kPmOnly && key >= 0 && s_completeList >= 0 &&
            spritesUnchanged(s_completeList, key)) {
            keepPmInput(*s_in);
            g_presentStats.unchanged++;
            return 0;
        }
        if (!why)
            why = buildSprites(list, key);
        if (why) {
            s_sigValid = false;
            return why;
        }
        keepBuilt(*s_in);
        g_presentStats.recoloured++;
        g_presentStats.built = 1;
        g_presentStats.frames++;
        return 0;
    }
    s_sigValid = false;
    s_splitGen = 0;     // refresh the walked frame's sprite bands
    s_sigOver = false;
    s_nranges = 0;
    s_rangesOver = false;
    s_nsets = 0;
    s_nspans = 0;
    s_npend = 0;
    if (on && (dmactl & 0x03) != 2)
        return "the presenter: a playfield width other than normal (DMACTL bits 0-1)";
    const char* why = 0;
    if (same == kRebuild) {
        s_nruns = 0;
        s_sigDlLen = 0;
        why = walkList(regs, on);
        if (!why)
            why = placeDlis(*s_in, s_band, s_nband);
    }
    if (!why)
        why = checkBands(regs, s_band, s_nband);
    if (!why)
        why = walkKeys();
    int key;
    if (!why)
        why = prepareSprites(key);
    if (!why)
        why = buildSprites(list, key);
    if (why)
        return why;
    keepBuilt(*s_in);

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
    s_sigDlist = (uint16_t)(top[kDlistl] | top[kDlisth] << 8);
    if (same == kRebuild)
        keepDlist();
    s_sigValid = !s_sigOver;
    g_presentStats.built = 1;
    g_presentStats.frames++;
    return 0;
}

volatile bool s_abort = false;      // presentAbort
int s_buildList = -1;               // the list presentBuild built into, if it built one

// `n` bytes (even) from `src` to `dst`, both word-aligned and at the same offset from a long.
void copyBytes(uint8_t* dst, const uint8_t* src, uint32_t n)
{
    if ((reinterpret_cast<unsigned long>(dst) & 2) && n) {
        *(uint16_t*)dst = *(const uint16_t*)src;
        dst += 2;
        src += 2;
        n -= 2;
    }
    uint32_t* d = (uint32_t*)dst;
    const uint32_t* s = (const uint32_t*)src;
    for (uint32_t k = n >> 2; k; k--)
        *d++ = *s++;
    if (n & 2)
        *(uint16_t*)d = *(const uint16_t*)s;
}

// List `list`'s own planes made the converted planes' own slots (its HSCROL slots, or every one
// on the copy path): its stale slots, or every one when they hold another walk's, copied in runs
// (consecutive slots are consecutive rows).
void copyPlanes(int list)
{
    const uint32_t ownPlane = (uint32_t)g_present.ownLines * kPresentBytes;
    uint32_t* stale = s_planesStale[list];
    uint8_t* to = g_present.listPlanes[list];
    const uint8_t* from = g_present.planes;
    bool all = s_listOwnGen[list] != s_ownGen;
    uint32_t rows[kPlaneRowWords];
    for (int k = 0; k < kPlaneRowWords; k++)
        rows[k] = s_planeOwnRows[k] & (all ? 0xFFFFFFFFu : stale[k]);
    int e = 0;
    while (e < kPresentLines) {
        int s = firstMarkedRow(rows, e, kPresentLines);
        if (s == kPresentLines)
            break;
        e = firstMarkedRow<true>(rows, s + 1, kPresentLines);
        uint32_t off = (uint32_t)s * kPresentBytes, n = (uint32_t)(e - s) * kPresentBytes;
        uint32_t at = (uint32_t)(s_own[s] - 1) * kPresentBytes;
        for (int p = 0; p < 3; p++)
            copyBytes(to + p * ownPlane + at, from + p * kPresentPlane + off, n);
    }
    for (int k = 0; k < kPlaneRowWords; k++)
        stale[k] = 0;
    s_listOwnGen[list] = s_ownGen;
}

}  // namespace

const char* presentBuild(int list)
{
    if (!s_tables)
        buildTables();
    s_npend = 0;
    s_abort = false;
    s_maskList = -1;
    collectPmRows(false);
    // PM memory as the last pacing wait left it, when one came since the last build: a pass's
    // redraw complete. On a return to live memory, recover display marks only where its bytes
    // differ from the snapshot. The wait and the sprite builder already track those rows.
    bool restoreLive = !s_pmFresh && s_pmSnapped;
    if (s_pmFresh) {
        s_pmBase = s_pmSnap;
        s_pmFresh = false;
        s_pmSnapped = true;
    } else {
        s_pmBase = rt_guest + 0xA000;
        s_pmSnapped = false;
    }
    selectPmRows(s_pmSnapped, restoreLive);
    const char* why = build(list);
    s_buildList = !why && g_presentStats.built ? list : -1;
    return why;
}

void presentAbort() { s_abort = true; }

bool presentReady() { return g_presentStats.built && !s_abort; }

const char* presentCopper()
{
    if (s_buildList < 0 || s_abort)
        return 0;
    const char* why = buildCopper(s_buildList, s_copperOn, s_samePalette);
    if (why)
        s_sigValid = false;
    return why;
}

void presentConvert()
{
    uint8_t n = s_npend;
    s_npend = 0;
    for (uint8_t i = 0; i < n && !s_abort; i++)
        convert(s_pend[i].first, s_pend[i].h, s_pend[i].key);
    if (s_abort)
        s_maskList = -1;
    maskSprites();
    // the list built gets its own slots as converted, before the platform shows it: the list
    // the copper runs keeps its own (O19)
    if (!s_abort && s_buildList >= 0 && s_nown)
        copyPlanes(s_buildList);
    if (!s_abort && s_buildList >= 0)
        s_completeList = s_buildList;
    s_buildList = -1;
}

int presentListDlis(int list, const uint8_t*& lines)
{
    if (list < 0 || list >= kPresentLists) {
        lines = 0;
        return 0;
    }
    lines = s_listDli[list];
    return s_listDlis[list] < kPresentMaxDli ? s_listDlis[list] : kPresentMaxDli;
}

const char* presentFrame(int list)
{
    const char* why = presentBuild(list);
    if (!why)
        why = presentCopper();
    if (!why)
        presentConvert();
    return why;
}

void presentWalkLines(const uint8_t* ir, const uint8_t* fetched, const uint8_t* dliLines, int n)
{
    s_sigValid = false;
    newWalk();
    for (int l = 0; l < kLines; l++) {
        s_ir[l] = ir[l];
        s_fetched[l] = fetched[l];
    }
    markVscrolOff();
    for (int i = 0; i < kPresentLines; i++)
        s_delay[i] = 0;
    s_ndelay = 0;
    s_sigReq = (uint8_t)n;
    for (int i = 0; i < n; i++)
        s_dliAt[i] = dliLines[i];
}

// ---- the players' and missiles' registers by scanline, for the collision model -------------
namespace {
PmDma s_dma[kMaxBands + 1];
int s_ndma;
}  // namespace

const char* presentPmBegin(const PresentInput& in)
{
    const char* why = placeDlis(in, s_cband, s_ncband);
    if (why)
        return why;
    // the DMA registers: the top's, then each band's from its line
    const uint8_t* top = in.top;
    s_dma[0] = {(uint8_t)kPresentFirst, top[kDmactl], top[kGractl], top[kPmbase]};
    s_ndma = 1;
    for (uint16_t i = 0; i < s_ncband; i++) {
        const Band& b = s_cband[i];
        if (b.reg != kDmactl && b.reg != kGractl && b.reg != kPmbase)
            continue;
        PmDma& last = s_dma[s_ndma - 1];
        PmDma d = last;
        d.from = b.line;
        if (b.reg == kDmactl)
            d.dmactl = b.value;
        else if (b.reg == kGractl)
            d.gractl = b.value;
        else
            d.pmbase = b.value;
        if (d.dmactl == last.dmactl && d.gractl == last.gractl && d.pmbase == last.pmbase)
            continue;
        if (d.from <= last.from)
            last = {last.from, d.dmactl, d.gractl, d.pmbase};
        else
            s_dma[s_ndma++] = d;
    }
    return pmSegments(in, s_cband, s_ncband, s_cseg);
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

static_assert(sizeof(Band) == 3, "a band is its line, register and value");
const uint8_t* presentPmBands(int& n)
{
    n = s_ncband;
    return &s_cband[0].line;
}
