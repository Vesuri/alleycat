// The Amiga program (docs/runtime.md): the user's ATR through DOS and its SHA-256 check (O8),
// the guest memory and the OS's cold start, the takeover, then the translated boot from the
// boot record's run address. Guest code leaves only through a named stop, the user's quit
// included (the left mouse button); the program then gives the machine back and reports it.
//
// The argument QUITAFTER=n quits at the n-th vertical blank, for the checks.
//
// Return codes: 0 after a quit; 20 when the ATR is missing or not the pinned disk, or the
// machine cannot be taken; 10 after any other stop.

#include <proto/dos.h>
#include <proto/exec.h>
#include <dos/dos.h>
#include <exec/memory.h>

#include "runtime.h"
#include "Takeover.h"

struct DosLibrary* DOSBase = 0;

static const char* const kAtrName = "AlleyCat.atr";

extern "C" int _start();

// ---- output ------------------------------------------------------------------------------
// Each line goes to Output(). When that is not the shell's window (the launchers send it to
// out.txt) a refusal's or a stop's lines go to the shell's console as well ("*"), so that a
// windowed run shows why it ended; a quit's report does not.
static char s_line[256];
static uint16_t s_len = 0;
static bool s_show = true;
static BPTR s_console = 0;

static void out(const char* s)
{
    while (*s && s_len < sizeof s_line - 1)
        s_line[s_len++] = *s++;
}
static void outHex(uint32_t v, int digits)
{
    out("$");
    for (int i = digits - 1; i >= 0; i--) {
        char c[2] = {"0123456789ABCDEF"[(v >> (4 * i)) & 15], 0};
        out(c);
    }
}
static void flush()
{
    s_line[s_len++] = '\n';
    BPTR o = Output();
    Write(o, s_line, s_len);
    if (s_show && !(o && IsInteractive(o))) {
        if (!s_console)
            s_console = Open((CONST_STRPTR) "*", MODE_OLDFILE);
        if (s_console)
            Write(s_console, s_line, s_len);
    }
    s_len = 0;
}

static const char* stopName(uint16_t kind)
{
    switch (kind) {
    case kStopReturned: return "the entry label returned";
    case kStopSite: return "a stop site ran";
    case kStopDispatch: return "an indirect transfer outside the traced targets";
    case kStopStack: return "a store into the stack page through a pointer";
    case kStopCode: return "a code write that changes an opcode";
    case kStopBrk: return "BRK";
    case kStopEntry: return "not built yet:";
    case kStopService: return "a service stopped:";
    case kStopAccess: return "no register:";
    case kStopQuit: return "quit:";
    default: return "unknown";
    }
}

