// The Amiga program (docs/runtime.md): the user's ATR through DOS and its SHA-256 check (O8),
// the guest memory and the OS's cold start, the takeover, then the translated boot from the
// boot record's run address. Guest code leaves only through a named stop, the user's quit
// included (the left mouse button); the program then gives the machine back and reports it.
//
// The argument QUITAFTER=n quits at the n-th vertical blank, for the checks, and REPORT=file
// writes the output to that file. VERIFY=file checks that file against the pinned disk and
// returns, without the game (the installer's check). Started from Workbench (docs/release.md),
// the program takes Workbench's message first, makes the tool's drawer current, so that
// AlleyCat.atr is found beside it, takes its arguments from the icon's tool types, shows a
// refusal or a stop in a requester, and replies the message last.
//
// Return codes: 0 after a quit or a VERIFY of the pinned disk; 20 when the ATR is missing or
// not the pinned disk, or the machine cannot be taken; 10 after any other stop.

#include <proto/dos.h>
#include <proto/exec.h>
#include <proto/icon.h>
#include <proto/intuition.h>
#include <dos/dos.h>
#include <dos/dosextens.h>
#include <exec/memory.h>
#include <intuition/intuition.h>
#include <workbench/startup.h>
#include <workbench/workbench.h>

#include "runtime.h"
#include "Takeover.h"

struct DosLibrary* DOSBase = 0;
struct Library* IconBase = 0;

static const char* const kAtrName = "AlleyCat.atr";

extern "C" int _start();

