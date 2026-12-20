// The runtime the translated program calls (docs/translator-design.md T4-T13, docs/runtime.md):
// the guest memory, the guest CPU state at entry, the stop record, and the services written in
// C++. The entry points themselves are in entries.s.
#pragma once

// uint8_t and the rest come from the framework's SASCCompat.h, which the Makefile includes first.

// ---- guest memory (T5) -------------------------------------------------------------------
// The 64 KB guest image, byte-exact and little-endian. Generated code addresses it as
// d16(a6) with a6 = rt_guest + $8000.
extern "C" uint8_t* rt_guest;
// One dirty byte per 8 guest bytes (T9), defined by the generated program.s.
extern "C" uint8_t rt_dirty[0x2000];

static inline uint8_t guestRead(uint16_t a) { return rt_guest[a]; }
static inline uint16_t guestRead16(uint16_t a)
{
    return (uint16_t)(rt_guest[a] | rt_guest[(uint16_t)(a + 1)] << 8);
}
// A runtime store into guest memory marks its granule, as a translated store does (T9).
static inline void guestWrite(uint16_t a, uint8_t v)
{
    rt_guest[a] = v;
    rt_dirty[a >> 3] = 0xFF;
}
static inline void guestWrite16(uint16_t a, uint16_t v)
{
    guestWrite(a, (uint8_t)v);
    guestWrite((uint16_t)(a + 1), (uint8_t)(v >> 8));
}

// ---- the guest CPU at entry (rt_run) -----------------------------------------------------
struct GuestCpu {
    uint8_t a, x, y, s, p;
};
extern "C" GuestCpu rt_cpu;

// ---- the program's labels (program.s's dispatch table) -----------------------------------
enum GuestImage : uint16_t { kImageBoot = 0, kImageGame = 1 };
// The label of a guest entry, handoff or indirect target; 0 if the table has none.
const void* guestLabel(uint16_t address, GuestImage image);

// ---- running guest code ------------------------------------------------------------------
// The kinds of stop: every way out of guest code is a named stop (entries.s).
enum StopKind : uint16_t {
    kStopNone = 0,
    kStopReturned,   // a native rts out of the entry label: no guest code returns there
    kStopSite,       // rt_stop_site: a stop site of annotations/stops.csv ran
    kStopDispatch,   // rt_stop_dispatch: an indirect target outside the traced set (T11)
    kStopStack,      // rt_stop_stack: a store through a pointer into page one, the guest stack (T10)
    kStopCode,       // rt_stop_code: a code write that changes an opcode (T12)
    kStopBrk,        // rt_stop_brk: BRK (T14)
    kStopEntry,      // an entry point whose service or chip model is not built yet
    kStopService,    // a service met a request it does not implement (rt_stop.name says which)
    kStopAccess,     // an indexed or pointer access to no register of its direction, or to ROM
    kStopQuit,       // the user quit (rt_stop.name says how)
};
struct StopRecord {
    uint16_t kind;
    uint16_t guestAddr;     // a stop site's guest PC (d7), or the address of an access
    uint32_t nativePc;      // the 68000 address the stop was called from, else 0
    const char* name;       // the entry or the request, else 0
    uint32_t regs[15];      // d0-d7/a0-a6 at the stop
};
extern "C" StopRecord rt_stop;

// Run guest code from `label` with rt_cpu's registers and flags, until a stop. Returns the
// stop's kind; rt_stop holds the rest.
extern "C" uint16_t rt_run(const void* label);

// A service's loud stop: records `what` and leaves guest code through the stop path.
extern "C" void rt_stop_service(const char* what) __attribute__((noreturn));

// ---- the ATR (atr.cpp) -------------------------------------------------------------------
// The user's disk image, read through DOS before the takeover and checked by SHA-256 (O8).
struct Atr {
    uint8_t* data;          // the whole file
    uint32_t size;
    uint16_t sectors;       // 128-byte sectors
};
// Reads and checks `path`. On failure, returns false and sets `why` to a message.
bool atrLoad(const char* path, Atr& atr, const char*& why);
void atrFree(Atr& atr);
// Sector n (1-based) of the disk, or 0 if there is none.
const uint8_t* atrSector(uint16_t n);
extern Atr g_atr;

// ---- the Atari OS (os.cpp) ---------------------------------------------------------------
// The guest memory the boot record's code finds: AltirraOS's RAM after its cold start and its
// disk boot of the ATR's boot sectors. Returns the boot record's run address and sets rt_cpu.
uint16_t osColdStart();
// SIOV for a disk read (called by entries.s's os_siov). Returns DSTATS.
extern "C" uint8_t rt_os_siov();

// ---- the OS's VBI services (vbi.cpp) -----------------------------------------------------
// Guest registers into or out of an OS service: A, X, Y and P (S stays the caller's).
struct OsRegs {
    uint8_t a, x, y, p;
};
struct VbiResult {
    uint16_t handler;       // the deferred VBI's guest address (VVBLKD), or 0 for XITVBV
    const char* stop;       // a request the service does not implement, else 0
    OsRegs regs;            // the registers and flags the deferred VBI starts with
};
// The OS's VBI from the NMI dispatch to JMP (VVBLKD), with `in` the interrupted registers (of P,
// only D and I matter). It returns instead of stopping: it runs in the interrupt (entries.s,
// the delivery), which turns `stop` into a stop.
void osVbi(const OsRegs& in, VbiResult& out);
// SETVBV: A the vector's number (1-7), X its high byte, Y its low byte; returns the registers
// and flags the ROM leaves.
void osSetvbv(OsRegs& r);
// The OS's IRQ dispatch of a keyboard IRQ and its keyboard handler, from the IRQ vector to the
// RTI. A, X, Y and the flags come back as interrupted, so nothing returns but a stop: a request
// the service does not implement (another IRQ source pending, a vector not the ROM's), else 0.
const char* osKeyboardIrq();

