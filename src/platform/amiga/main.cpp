// The Amiga program (docs/runtime.md): the user's ATR through DOS and its SHA-256 check (O8),
// the guest memory and the OS's cold start, the takeover, then the translated boot from the
// boot record's run address. Guest code leaves only through a named stop; the program then
// gives the machine back and reports it.
//
// Return codes: 20 when the ATR is missing or not the pinned disk, or the machine cannot be
// taken; 10 after a stop.

#include <proto/dos.h>
#include <proto/exec.h>
#include <dos/dos.h>
#include <exec/memory.h>

#include "runtime.h"
#include "Takeover.h"

struct DosLibrary* DOSBase = 0;

static const char* const kAtrName = "AlleyCat.atr";

extern "C" int _start();

// program.s's dispatch table: guest address, image, label.
struct DispatchRow {
    uint16_t address;
    uint16_t image;
    const void* label;
} __attribute__((packed));
extern "C" const DispatchRow dispatch_table[];
extern "C" const uint16_t dispatch_count;

const void* guestLabel(uint16_t address, GuestImage image)
{
    for (uint16_t i = 0; i < dispatch_count; i++)
        if (dispatch_table[i].address == address && dispatch_table[i].image == image)
            return dispatch_table[i].label;
    return 0;
}

// ---- output ------------------------------------------------------------------------------
static char s_line[160];
static uint16_t s_len = 0;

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
    Write(Output(), s_line, s_len);
    s_len = 0;
}

static const char* stopName(uint16_t kind)
{
    switch (kind) {
    case kStopReturned: return "the entry label returned";
    case kStopSite: return "a stop site ran";
    case kStopDispatch: return "an indirect transfer outside the traced targets";
    case kStopReturn: return "a return to another address than its call's";
    case kStopCode: return "a code write that changes an opcode";
    case kStopBrk: return "BRK";
    case kStopEntry: return "not built yet:";
    case kStopService: return "a service stopped:";
    case kStopAccess: return "no register:";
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
        out(", called from .text+");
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
    rt_guest = (uint8_t*)AllocMem(0x10000, MEMF_ANY | MEMF_CLEAR);
    if (!rt_guest)
        rc = fail("the guest memory does not fit");
    else if (!atrLoad(kAtrName, g_atr, why))
        rc = fail(kAtrName, why);
    else {
        uint16_t run = osColdStart();
        const void* label = guestLabel(run, kImageBoot);
        if (!label) {
            out("AlleyCat: the boot record's run address ");
            outHex(run, 4);
            out(" is no translated entry");
            flush();
            rc = 10;
        } else if (!takeover()) {
            handBack();
            rc = fail("graphics.library does not open");
        } else {
            uint16_t kind = rt_run(label);
            handBack();
            report(kind);
            rc = 10;
        }
    }
    atrFree(g_atr);
    if (rt_guest)
        FreeMem(rt_guest, 0x10000);
    CloseLibrary((struct Library*)DOSBase);
    return rc;
}