// ---- output ------------------------------------------------------------------------------
// Each line goes to Output(), or to REPORT's file. When that is not the shell's window (the
// launchers send it to out.txt) a refusal's or a stop's lines go to the shell's console as well
// ("*"), so that a windowed run shows why it ended; a quit's report does not.
static char s_line[256];
static uint16_t s_len = 0;
static bool s_show = true;
static BPTR s_console = 0;
static BPTR s_report = 0;
// A Workbench start has no Output() and no console: the first line shown is kept for the
// requester.
static bool s_wb = false;
static char s_first[128];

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
    if (s_wb && s_show && !s_first[0]) {
        uint16_t n = s_len < sizeof s_first - 1 ? s_len : sizeof s_first - 1;
        for (uint16_t i = 0; i < n; i++)
            s_first[i] = s_line[i];
        s_first[n] = 0;
    }
    BPTR o = s_report ? s_report : Output();
    if (!o) {
        s_len = 0;
        return;
    }
    s_line[s_len++] = '\n';
    Write(o, s_line, s_len);
    if (!s_wb && s_show && !IsInteractive(o)) {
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
    // the pacing (T16): waits, spins and dropped lag per row (alley, rooms, title, fishbowl)
    out("AlleyCat: pace: guest=");
    outHex(g_guest.cyc, 8);
    out(" real=");
    outHex(realNow().cyc, 8);
    for (int k = 0; k < kPaceRows; k++) {
        out(k ? " " : " waits=");
        outHex(g_pace.waits[k], 6);
    }
    for (int k = 0; k < kPaceRows; k++) {
        out(k ? " " : " spins=");
        outHex(g_pace.spins[k], 6);
    }
    for (int k = 0; k < kPaceRows; k++) {
        out(k ? " " : " dropped=");
        outHex(g_pace.dropped[k], 8);
    }
    out(" $41=");
    outHex(g_pace.calls66ba, 6);
    out(" lastwait=");
    outHex(g_pace.lastWait, 8);
    out(clockPaced() ? " paced=1" : " paced=0");
    flush();
    // the paced screens' rates (T16 point 7): per row (alley, rooms, title, fishbowl) the real
    // and guest time of its stretches between waits, in NTSC machine cycles, and their passes;
    // the alley's $66BA calls in them
    out("AlleyCat: rate:");
    static const char* const kRowName[kPaceRows] = {" alley real=", " room real=", " title real=",
                                                     " fishbowl real="};
    for (int k = 0; k < kPaceRows; k++) {
        out(kRowName[k]);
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
    // the table handlers (T17 point 1): their DLIs, the records filled again, and with
    // DLI_TABLE_CHECK the DLIs checked against the handler's run and those that differed, and
    // the frames placeDlis kept by their tabSeq and those whose DLIs sameFrame found changed
    out("AlleyCat: tables: dlis=");
    outHex(g_dliTabled, 6);
    out(" refilled=");
    outHex(g_dliRefilled, 6);
#ifdef DLI_TABLE_CHECK
    out(" checked=");
    outHex(g_dliTableChecked, 6);
    out(" differed=");
    outHex(g_dliTableBad, 6);
    out(" sealed=");
    outHex(g_dliSealChecked, 6);
    out(" unsealed=");
    outHex(g_dliSealBad, 6);
    out(" seals=");
    for (int i = 0; i < 3; i++) {
        out(i ? "/" : "");
        outHex(g_dliSeals[i], 6);
    }
#endif
    flush();
    // the access log (T17 point 4): the entries resolved, the resolutions with any, and the
    // entries an interrupt held back for main code
    out("AlleyCat: accesses: resolved=");
    outHex(g_alogStats.resolved, 8);
    out(" resolutions=");
    outHex(g_alogStats.resolutions, 8);
    out(" held=");
    outHex(g_alogStats.held, 8);
    flush();
    // the keeps (T17 point 4): the keeps resolved, read-set bytes kept, kept bytes put back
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

// The text after key in the icon's tool types on a Workbench start, else in the command line;
// 0 without it.
static char** s_toolTypes = 0;
static const char* argument(const char* key)
{
    if (s_wb) {
        for (char** t = s_toolTypes; t && *t; t++) {
            int i = 0;
            while (key[i] && (*t)[i] == key[i])
                i++;
            if (!key[i])
                return *t + i;
        }
        return 0;
    }
    const char* a = (const char*)GetArgStr();
    for (; a && *a; a++) {
        int i = 0;
        while (key[i] && a[i] == key[i])
            i++;
        if (!key[i])
            return a + i;
    }
    return 0;
}

// QUITAFTER=n in the command line, else 0.
static uint32_t quitAfter()
{
    const char* a = argument("QUITAFTER=");
    uint32_t n = 0;
    for (; a && *a >= '0' && *a <= '9'; a++)
        n = n * 10 + (uint32_t)(*a - '0');
    return n;
}

// KEY=file or KEY="file" (a tool type's value whole) into to; false without one.
static bool pathArgument(const char* key, char* to, uint16_t size)
{
    const char* a = argument(key);
    if (!a)
        return false;
    char end = *a == '"' ? *a++ : s_wb ? 0 : ' ';
    uint16_t n = 0;
    while (*a && *a != end && *a != '\n' && n < size - 1)
        to[n++] = *a++;
    to[n] = 0;
    return true;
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

// ---- the Workbench start --------------------------------------------------------------------
// From Rescue on Fractalus's src/main.cpp (docs/donor-changes.md): the message comes off the
// process's port before any DOS call, and its reply is the last thing the program does, under a
// Forbid that holds off Workbench's UnLoadSeg until the task is gone. pr_CLI is set for a Shell
// start and for the WHDLoad slave's CLI process, which have no message.
static struct WBStartup* wbGetStartupMessage()
{
    struct Process* me = (struct Process*)FindTask(0);
    if (me->pr_CLI != 0)
        return 0;
    WaitPort(&me->pr_MsgPort);
    return (struct WBStartup*)GetMsg(&me->pr_MsgPort);
}

static void wbReplyStartupMessage(struct WBStartup* msg)
{
    if (!msg)
        return;
    Forbid();
    ReplyMsg(&msg->sm_Message);
}

// A refusal's or a stop's first line in a requester, for a Workbench start (AutoRequest: V33).
static void wbRequest(int rc)
{
    struct Library* IntuitionBase = OpenLibrary((CONST_STRPTR) "intuition.library", 33);
    if (!IntuitionBase)
        return;
    const char* text = s_first;
    if (text[0] == 'A' && text[1] == 'l' && text[2] == 'l' && text[8] == ':')
        text += 10;                     // "AlleyCat: "
    static struct IntuiText line3 = {0, 1, JAM1, 8, 26, 0, 0, 0};
    static struct IntuiText line2 = {0, 1, JAM1, 8, 16, 0, 0, &line3};
    static struct IntuiText line1 = {0, 1, JAM1, 8, 6, 0, 0, &line2};
    static struct IntuiText ok = {0, 1, JAM1, 6, 3, 0, (UBYTE*)"OK", 0};
    line1.IText = (UBYTE*)(rc == 20 ? "Alley Cat cannot start:" : "Alley Cat stopped:");
    line2.IText = (UBYTE*)text;
    line3.IText = (UBYTE*)(rc == 20 ? "See the ReadMe." : "Please report this with the ReadMe's contact.");
    int16_t n = 0;
    while (text[n])
        n++;
    int16_t width = n < 46 ? 420 : n > 76 ? 640 : (int16_t)(n * 8 + 52);
    AutoRequest(0, &line1, 0, &ok, 0, 0, width, 80);
    CloseLibrary(IntuitionBase);
}

// The icon's tool types: the project's (the last argument) for a project icon, else the tool's.
static struct DiskObject* wbIcon(struct WBStartup* msg)
{
    if (!msg || msg->sm_NumArgs < 1)
        return 0;
    IconBase = OpenLibrary((CONST_STRPTR) "icon.library", 33);
    if (!IconBase)
        return 0;
    struct WBArg* arg = &msg->sm_ArgList[msg->sm_NumArgs - 1];
    BPTR old = CurrentDir(arg->wa_Lock);
    struct DiskObject* icon = GetDiskObject((STRPTR)arg->wa_Name);
    CurrentDir(old);
    if (icon)
        s_toolTypes = (char**)icon->do_ToolTypes;
    return icon;
}

static int run();

int main()
{
    struct WBStartup* wbMsg = wbGetStartupMessage();
    s_wb = wbMsg != 0;
    DOSBase = (struct DosLibrary*)OpenLibrary((CONST_STRPTR) "dos.library", 0);
    int rc = 20;
    if (DOSBase) {
        struct DiskObject* icon = wbIcon(wbMsg);
        BPTR oldDir = 0;
        bool changeDir = wbMsg && wbMsg->sm_NumArgs > 0 && wbMsg->sm_ArgList[0].wa_Lock;
        if (changeDir)
            oldDir = CurrentDir(wbMsg->sm_ArgList[0].wa_Lock);    // the tool's drawer
        static char report[128];
        if (pathArgument("REPORT=", report, sizeof report))
            s_report = Open((CONST_STRPTR)report, MODE_NEWFILE);
        rc = run();
        if (s_report)
            Close(s_report);
        if (changeDir)
            CurrentDir(oldDir);
        if (icon)
            FreeDiskObject(icon);
        if (IconBase)
            CloseLibrary(IconBase);
        if (wbMsg && rc && s_first[0])
            wbRequest(rc);
        CloseLibrary((struct Library*)DOSBase);
        DOSBase = 0;
    }
    wbReplyStartupMessage(wbMsg);       // strictly last
    return rc;
}

static char s_verify[256];

static int run()
{
    int rc;
    const char* why = 0;
    if (pathArgument("VERIFY=", s_verify, sizeof s_verify)) {
        if (!atrLoad(s_verify, g_atr, why))
            return fail(s_verify, why);
        atrFree(g_atr);
        out("AlleyCat: ");
        out(s_verify);
        out(" is the Alley Cat disk");
        flush();
        return 0;
    }
    g_quitAfter = quitAfter();
    // A missing volume in a path fails rather than asking for it.
    struct Process* me = (struct Process*)FindTask(0);
    APTR oldWindow = me->pr_WindowPtr;
    me->pr_WindowPtr = (APTR)-1;
    bool atr = atrLoad(kAtrName, g_atr, why);
    me->pr_WindowPtr = oldWindow;
    rt_guest = (uint8_t*)AllocMem(0x10000, MEMF_ANY | MEMF_CLEAR);
    if (!rt_guest)
        rc = fail("the guest memory does not fit");
    else if (!displayAlloc())
        rc = fail("the display's chip memory does not fit");
    else if (!audioAlloc())
        rc = fail("the sound's chip memory does not fit");
    else if (!atr)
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
    return rc;
}