// ---- input (docs/runtime.md, "Input") ------------------------------------------------------
// The controllers and the keyboard as POKEY, GTIA and PIA give them, kept by the platform (on the
// Amiga, Input.cpp): PORTA (stick 0 in bits 0-3, active low: up, down, left, right; stick 1 in
// bits 4-7), TRIG0 (0 pressed), CONSOL (bits 0-2 active low: START, SELECT, OPTION), KBCODE (the
// last key, with SHIFT $40 and CONTROL $80), SKSTAT (bit 2 clear while a key is held, bit 3
// while SHIFT is), and the keyboard IRQ pending (IRQST bit 6 clear), raised at a key's press while
// IRQEN bit 6 is set.
extern "C" volatile uint8_t rt_in_porta, rt_in_trig0, rt_in_consol, rt_in_kbcode, rt_in_skstat,
    rt_in_irq;

// ---- the chip registers the C services access (chips.cpp) ---------------------------------
// A read of a register chipRead has no value for returns $FF and sets g_chipReadUnknown to its
// address; the service's caller turns it into a stop.
uint8_t chipRead(uint16_t address);
void chipWrite(uint16_t address, uint8_t value);
extern uint16_t g_chipReadUnknown;

// chipRead and chipWrite themselves, inline: chips.cpp defines the two by them, and the OS's VBI
// (vbi.cpp) calls them with constant addresses, which fold each access to one move of its latch
// or input byte. A write latches its value in rt_chip_latch, as the chip entries in entries.s
// do; the input registers read the platform's input state; the rest read as a machine with
// nothing else plugged in, MEASURED on the reference at game-entry through the shadows the OS VBI
// copies them to: POT0-7 $E4, TRIG1-3 1, PORTB $FF (STICK2-3 $0F), the light pen 0.
extern "C" uint8_t rt_chip_latch[0x50];

// The latch's index: GTIA $00-$1F, POKEY $20-$2F, PIA $30-$33, ANTIC $40-$4F; $FF for none.
static inline uint8_t chipLatchIndex(uint16_t a)
{
    switch (a & 0xFF00) {
    case 0xD000: return (uint8_t)(a & 0x1F);
    case 0xD200: return (uint8_t)(0x20 | (a & 0x0F));
    case 0xD300: return (uint8_t)(0x30 | (a & 0x03));
    case 0xD400: return (uint8_t)(0x40 | (a & 0x0F));
    default: return 0xFF;
    }
}

static inline void chipWriteInline(uint16_t a, uint8_t v)
{
    uint8_t i = chipLatchIndex(a);
    if (i != 0xFF)
        rt_chip_latch[i] = v;
    // IRQEN: a source's bit written 0 sets its IRQST bit again, which ends the keyboard's request
    if (a == 0xD20E && !(v & 0x40))
        rt_in_irq = 0;
}

static inline uint8_t chipReadInline(uint16_t a)
{
    if (a >= 0xD200 && a <= 0xD207)
        return 0xE4;                    // POT0-7
    switch (a) {
    case 0xD010:
        return rt_in_trig0;             // TRIG0
    case 0xD011: case 0xD012: case 0xD013:
        return 0x01;                    // TRIG1-3
    case 0xD300:
        return rt_in_porta;             // PORTA
    case 0xD301:
        return 0xFF;                    // PORTB
    case 0xD40C: case 0xD40D:
        return 0x00;                    // PENH, PENV
    case 0xD20F:
        return rt_in_skstat;            // SKSTAT
    case 0xD209:
        return rt_in_kbcode;            // KBCODE
    case 0xD20E:
        return rt_in_irq ? 0xBF : 0xFF; // IRQST: only the keyboard's request
    case 0xD40F:
        return 0x5F;                    // NMIST: the VBI (MEASURED at every VBI on the tapes)
    default:
        g_chipReadUnknown = a;          // no value for it: the caller stops
        return 0xFF;
    }
}

// ---- 16-bit arithmetic: the 68000's mulu.w and divu.w ---------------------------------------
// The link audit admits no 32-bit multiply or divide helper (docs/amiga-build.md).
static inline uint32_t mul16(uint16_t a, uint16_t b) { return (uint32_t)a * b; }
// x mod d, by two divu.w steps (each quotient fits 16 bits)
static inline uint16_t mod16(uint32_t x, uint16_t d)
{
#if defined(__mc68000__)
    uint32_t r = x >> 16;
    __asm__("divu.w %1,%0" : "+d"(r) : "d"(d));
    r = (r & 0xFFFF0000u) | (x & 0xFFFF);
    __asm__("divu.w %1,%0" : "+d"(r) : "d"(d));
    return (uint16_t)(r >> 16);
#else
    return (uint16_t)(x % d);
#endif
}
// x / d for x / d < 65536
static inline uint16_t div16(uint32_t x, uint16_t d)
{
#if defined(__mc68000__)
    __asm__("divu.w %1,%0" : "+d"(x) : "d"(d));
    return (uint16_t)x;
#else
    return (uint16_t)(x / d);
#endif
}