static void report(uint16_t kind)
{
    out("AlleyCat: stop: ");
    out(stopName(kind));
    if (rt_stop.name) {
        out(" ");
        out(rt_stop.name);
    }
    if (rt_stop.guestAddr) {
        out(kind == kStopAccess ? " at guest address " : " at guest ");
        outHex(rt_stop.guestAddr, 4);
    }
    if (rt_stop.nativePc) {
        // A stop from the VBI records the instruction it interrupted, not a call.
        const char* n = rt_stop.name ? rt_stop.name : "";
        bool vbi = kind == kStopQuit || (n[0] == 't' && n[1] == 'h' && n[2] == 'e' &&
                                         n[3] == ' ' && n[4] == 'V' && n[5] == 'B');
        out(vbi ? ", interrupted at .text+" : ", called from .text+");
        outHex(rt_stop.nativePc - (uint32_t)&_start, 6);
    }
    flush();
    const uint32_t* r = rt_stop.regs;
    out("AlleyCat: A=");
    outHex(r[0] & 0xFF, 2);
    out(" X=");
    outHex(r[1] & 0xFFFF, 4);
    out(" Y=");
    outHex(r[2] & 0xFFFF, 4);
    out(" S=");
    outHex(r[12] - (uint32_t)rt_guest - 0x0101, 4);
    out(" vblanks=");
    outHex(g_vbiCount, 8);
    flush();
    // the display's standard (Takeover.cpp): the presenter's top line and the frame's lines
    out(g_ntsc ? "AlleyCat: display: ntsc top=" : "AlleyCat: display: pal top=");
    outHex(g_presentTop, 4);
    out(" lines=");
    outHex(g_frameLines, 4);
    flush();
    // the pacing (T16): waits, spins and dropped lag per row (alley, rooms, title)
    out("AlleyCat: pace: guest=");
    outHex(g_guest.cyc, 8);
    out(" real=");
    outHex(realNow().cyc, 8);
    for (int k = 0; k < 3; k++) {
        out(k ? " " : " waits=");
        outHex(g_pace.waits[k], 6);
    }
    for (int k = 0; k < 3; k++) {
        out(k ? " " : " spins=");
        outHex(g_pace.spins[k], 6);
    }
    for (int k = 0; k < 3; k++) {
        out(k ? " " : " dropped=");
        outHex(g_pace.dropped[k], 8);
    }
    out(" $41=");
    outHex(g_pace.calls66ba, 6);
    out(" lastwait=");
    outHex(g_pace.lastWait, 8);
    out(clockPaced() ? " paced=1" : " paced=0");
    flush();
    // the paced screens' rates (T16 point 7): per row (alley, rooms, title) the real and guest
    // time of its stretches between waits, in NTSC machine cycles, and their passes; the alley's
    // $66BA calls in them
    out("AlleyCat: rate:");
    for (int k = 0; k < 3; k++) {
        out(k == 0 ? " alley real=" : k == 1 ? " room real=" : " title real=");
        outHex(g_pace.rateReal[k], 8);
        out(" guest=");
        outHex(g_pace.rateGuest[k], 8);
        out(" passes=");
        outHex(g_pace.ratePasses[k], 6);
    }
    out(" $41=");
    outHex(g_pace.rate66ba, 6);
    flush();
    // input: the keyboard IRQs delivered, and the input state at the stop
    out("AlleyCat: input: keys=");
    outHex(g_keyIrqs, 6);
    out(" porta=");
    outHex(rt_in_porta, 2);
    out(" trig0=");
    outHex(rt_in_trig0, 2);
    out(" consol=");
    outHex(rt_in_consol, 2);
    out(" kbcode=");
    outHex(rt_in_kbcode, 2);
    flush();
    out("AlleyCat: clock: unpaced=");
    outHex(g_pace.unpaced, 6);
    out(" random=");
    outHex(g_pace.randoms, 6);
    out(" vcount=");
    outHex(g_pace.vcounts, 6);
    out(" wsync=");
    outHex(g_pace.wsyncs, 6);
    flush();
    // the presenter and the DLIs: frames presented, slots converted, the DLIs placed and those
    // whose bands were kept, DLIs delivered, the last frame's DLI requests and colour changes,
    // and the VERTBs that came while the deferred VBI or the presenter still ran
    out("AlleyCat: present: frames=");
    outHex(g_presentStats.frames, 6);
    out(" unchanged=");
    outHex(g_presentStats.unchanged, 6);
    out(" recoloured=");
    outHex(g_presentStats.recoloured, 6);
    out(" converted=");
    outHex(g_presentStats.converted, 6);
    out(" sprites-kept=");
    outHex(g_presentStats.spritesKept, 6);
    out(" placed=");
    outHex(g_presentStats.placed, 6);
    out(" placed-kept=");
    outHex(g_presentStats.placedKept, 6);
    out(" placed-frames=");
    outHex(g_presentStats.placedFrames, 6);
    out(" dlis=");
    outHex(g_dliCount, 6);
    out(" evaluated=");
    outHex(g_dliEvaluated, 6);
    out(" replayed=");
    outHex(g_dliReplayed, 6);
#ifdef DLI_CACHE_CHECK
    out(" checked=");
    outHex(g_dliChecked, 6);
    out(" differed=");
    outHex(g_dliCheckBad, 6);
#endif
    out(" requests=");
    outHex(g_presentStats.dlis, 2);
    out(" changes=");
    outHex(g_presentStats.changes, 2);
    out(" lines=");
    outHex(g_presentStats.lines, 4);
    out(" max=");
    outHex(g_presentStats.maxLines, 4);
    out(" late=");
    outHex(g_vbiLate, 6);
    flush();
    // the keeps (T17 point 4): rt_keep_store's calls, read-set bytes kept, kept bytes put back
    // for a DLI, mode lines kept as fetched
    out("AlleyCat: keeps: calls=");
    outHex(g_keepStats.calls, 6);
    out(" kept=");
    outHex(g_keepStats.kept, 6);
    out(" back=");
    outHex(g_keepStats.back, 6);
    out(" rows=");
    outHex(g_keepStats.rows, 6);
    flush();
    // the collision model: reads, HITCLRs, PM bytes kept as fetched, lines walked with an
    // object, and the raster lines the last and the longest frame end took (collideFrame)
    out("AlleyCat: collide: reads=");
    outHex(g_collideStats.reads, 6);
    out(" clears=");
    outHex(g_collideStats.clears, 6);
    out(" kept=");
    outHex(g_collideStats.late, 6);
    out(" walked=");
    outHex(g_collideStats.lines, 6);
    out(" lines=");
    outHex(g_collideStats.frameLines, 4);
    out(" max=");
    outHex(g_collideStats.maxFrameLines, 4);
    flush();
    // the sound: channel updates and the samples they rendered, Paula's DMA restarts and their
    // raster lines, and the raster lines the last and the longest VBI's sound took
    out("AlleyCat: sound: updates=");
    outHex(g_soundStats.updates, 6);
    out(" rendered=");
    outHex(g_soundStats.rendered, 8);
    out(" restarts=");
    outHex(g_soundStats.restarts, 6);
    out(" waited=");
    outHex(g_soundStats.waited, 8);
    out(" lines=");
    outHex(g_soundStats.lines, 4);
    out(" max=");
    outHex(g_soundStats.maxLines, 4);
    flush();
}