// ---- the sound (sound.cpp, docs/runtime.md "The sound") ----------------------------------
// POKEY's four channels as Paula's four, set at each VBI from the latch. A channel's sound is a
// loop of 8-bit samples played at a period: each sample is the channel's level (0 or 1, at its
// volume) averaged over a window of machine ticks, from the canonical state (POKEY reset, the
// registers written, STIMER at tick 0); the period is the window's length in Paula clocks.
const int kSoundChannels = 4;
const int kSoundLoop = 1024;            // a buffer: poly45 930 samples, a loop 512 at most
const int kSoundNoise = 8192;           // the noise table's samples
const int kSoundGated = 66 * 31;        // a gated noise table's samples: 66 rounds of the gate
// Where the samples are: each channel's two buffers (one is played while the other is built),
// the noise table and the 31 gated tables, contiguous (the platform's chip memory).
struct SoundTarget {
    int8_t* buffer[kSoundChannels][2];
    uint32_t bufferChip[kSoundChannels][2];
    int8_t* noise;
    uint32_t noiseChip;
    int8_t* gated;
    uint32_t gatedChip;
};
extern SoundTarget g_sound;
// How a channel's sound is made (docs/runtime.md, "The sound").
enum SoundShape : uint8_t {
    kShapeSilent = 0,   // volume 0: the samples stay, AUDxVOL 0
    kShapePure,         // AUDC $A0/$E0: a square, its volume in its two samples, AUDxVOL 64
    kShapePoly4,        // $C0: 30 samples, from the first event
    kShapePoly5,        // $20/$60: 62 samples, from the 32nd event
    kShapePoly45,       // $40: 930 samples, from the 32nd event
    kShapeLoop,         // filtered, or faster than Paula: windows averaged, a loop of 128 at most
    kShapeBeat,         // filtered, past 128 windows: a beat loop from STIMER (O13)
    kShapeNoise,        // $80: the noise table (statistical, O12)
    kShapeGated,        // $00: the gated table of the divider's stride mod 31 (statistical, O12)
    kShapeStream,       // volume-only in the frame (O16): its levels over the frame's guest time
};
struct SoundVoice {
    uint32_t chip;          // AUDxLC
    uint16_t words;         // AUDxLEN
    uint16_t period;        // AUDxPER
    uint8_t volume;         // AUDxVOL, 0-64
    uint8_t shape;
    uint16_t m;             // the events' grid steps in a window (1 when a window is an event)
    uint32_t window;        // the machine ticks a sample covers
    uint32_t start;         // the window the first sample covers, from STIMER's tick (a beat
                            // loop: the tick it starts at; a stream: its guest time)
    uint32_t ticks;         // a beat loop's machine ticks (its windows floor((i + 1) T / N) -
                            // floor(i T / N) of them, N = 2 x words), else 0
    const int8_t* samples;
};
struct SoundStats {
    uint32_t updates;       // channel updates
    uint32_t rendered;      // samples rendered at updates
    uint32_t restarts;      // Paula DMA-off windows (Audio.cpp's audioFlush)
    uint32_t waited;        // their raster lines
    uint16_t lines, maxLines;       // raster lines the last and the longest VBI's sound took
};
extern SoundStats g_soundStats;
// The tables, into g_sound's memory (before the guest runs).
void soundInit();
// Main code's write of `audc` to channel ch's AUDC at guest time t (NTSC machine cycles), the
// new value or the latch's volume-only (O16; clock.cpp's rt_sound_audc).
void soundWrite(uint32_t t, uint8_t ch, uint8_t audc);
// Nonzero where the frame may have volume-only (O16): set by soundWrite, by the AUDC entries'
// handler writes into or out of it, and by the update where the next frame starts volume-only;
// the update renders streams only then.
extern "C" uint8_t g_soundVo;
// POKEY's latch (AUDF1, AUDC1 ... AUDF4, AUDC4, AUDCTL): the four channels after it, a channel
// volume-only in the frame a stream of soundWrite's writes from guest time after the last update
// to the frame's end (g_vbiFold); the bit of each channel whose voice changed is set in
// `changed`. Called right after the VBI's fold (g_guest the next frame's start). 0, or a loud
// stop's text.
const char* soundUpdate(const uint8_t* pokey, SoundVoice v[kSoundChannels], uint8_t& changed);
// A channel's divider in machine ticks, as POKEY counts it (the pair's AUDF for a joined high
// half), and whether it runs at 1.79 MHz.
uint32_t soundDivider(const uint8_t* pokey, int ch, bool& fast);
// The Paula period of `ticks` machine ticks: round(ticks x 3546895 / 1789772.5), 0 past 33,069;
// on an NTSC display (g_soundNtsc, the platform's, set before the sound starts) 2 x ticks, 0 past
// 32,767.
uint16_t soundPeriod(uint32_t ticks);
// The Paula period of `windows` windows over `ticks` machine ticks: round(ticks x 3546895 /
// 1789772.5 / windows), on NTSC round(2 x ticks / windows).
uint16_t beatPeriod(uint32_t ticks, uint16_t windows);
extern uint8_t g_soundNtsc;

// ---- guest time (clock.cpp, docs/translator-design.md T16) --------------------------------
// NTSC machine cycles: an integer and a 16-bit fraction.
struct GuestTime {
    uint32_t cyc;
    uint16_t frac;
};
// Guest time at a5 = 0, and the current K (machine cycles per counted cycle, x 65536).
extern GuestTime g_guest;
extern uint32_t g_k16;
// The guest time the last VBI's fold reached, before an unpaced VBI set it to real time: the
// frame's end, for the sound's streams (O16).
extern uint32_t g_vbiFold;
// c counted cycles at K (k16 = K x 65536), exact.
GuestTime timeScale(int32_t c, uint32_t k16);
GuestTime timeAdd(GuestTime a, GuestTime b);
// The guest time of a clock access: a5 and the d6 of its entry.
GuestTime guestTime(uint32_t a5, uint16_t d6);
void clockFold(uint32_t a5, uint32_t k16);
uint8_t clockVcount(GuestTime t);
uint8_t clockRandom(GuestTime t);
void polyInit();
extern "C" uint8_t rt_poly17[16385];
// Whether a row waited lately (the unpaced rule, clock.cpp's rt_clock_vbi): for the host tests.
void clockSetPaced(bool paced);
// Whether a row waited in the last 4 VBIs: guest time is paced by the rows, not real time.
bool clockPaced();
// The pacing's counts, for the checks (make test-amiga).
// The pacing rows (translator/hle.py WAIT_ROW): alley, rooms, title, fishbowl.
const int kPaceRows = 4;
struct PaceStats {
    uint32_t waits[kPaceRows];      // the waits called per row
    uint32_t spins[kPaceRows];      // of them, those that found guest time ahead and spun
    uint32_t dropped[kPaceRows];    // NTSC cycles of lag dropped past one frame (O10)
    uint32_t entered[kPaceRows];    // the waits that found no row had waited for 4 VBIs
    uint32_t calls66ba;     // alley turns that read VCOUNT $41
    uint32_t unpaced;       // VBIs that set guest time to real time (no row waits)
    uint32_t randoms, vcounts, wsyncs;      // the clock accesses of guest code
    uint32_t lastWait;      // real time at the last wait, its cycles (the boot check's bound)
    // T16 point 7, the paced screens' rates: per row, over the stretches between two waits of the
    // row with no other row's wait and no unpaced VBI between them, the real time, the guest time
    // the code ran (NTSC machine cycles, the dropped lag left out), the passes counted in them
    // (alley, rooms and fishbowl; the title's pass makes no runtime call), and the alley's $66BA
    // calls
    uint32_t rateReal[kPaceRows], rateGuest[kPaceRows], ratePasses[kPaceRows], rate66ba;
};
// The passes counted (alley, rooms, title, fishbowl): the alley's in rt_clock_alley, the rooms'
// and the fishbowl's in entries.s's rt_hle_pace_room and rt_hle_pace_fishbowl, once a pass
// each; none for the title.
extern "C" uint32_t rt_passes[kPaceRows];
// The alley hook's frame (clock.cpp, entries.s): the $41 window [lo, hi), the first count whose
// next window it is, the frame's first count c0 and its time past the frame's start r0 (16.16),
// in a5's counts.
struct AlleyFrame {
    int32_t lo, hi, from, c0;
    uint32_t r0;
};
extern "C" AlleyFrame rt_alley_frame;
extern PaceStats g_pace;
extern GuestTime g_realAtDelivery;

// ---- real time (the platform's: RealTime.cpp on the Amiga) -------------------------------
// In NTSC machine cycles since the takeover; callable with the VBI masked or not.
GuestTime realNow();
// A wait's spin (clock.cpp): its target, and whether it has not reached it yet.
extern GuestTime g_spinTo;
extern uint8_t g_spinning;
// Set by the delivery while the deferred VBI runs, and while a DLI handler runs (entries.s).
extern "C" uint8_t g_inVbi;
extern "C" uint8_t g_inDli;