// QUITAFTER=n in the command line, else 0.
static uint32_t quitAfter()
{
    const char* a = (const char*)GetArgStr();
    const char* key = "QUITAFTER=";
    for (; a && *a; a++) {
        int i = 0;
        while (key[i] && a[i] == key[i])
            i++;
        if (key[i])
            continue;
        uint32_t n = 0;
        for (a += i; *a >= '0' && *a <= '9'; a++)
            n = n * 10 + (uint32_t)(*a - '0');
        return n;
    }
    return 0;
}

static int fail(const char* a, const char* b = 0)
{
    out("AlleyCat: ");
    out(a);
    if (b) {
        out(" ");
        out(b);
    }
    flush();
    return 20;
}

int main()
{
    DOSBase = (struct DosLibrary*)OpenLibrary((CONST_STRPTR) "dos.library", 0);
    if (!DOSBase)
        return 20;
    int rc;
    const char* why = 0;
    g_quitAfter = quitAfter();
    rt_guest = (uint8_t*)AllocMem(0x10000, MEMF_ANY | MEMF_CLEAR);
    if (!rt_guest)
        rc = fail("the guest memory does not fit");
    else if (!displayAlloc())
        rc = fail("the display's chip memory does not fit");
    else if (!audioAlloc())
        rc = fail("the sound's chip memory does not fit");
    else if (!atrLoad(kAtrName, g_atr, why))
        rc = fail(kAtrName, why);
    else {
        polyInit();                     // RANDOM's table, before the guest runs (clock.cpp)
        soundInit();                    // the noise tables and the silent voices (sound.cpp)
        uint16_t run = osColdStart();
        const void* label = guestLabel(run, kImageBoot);
        if (!label) {
            out("AlleyCat: the boot record's run address ");
            outHex(run, 4);
            out(" is no translated entry");
            flush();
            rc = 10;
        } else if (const char* cpu = cpuAdapt()) {
            rc = fail(cpu);
        } else if (const char* keeps = keepInit()) {
            rc = fail(keeps);
        } else if (!takeover()) {
            handBack();
            rc = fail("graphics.library does not open");
        } else {
            displayStart();
            audioStart();
            inputStart();
            g_collideBefore = dliEvalTo;    // the DLIs as band generators (T17)
            uint16_t kind = rt_run(label);
            inputStop();
            audioStop();
            handBack();
            s_show = kind != kStopQuit;
            report(kind);
            rc = kind == kStopQuit ? 0 : 10;
        }
    }
    atrFree(g_atr);
    displayFree();
    audioFree();
    if (rt_guest)
        FreeMem(rt_guest, 0x10000);
    if (s_console)
        Close(s_console);
    CloseLibrary((struct Library*)DOSBase);
    return rc;
}