// ---- the presenter (present.cpp, docs/runtime.md "The presenter") --------------------------
// Atari scanlines 8-247 as Amiga lines g_presentTop to g_presentTop + 239, one slot of three
// 42-byte bitplanes each: Atari pixels 24-359 (frame x), the normal playfield's 32-351 in bytes
// 1-40. The top is the display's (the platform sets it before the first frame): on PAL line 44,
// lines 44-283; on NTSC line 22, lines 22-261 (line 262, its last, does not show; the screens show nothing on Atari
// scanlines 8-30, MEASURED on every reference frame state, and sprite DMA has fetched its control
// words by line 20).
const int kPresentFirst = 8;
const int kPresentLines = 240;
const uint16_t kPresentTopPal = 44, kPresentTopNtsc = 22;
extern uint16_t g_presentTop;
const int kPresentBytes = 42;
const int kPresentPlane = kPresentLines * kPresentBytes;
// A copper list's own planes on the direct path (O19): the slots of its frame's HSCROL lines, in
// order, packed, at most this many (MEASURED: at most 48 on the reference frame states, the
// alley's clotheslines); more is a stop. On the copy path they hold every slot.
const int kPresentOwnLines = 64;
const int kPresentOwnPlane = kPresentOwnLines * kPresentBytes;
// The colours the copper sets: 0 COLBK, 1-4 COLPF0-3, 5 mode 2's foreground (the playfield's
// COLOR00-05), then the sprites' (present.cpp's kColourReg): 6 COLPM0 and 7 COLPM1 (sprites 0
// and 1), 8 COLPM2 and 9 COLPM3 (sprites 2 and 3), 10, 11, 13 and 14 the missiles' (sprites 4-7),
// 12 COLPM2 and 15 COLPM3 (a double-width player's right half).
const int kPresentPfColours = 6;
const int kPresentColours = 16;
const int kPresentMaxDli = 32;
const int kPresentCopperWords = 4096;
// Three copper lists: the copper runs the one COP1LC held at the last vertical blank, COP1LC may
// already hold the next, and the presenter builds into the third.
const int kPresentLists = 3;
const int kPresentMaxChanges = 256;
// Players and missiles on the eight sprites: per copper list, a block per sprite of SPRxPOS,
// SPRxCTL, two data words for each of the 240 scanlines, and the two end words.
const int kPresentSprites = 8;
const int kPresentSpriteWords = 2 + 2 * kPresentLines + 2;
// Main code's HPOS and SIZE writes a frame holds (MEASURED: at most 104, random-121).
const int kPresentPmWrites = 255;
// Where the presenter writes (O19): the planes it converts into (three of kPresentPlane bytes,
// contiguous); each copper list's own planes (three of ownLines x kPresentBytes); the copper
// lists and their sprites, chip memory; with their chip addresses (the platform's). On the direct
// path (ownLines kPresentOwnLines, a machine without fast memory) the converted planes are chip
// memory and every list shows them but on its HSCROL lines, which its own planes hold. On the copy
// path (ownLines kPresentLines, the converted planes in fast memory) a list shows only its own
// planes, every slot in place, and planesChip is no chip address.
struct PresentTarget {
    uint8_t* planes;
    uint8_t* listPlanes[kPresentLists];
    uint32_t listPlanesChip[kPresentLists];
    uint16_t* copper[kPresentLists];
    uint32_t copperChip[kPresentLists];
    uint16_t* sprites[kPresentLists];   // kPresentSprites blocks of kPresentSpriteWords each
    uint32_t spritesChip[kPresentLists];
    uint32_t planesChip;
    uint16_t ownLines;
};
extern PresentTarget g_present;
// An HPOS or SIZE write by main code, taking effect from scanline `line`.
struct PresentPmWrite {
    uint8_t line, reg, value;           // reg: the latch's index, $00-$0C
};
// Main code's colour writes (COLPM0-3, COLPF0-3, COLBK) a frame holds: a register's changes, at
// most one a line (MEASURED: the Oops! loops change COLPF2 on up to every line, 240).
const int kPresentColWrites = 512;
const int kPresentColRegs = 9;          // the latch's $12-$1A
typedef PresentPmWrite PresentColWrite; // reg: the latch's index, $12-$1A
// A DLI handler as the timing model runs it (present.cpp, docs/runtime.md "The DLIs"), in
// steps: a run of cycles that may span a line's drawing point and its end (the A500's cycles
// between two writes), an instruction, a write to the latch's register `reg`, a WSYNC write,
// each of `cycles` cycles; and a jump, a register code outside the DLIs changed since the last
// DLI (the latch against the registers the frame's steps leave), which takes effect from the
// line after the DLI's.
const uint8_t kStepRun = 0, kStepInsn = 1, kStepWrite = 2, kStepWsync = 3, kStepJump = 4;
const uint8_t kStepCompact = 0x80;
struct PresentStep {
    uint8_t kind, reg, value, cycles;
    // Compact writes share the value byte. The first word is the tagged elapsed cycle at
    // the end of the store. The last byte carries the register and the indexed-store flag.
    bool compact() const { return kind & kStepCompact; }
    uint8_t writeReg() const { return compact() ? (uint8_t)(cycles & 0x7F) : reg; }
};
inline bool presentTimingChanged(uint32_t diff, const PresentStep& step)
{
    const uint32_t valueMask = __BYTE_ORDER__ == __ORDER_BIG_ENDIAN__ ? 0x0000FF00 : 0x00FF0000;
    return diff && ((diff & ~valueMask) || step.writeReg() == 0x40 || step.writeReg() == 0x44);
}
const int kPresentPokeLimit = 32;  // translator/emit.py bounds each generated store stream
// A DLI's steps, and the machine cycle of its scanline its first step starts at.
struct PresentDli {
    uint16_t first, n;
    uint8_t x0;
    uint8_t notedFirst;         // first collision index, for replay into the same buffer
};
struct PresentDliIdentity {
    uint32_t timing, record;   // zero when the replay cache cannot identify the steps
};
// The A500's DLIs start at a nominal cycle: the NMI at cycle 14 of the DLI's scanline, its 7
// cycles and the OS's dispatch (BIT NMIST, BPL, JMP (VDSLST)), 11 (docs/runtime.md, "The DLIs").
const uint8_t kPresentDliX0 = 14 + 7 + 11;
const int kPresentDliSteps = 1536;
const int kPresentNoted = 255;      // nnoted's byte
// A frame's registers: the chip latch as the VBI's delivery left it, or before the frame's first
// DLI when that comes first (a DLI preempts the deferred VBI and the presenter); the DLIs'
// steps; and main code's HPOS and SIZE writes, in order. Two: the frame being collected
// (rt_present_cur) and the one presented.
struct PresentInput {
    uint8_t top[0x50];
    uint8_t regs[0x50];         // the latch as the top and the steps so far leave it (the jumps')
    PresentDli dli[kPresentMaxDli];
    PresentStep step[kPresentDliSteps];
    uint16_t nsteps;
    uint16_t at;                // the running DLI's cycles: its last step's end
    uint8_t dlis;
    uint8_t topTaken;           // top holds the frame's registers
    uint8_t npm;
    uint8_t pmOver;             // more than kPresentPmWrites: the presenter stops
    uint8_t stepOver;           // more than kPresentDliSteps: the presenter stops
    uint8_t shown;              // the display has begun: a DLI ran or main code wrote at its lines
    PresentPmWrite pm[kPresentPmWrites];
    uint16_t frame;             // counts the inputs begun (presentRestart): the frame's identity
    // the steps the collision model reads (collide.cpp, frameScan): the writes of HPOS and SIZE,
    // and the writes and jumps of DMACTL, GRACTL and PMBASE, by index; past kPresentNoted it
    // reads every step
    uint8_t nnoted;
    uint8_t notedOver;
    uint16_t noted[kPresentNoted];
    // main code's colour writes in the display, in line order (presentColWrite): each a change of
    // its register, at most one a line; colAt each register's last (-1 none); colPast once main
    // code's guest time has passed the display's end
    uint16_t ncol;
    uint8_t colOver;            // more than kPresentColWrites: the presenter stops
    uint8_t colPast;
    int16_t colAt[kPresentColRegs];
    PresentColWrite col[kPresentColWrites];
    PresentDliIdentity dliIdentity[kPresentMaxDli];
    uint8_t keptDlis;           // number of completed descriptors at the buffer's last restart
    // the table range (T17 point 1, entries.s's rt_dli_table): DLIs tabLo up to tabHi hold the
    // records of counter values k + tabBase, laid out from tabLo's first step and index, as the
    // table batches wrote them; tabStale the values whose record changed since. A DLI appended
    // otherwise cuts it (presentTableCut), a table change empties it.
    uint8_t tabLo, tabHi;
    int8_t tabBase;
    uint32_t tabStale;
    // set at the buffer's swap: g_tabSeq when its DLIs are all the range's from step 0 and none
    // stale, so that two frames with the same nonzero tabSeq and tabBase hold the same DLIs'
    // descriptors, identities and steps; else 0
    uint32_t tabSeq;
};
// counts every change of a table record (dlieval.cpp's refill) and of the table; never 0
extern uint32_t g_tabSeq;
// A DLI appended at index `k` other than from a table's record: the table range ends before it.
inline void presentTableCut(PresentInput& c, uint8_t k)
{
    if (k < c.tabHi)
        c.tabHi = k;
}
extern PresentInput g_presentIn[2];
// The frame being collected's input: entries.s's dli_record appends its steps there, at the
// offsets present.cpp checks.
extern "C" PresentInput* rt_present_cur;
// Advances when the collecting frame restarts or its top changes for collision purposes.
extern uint32_t g_presentCollisionGeneration;
inline PresentInput& presentCollecting()
{
    return *rt_present_cur;
}
struct PresentStats {
    uint32_t frames;            // frames presented
    uint32_t converted;         // slots converted
    uint16_t changes;           // colour changes in the last frame, the top's included
    uint16_t dlis;              // DLI requests in the last frame's copper list
    uint16_t copperWords[kPresentLists];
    uint16_t shown;             // the copper list last shown (the platform sets it)
    uint16_t built;             // 1 when the last call built a list, 0 when it changed nothing
    uint32_t unchanged;         // the frames that changed nothing
    uint16_t lines, maxLines;   // raster lines the last and the longest frame took (the platform's)
    uint32_t recoloured;        // the frames that changed only colours: the copper list alone
    uint16_t spriteLines;       // the last frame's sprite lines with data, over all sprites
    uint16_t positions;         // its SPRxPOS moves in the display
    uint16_t lineMoves;         // the most MOVEs after one WAIT in the display, in its copper list
    uint16_t steps, bands;      // its DLI steps, and the register changes they placed
    uint32_t spritesKept;       // the builds whose sprite blocks stayed (their inputs unchanged)
    uint32_t placed, placedKept;    // the DLIs timed and placed, and those whose bands were kept
    uint32_t placedFrames;          // the placements whose frame was the last's: its bands left
};
extern PresentStats g_presentStats;
extern uint32_t g_copperPatched;
// The last frame's colour changes, as the copper list makes them: from Atari scanline `line`
// on, the colour bytes of the six indexes (for the checks).
struct PresentChange {
    alignas(4) uint8_t colour[kPresentColours];     // copied as longs
    uint8_t line;
};
extern PresentChange g_presentChanges[kPresentMaxChanges];
// At the vertical blank: the frame collected so far is the one to present, and the next starts.
void presentSwap();
// Builds the frame presentSwap froze into copper list `list` (0-2) and the planes, with the
// guest memory as it is now; returns a loud stop's text, or 0. A frame that changes nothing
// builds nothing (PresentStats.built 0), and the list on show stays.
const char* presentFrame(int list);
// Prepare the walk, sprite words and conversion work with VERTB masked. The Copper and
// conversions can run with VERTB enabled once the walk and frozen input are ready.
const char* presentBuild(int list);
const char* presentCopper();
void presentConvert();
bool presentReady();
// A stop while the presenter runs cancels publication and any remaining conversions.
void presentAbort();
// At a vertical blank while the presenter still runs: the frame collected so far is dropped,
// and the next starts.
void presentRestart();
// The frame's registers: at the end of the VBI's delivery and before a DLI's handler, the first
// of them takes the latch (entries.s).
extern "C" void rt_present_top();
// A DLI's handler begins, at cycle x0 of its scanline: the registers changed since the last
// DLI become its jumps. rt_present_dli_begin is the A500's, at kPresentDliX0 (entries.s).
void presentDliBegin(uint8_t x0);
extern "C" void rt_present_dli_begin();
// A step of the running DLI's handler, `at` cycles after its start (a gap since the last step
// becomes a run).
void presentDliStep(uint16_t at, uint8_t kind, uint8_t reg, uint8_t value, uint8_t cycles);
// Finish the compact writes already emitted into the collecting input at nsteps.
void presentDliPokes(PresentStep* end, bool notes);
// A timed write in a DLI's handler (entries.s): `end` the handler's cycles at the instruction's
// end; `w` its cycles << 16 | the latch's index << 8 | the value, index $4A for WSYNC.
extern "C" void rt_present_dli_w(uint32_t end, uint32_t w);
// A DLI's indexed chip store (rt_chip_wx_t): `end` as rt_present_dli_w's, `addr` the guest's.
extern "C" void rt_present_dli_wx(uint32_t end, uint32_t addr);
// The DLI's handler has returned.
extern "C" void rt_present_dli();
// The copper list requests a copper interrupt at each DLI's scanline for its handler (the
// default, and the host checks'); false where the handlers run as band generators instead
// (dlieval.cpp, docs/translator-design.md T17). The platform sets it before each build.
extern bool g_presentDliIrq;
// Copper list `list`'s DLI scanlines, as its build made them: their count, and lines[] (0 for
// the blank list, -1).
int presentListDlis(int list, const uint8_t*& lines);
// A main-code HPOS or SIZE write (reg $00-$0C) into the frame being collected, by an
// instruction that starts at machine cycle `cycle` of scanline `line`.
void presentPmWrite(int line, int cycle, uint8_t reg, uint8_t value);
void presentColWrite(int line, int cycle, uint8_t reg, uint8_t value);
// An HPOS or SIZE write by the deferred VBI: the frame's top, if a DLI has taken it already
// (else the latch is taken at the delivery's end).
void presentPmVbi(uint8_t reg, uint8_t value);
// PM stores mark their scanline and identify the last row marked before a store.
const int kPresentPmPages = 5, kPresentPmRowBytes = 32;
extern "C" uint8_t rt_pm_rows[kPresentPmPages][kPresentPmRowBytes];
extern "C" uint8_t rt_pm_pages;
extern "C" int16_t rt_pm_pending;
// The collision model's copy of the marks drained from rt_pm_rows by the presenter.
extern uint8_t g_collidePmRows[kPresentPmPages][kPresentPmRowBytes];
// The runtime wrote guest memory that may be PM memory (SIOV): check every PM row.
void presentPmMemory();
// A pacing wait (clock.cpp): PM memory as main code's pass left it, which the next build's
// sprites read (its changes marked), so that a frame shows no redraw in part.
void presentPmWait();
// Main code's store into screen byte `addr` at frame position `pos` (keep.cpp), before it lands:
// each mode line of the last walk that shows the byte and that ANTIC has fetched (its first
// scanline's cycle 28 at or before pos) keeps its screen bytes as of now, once a frame, for the
// frame being collected, whose build converts the line from them; a byte no unkept line shows is
// done for the frame (keepDone).
void presentScreenStore(uint16_t addr, uint16_t pos);
// Whether a mode line of the last walk that shows screen byte `addr` has not kept its bytes in
// this frame (else a store to it keeps nothing, and needs no time).
bool presentScreenShown(uint16_t addr);
// An HPOS or SIZE write (entries.s, PMLATCH): `regval` is the register's index << 8 | the value.
extern "C" void rt_present_pm(uint32_t a5, uint32_t regval);
extern "C" void rt_present_col(uint32_t a5, uint32_t regval);
// The timing model: DLI steps s[0..n) from scanline `line` at cycle x0, with DMACTL and HSCROL
// as given (the steps' writes change them): each step's scanline and first cycle (a run's
// first part's) into lines[] and cycles[]. Returns a loud stop's text, or 0.
const char* presentTimeDli(int line, int x0, const PresentStep* s, int n, uint8_t& dmactl,
                           uint8_t& hscrol, uint16_t* lines, uint8_t* cycles);
// The walk's lines, as the presenter's walk would find them (for the host checks): each
// scanline's display-list instruction (0-261), whether the line fetched it, and the DLIs'
// scanlines.
void presentWalkLines(const uint8_t* ir, const uint8_t* fetched, const uint8_t* dliLines, int n);
// HPOS and SIZE by scanline, for the collision model: a register's values from the line each
// takes effect; and the frame's DMACTL, GRACTL and PMBASE from the line each takes effect, from
// its top and its DLIs' steps at the presenter's last walk's lines.
struct PmSeg {
    uint8_t from, value;
};
struct PmDma {
    uint8_t from, dmactl, gractl, pmbase;
};
// Builds frame `in`'s segments and DMA list; returns a loud stop's text, or 0.
const char* presentPmBegin(const PresentInput& in);
// Register `reg`'s (0-12: HPOSP0-3, HPOSM0-3, SIZEP0-3, SIZEM) segments, at least one, the
// first from line 8; and the DMA list, at least one entry, the first from line 8.
const PmSeg* presentPmSegs(int reg, int& n);
const PmDma* presentPmDmas(int& n);
// The bands presentPmBegin placed, its line, register and value each (tests/place_cache_diff.py).
const uint8_t* presentPmBands(int& n);

// ---- the access log (accesses.cpp, docs/runtime.md "The access log") ------------------------
// Main code's keeps and PM stores, appended by entries.s's rt_keep and rt_pm_store before the
// store lands, with the VBI masked: a5, the guest address, the byte the store replaces, the kind.
struct AccessEntry {
    uint32_t a5;
    uint16_t addr;
    uint8_t before;
    uint8_t kind;                   // kAccessKeep or kAccessPm
};
static_assert(sizeof(AccessEntry) == 8, "entries.s appends 8-byte entries");
const uint8_t kAccessKeep = 0, kAccessPm = 1;
const int kAccessMax = 256;          // a full log is resolved (rt_access_full)
extern "C" AccessEntry rt_alog[kAccessMax];
extern "C" AccessEntry* rt_alog_end;
// Each logged store's call, in order, with memory as of the store; the log then empty. Called
// with the VBI masked, in main code or at the VBI's fold, before anything that reads what the
// calls leave or moves a5's counts.
// interrupted: in an interrupt, which holds the last entry while its store has not landed
void accessResolve(bool interrupted);
// Each of the n entries' scanline and cycle in its NTSC frame, as clockLine(a5, 0) finds them
// (clock.cpp): the line's low byte, its high bit, the cycle.
struct AccessLine {
    uint8_t line, high, cycle;
    int full() const { return line | high << 8; }
};
void accessLines(const AccessEntry* e, int n, AccessLine* out);
inline void accessResolved()
{
    if (rt_alog_end != rt_alog)
        accessResolve(g_inVbi || g_inDli);
}
struct AccessStats {
    uint32_t resolved, resolutions; // entries resolved, and the resolutions that had any
    uint32_t held;                  // the resolutions that held the last entry (its store ahead)
};
extern AccessStats g_alogStats;

// ---- the collision model (collide.cpp, docs/runtime.md "Collisions") ------------------------
// The player-player and missile-player registers (P0PL-P3PL, M0PL-M3PL) as GTIA accumulates
// them over the scanlines ANTIC draws between HITCLR and the read, from the frame being collected
// (the presenter's input) and PM memory as ANTIC fetched it. Lines are the guest time's scanline
// in its NTSC frame, and a main-code access's cycle is its instruction's first.
// A store into PM memory ($A300-$A7FF) by main code at scanline `line`, before it lands:
// collideMark(addr), collideAt(line), then collideKeep(addr).
void collideStore(uint16_t addr, int line);
// Main code is at scanline `line` (a PM store's, from the access log).
void collideAt(int line);
// A store into PM byte `addr`: its page in rt_coll_dirty and rt_pm_pages, its row in rt_pm_rows,
// and the byte's index in rt_pm_pending (the VBI may come before the store lands).
void collideMark(uint16_t addr);
// A logged store into PM byte `addr` at scanline `line` (accesses.cpp): collideStore's.
inline void collideLogged(uint16_t addr, int line) { collideStore(addr, line); }
// A store into PM memory at the scanline of the last access, before it lands: a byte ANTIC
// has fetched this frame is kept as fetched, once a frame.
void collideKeep(uint16_t addr);
// Guest memory written natively (SIOV's sectors): every PM page's rows are found again.
void collideMemory();
// HITCLR by an instruction that starts at machine cycle `cycle` of scanline `line`.
void collideClear(int line, int cycle);
// A read of collision register `reg` (GTIA $08-$0F) by an instruction that starts at `cycle` of
// `line`: its value; a loud stop's text in `why`, else 0.
uint8_t collideRead(uint8_t reg, int line, int cycle, const char*& why);
// At the vertical blank, before presentSwap: the rest of the frame collected; then the next
// starts. Returns a loud stop's text, or 0.
const char* collideFrame();
void collideTitleWait();       // collision latches are unread from the title wait to HITCLR (T9)
// Called first at each access above and at collideFrame (line 262), with the access's scanline
// and cycle: the platform's evaluation of the DLIs before it (dlieval.cpp, T17); 0 on the host.
extern void (*g_collideBefore)(int line, int cycle);

// ---- the DLIs as band generators (dlieval.cpp, docs/translator-design.md T17) ---------------
// Whether DLI handler `handler` (a guest address) runs as its band generator.
bool dliEvaluates(uint16_t handler);
// Whether the collision model reads step s (PresentInput.noted).
bool presentNoted(const PresentStep& s);
// At the vertical blank: the new frame's DLIs, those of copper list `list` (-1: none).
void dliEvalBegin(int list);
// The DLIs before an access at cycle `cycle` of scanline `line` (262: all) are evaluated.
void dliEvalTo(int line, int cycle);
extern uint32_t g_dliEvaluated;
// Of those, the DLIs replayed from the cache (T17 point 5), and with DLI_CACHE_CHECK the
// replays checked against the handler's run and those that differed.
extern uint32_t g_dliReplayed, g_dliChecked, g_dliCheckBad;
// Of those, the table handlers' DLIs (T17 point 1), the records they filled again, and with
// DLI_TABLE_CHECK those checked against the handler's run and those that differed.
extern uint32_t g_dliTabled, g_dliRefilled, g_dliTableChecked, g_dliTableBad;
extern uint32_t g_dliSealChecked, g_dliSealBad, g_dliSeals[3];     // DLI_TABLE_CHECK: placeDlis' tabSeq
// A main-code store into the DLIs' read set at guest address addr (keep.cpp): the table records
// that read the byte are filled again, in this frame and the next (T17 point 1).
void dliTableStore(uint16_t addr);
// Every table record filled again: guest memory written outside main code's stores (SIOV).
void dliTableMarkAll();
// The scanline and cycle of the guest time at a5 - d6 in its NTSC frame (clock.cpp).
void clockLine(uint32_t a5, uint16_t d6, int& line, int& cycle);

// ---- the keeps (keep.cpp, docs/translator-design.md T17 point 4) -----------------------------
// A frame position: the scanline from the VBI that starts the frame (line 248) times 128, plus
// the cycle.
inline uint16_t keepPos(int line, int cycle)
{
    return (uint16_t)(((line >= 248 ? line - 248 : line + 14) << 7) + cycle);
}
// The bytes a store keeps, but the screen bytes done for the frame: a bit a byte, bit a & 7 of
// byte a >> 3 (entries.s's rt_keep).
extern "C" uint8_t rt_keep_map[0x2000];
// The maps from the translator's tables, before the guest runs: 0, or why the runtime cannot run.
const char* keepInit();
// Main code's store into guest byte `addr` at `line` and `cycle`, before it lands: false, and
// nothing done, if the byte needs a keep and the list is full (then the DLIs before it are due).
// `line` and `cycle` become the store's position, never before the frame's last keep's.
bool keepStore(uint16_t addr, int& line, int& cycle);
// A logged keep (accesses.cpp): main code's store into `addr` at `line` and `cycle`, before it
// lands, as rt_keep_store makes it.
void keepLogged(uint16_t addr, int line, int cycle);
// Whether the DLIs' read set holds `addr`.
bool keepReads(uint16_t addr);
// Screen byte `addr` needs no keep for the rest of the frame (rt_keep skips it).
void keepDone(uint16_t addr);
// Before the DLI of scanline `line`: memory as of its start, by the kept bytes.
void keepSwapTo(int line);
// After the DLIs evaluated: memory as main code left it.
void keepSwapOut();
// The frame's first `next` DLIs are evaluated, memory as main code left it (dliEvalTo): the
// kept bytes no later DLI needs are dropped.
void keepEvaluated(int next);
// The first store kept in the frame after the start of the DLI of `line`: its scanline and cycle,
// false if none.
bool keepAfter(int line, int& storeLine, int& storeCycle);
// At the vertical blank, after the frame's DLIs: the next frame's keeps start, its DLIs those of
// scanlines `lines` (n of them, in order).
void keepFrame(const uint8_t* lines, int n);
struct KeepStats {
    uint32_t calls;                 // rt_keep_store's calls
    uint32_t kept;                  // read-set bytes kept
    uint32_t back;                  // kept bytes put back for a DLI
    uint32_t rows;                  // mode lines kept as fetched
};
extern KeepStats g_keepStats;
// rt_pm_store's state (entries.s): the a5 at which guest time reaches the next scanline (0 after
// a fold, which moves a5), and the last PM row ANTIC has fetched in the frame, -1 for none.
extern "C" uint32_t rt_coll_next;
extern "C" int16_t rt_coll_row;
struct CollideStats {
    uint32_t reads, clears, late;   // collision reads, HITCLRs, PM bytes kept as fetched
    uint32_t lines;                 // scanlines tested with a player on them (a candidate pair)
    uint16_t frameLines, maxFrameLines;     // raster lines collideFrame took (the platform's)
};
extern CollideStats g_collideStats;
