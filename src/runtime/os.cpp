// The Atari OS the boot uses (docs/runtime.md, "The OS cold start" and "SIO"): the RAM state
// AltirraOS leaves when it enters the boot record's code, and SIOV's disk read.
//
// The constants below are AltirraOS's (O7), not the game's: they are what its cold start and its
// disk boot leave in RAM on the reference machine, MEASURED at the boot-loader state
// (reference/states.txt) and the same when a variant disk boots. Every byte that differs with the
// variant disk comes from the ATR, and osColdStart computes it from the ATR by the OS's boot
// semantics instead (DOSINI, BUFADR, the DCB's sector, SIO's checksum and command frame, the
// boot sectors). tools/amiga_boot_check.py holds the result against the reference dump.

#include "runtime.h"

extern const uint8_t rt_font[0x400];     // tools/atari_font.py

static void put(uint16_t a, uint8_t v) { guestWrite(a, v); }
static void put16(uint16_t a, uint16_t v) { guestWrite16(a, v); }
static void fill(uint16_t a, uint16_t n, uint8_t v)
{
    for (uint16_t i = 0; i < n; i++)
        guestWrite((uint16_t)(a + i), v);
}

// ---- OS RAM equates (Atari OS) -----------------------------------------------------------
enum : uint16_t {
    RAMLO = 0x0004, DOSVEC = 0x000A, DOSINI = 0x000C, POKMSK = 0x0010, BRKKEY = 0x0011,
    BUFADR = 0x0015, ICHIDZ = 0x0020, ICDNOZ = 0x0021, ICCOMZ = 0x0022, ICBALZ = 0x0024,
    ICPTLZ = 0x0026, ICAX1Z = 0x002A, ICAX4Z = 0x002D, STATUS = 0x0030, CHKSUM = 0x0031,
    BUFRLO = 0x0032, BFENLO = 0x0034, BUFRFL = 0x0038, RECVDN = 0x0039, XMTDON = 0x003A,
    CHKSNT = 0x003B, SOUNDR = 0x0041, DRKMSK = 0x004E, LMARGN = 0x0052, RMARGN = 0x0053,
    COLCRS = 0x0055, SAVMSC = 0x0058, OLDADR = 0x005E, ADRESS = 0x0064, MLTTMP = 0x0066,
    SAVADR = 0x0068, RAMTOP = 0x006A, BUFSTR = 0x006C, ROWAC = 0x0070, COUNTR = 0x007E,
    STACK = 0x0100,
    VDSLST = 0x0200, VPRCED = 0x0202, VINTER = 0x0204, VBREAK = 0x0206, VKEYBD = 0x0208,
    VSERIN = 0x020A, VSEROR = 0x020C, VSEROC = 0x020E, VTIMR1 = 0x0210, VTIMR2 = 0x0212,
    VTIMR4 = 0x0214, VIMIRQ = 0x0216, CDTMV1 = 0x0218, VVBLKI = 0x0222, VVBLKD = 0x0224,
    CDTMA1 = 0x0226, INTEMP = 0x022D, SDMCTL = 0x022F, SDLSTL = 0x0230, SSKCTL = 0x0232,
    BRKKY = 0x0236, CDEVIC = 0x023A, CCOMND = 0x023B, CAUX1 = 0x023C, TEMP = 0x023E,
    DFLAGS = 0x0240, DBSECT = 0x0241, BOOTAD = 0x0242, COLDST = 0x0244, DSKTIM = 0x0246,
    PADDL0 = 0x0270, STICK0 = 0x0278, PTRIG0 = 0x027C, STRIG0 = 0x0284, TXTMSC = 0x0294,
    TMPX1 = 0x029C, TABMAP = 0x02A3, LOGMAP = 0x02B2, HOLD5 = 0x02BD, SHFLOK = 0x02BE,
    BOTSCR = 0x02BF, COLOR0 = 0x02C4, RAMSIZ = 0x02E4, MEMTOP = 0x02E5, MEMLO = 0x02E7,
    DVSTAT = 0x02EA, CH1 = 0x02F2, CHACT = 0x02F3, CHBAS = 0x02F4, CH = 0x02FC,
    DDEVIC = 0x0300, DUNIT = 0x0301, DCOMND = 0x0302, DSTATS = 0x0303, DBUFLO = 0x0304,
    DTIMLO = 0x0306, DBYTLO = 0x0308, DAUX1 = 0x030A, TEMP2 = 0x0314, TIMFLG = 0x0317,
    STACKP = 0x0318,
    HATABS = 0x031A, IOCB = 0x0340, CASBUF = 0x0400,
};

// The screen editor's display list and screen (SAVMSC), as the OS opened E: at cold start.
static const uint16_t kEditorDlist = 0xBC20, kEditorScreen = 0xBC40;

static void coldStartConstants()
{
    // Zero page
    put16(DOSVEC, 0xE480);
    put(POKMSK, 0xC0);
    put(BRKKEY, 0xFF);
    put(ICHIDZ, 0x06);              // the zero-page IOCB: E:, opened by the cold start
    put(ICDNOZ, 0x01);
    put(ICCOMZ, 0x03);
    put16(ICBALZ, 0xF215);
    put16(ICPTLZ, 0xE533);
    put(ICAX1Z, 0x0C);
    put(ICAX4Z, 0xE4);
    fill(BUFRFL, 4, 0xFF);          // BUFRFL, RECVDN, XMTDON, CHKSNT: SIO's last transfer
    put(SOUNDR, 0x03);
    put(DRKMSK, 0xFE);
    put(LMARGN, 0x02);
    put(RMARGN, 0x27);
    put(COLCRS, 0x02);
    put16(SAVMSC, kEditorScreen);
    put16(OLDADR, kEditorScreen + 2);
    put(ADRESS, 0x01);
    put16(MLTTMP, 0xBB40);
    put(SAVADR + 1, 0x18);
    put(RAMTOP, 0xC0);
    put(BUFSTR + 1, 0x02);
    put16(ROWAC, kEditorDlist);
    put(COUNTR, 0x1D);
    // The stack above S ($FB): the OS's return addresses into its boot.
    put16(STACK + 0xFC, 0xF26D);
    put16(STACK + 0xFE, 0xF1E1);
    // Page 2: the vectors, the timers, the shadows
    put16(VDSLST, 0xE766);
    put16(VPRCED, 0xE765);
    put16(VINTER, 0xE765);
    put16(VBREAK, 0xE765);
    put16(VKEYBD, 0xFED4);
    put16(VSERIN, 0xEBAA);
    put16(VSEROR, 0xEBF3);
    put16(VSEROC, 0xEC2C);
    put16(VTIMR1, 0xE765);
    put16(VTIMR2, 0xE765);
    put16(VTIMR4, 0xE765);
    put16(VIMIRQ, 0xE8D9);
    put16(CDTMV1, 0x03BC);          // SIO's timeout, counting down (docs/runtime.md)
    put16(VVBLKI, 0xE71D);
    put16(VVBLKD, 0xE761);
    put16(CDTMA1, 0xEC3D);
    put(INTEMP, 0xC0);
    put(SDMCTL, 0x22);
    put16(SDLSTL, kEditorDlist);
    put(SSKCTL, 0x13);
    put16(BRKKY, 0xFF08);
    put(TEMP, 0x43);                // SIO's last byte received: 'C', complete
    put(COLDST, 0xFF);
    put(DSKTIM, 0x01);
    fill(PADDL0, 8, 0xE4);
    fill(STICK0, 4, 0x0F);
    fill(PTRIG0, 8, 0x01);
    fill(STRIG0, 4, 0x01);
    put16(TXTMSC, 0xBF60);
    put(TMPX1, 0x0D);
    fill(TABMAP, 15, 0x01);
    fill(LOGMAP, 3, 0xFF);
    put(HOLD5, 0x01);
    put(SHFLOK, 0x40);
    put(BOTSCR, 0x18);
    put(COLOR0, 0x28);
    put(COLOR0 + 1, 0xCA);
    put(COLOR0 + 2, 0x94);
    put(COLOR0 + 3, 0x46);
    put(RAMSIZ, 0xC0);
    put16(MEMTOP, 0xBC1F);
    put16(MEMLO, 0x0700);
    put(DVSTAT, 0x10);
    put(DVSTAT + 1, 0xFF);
    put(DVSTAT + 2, 0x01);
    put(CH1, 0xFF);
    put(CHACT, 0x02);
    put(CHBAS, 0xE0);
    put(CH, 0xFF);
    // Page 3: SIO's work bytes, the handler table, the IOCBs
    put(TEMP2, 0x1E);
    put(TIMFLG, 0x01);
    put(STACKP, 0xF9);              // the S SIO saved
    static const uint8_t kHatabs[] = {'P', 0x30, 0xE4, 'C', 0x40, 0xE4, 'E', 0x00, 0xE4,
                                      'S', 0x10, 0xE4, 'K', 0x20, 0xE4, 'H', 0x40, 0xD1};
    for (uint16_t i = 0; i < sizeof kHatabs; i++)
        put((uint16_t)(HATABS + i), kHatabs[i]);
    // IOCB 0: E:, open for read and write; IOCBs 1-7: closed (ICHID $FF, ICPTL the CIO error)
    static const uint8_t kIocb0[] = {0x06, 0x01, 0x03, 0x01, 0x15, 0xF2, 0xAA, 0xFA, 0x00, 0x00, 0x0C};
    for (uint16_t i = 0; i < sizeof kIocb0; i++)
        put((uint16_t)(IOCB + i), kIocb0[i]);
    for (uint16_t n = 1; n < 8; n++) {
        uint16_t b = (uint16_t)(IOCB + (n << 4));
        put(b, 0xFF);
        put16((uint16_t)(b + 6), 0xE533);
    }
    // The screen editor: its display list (3 blank groups, mode 2 with LMS, 23 more mode 2
    // lines, JVB) and the cursor on the screen.
    fill(kEditorDlist, 3, 0x70);
    put(kEditorDlist + 3, 0x42);
    put16(kEditorDlist + 4, kEditorScreen);
    fill(kEditorDlist + 6, 23, 0x02);
    put(kEditorDlist + 29, 0x41);
    put16(kEditorDlist + 30, kEditorDlist);
    put(kEditorScreen + 2, 0x80);
}

// SIO's frame checksum: the sum of the bytes with the carry added back in.
static uint8_t sioChecksum(const uint8_t* p, uint16_t n)
{
    uint16_t c = 0;
    for (uint16_t i = 0; i < n; i++) {
        c += p[i];
        if (c > 0xFF)
            c = (uint16_t)((c & 0xFF) + 1);
    }
    return (uint8_t)c;
}

// SIOV: a disk sector read through the DCB, served from the ATR. Anything else the DCB asks for
// is a loud stop: the boot reads 128-byte sectors from D1: and nothing more (MEASURED,
// docs/runtime-image.md).
extern "C" uint8_t rt_os_siov()
{
    accessResolved();                   // the frame's stores before the sectors land
    dliTableMarkAll();                  // the sectors land outside main code's stores
    uint8_t device = (uint8_t)(guestRead(DDEVIC) + guestRead(DUNIT) - 1);
    uint8_t command = guestRead(DCOMND);
    uint16_t buffer = guestRead16(DBUFLO), bytes = guestRead16(DBYTLO), sector = guestRead16(DAUX1);
    if (device != 0x31)
        rt_stop_service("SIOV: a device other than D1:");
    if (command != 0x52)
        rt_stop_service("SIOV: a command other than read");
    if (guestRead(DSTATS) != 0x40)
        rt_stop_service("SIOV: DSTATS is not a read");
    if (bytes != 128)
        rt_stop_service("SIOV: a read of other than 128 bytes");
    // page one holds the pending return addresses, which no return site checks (T10)
    if ((uint16_t)(buffer + 127) >= 0x0100 && buffer < 0x0200)
        rt_stop_service("SIOV: a buffer in the stack page");
    const uint8_t* data = atrSector(sector);
    if (!data)
        rt_stop_service("SIOV: a sector the disk does not have");
    for (uint16_t i = 0; i < 128; i++)
        guestWrite((uint16_t)(buffer + i), data[i]);
    collideMemory();            // the sector may land in PM memory: the collision model looks again
    if (buffer < 0xA800 && buffer + bytes > 0xA300)
        presentPmMemory();      // only a sector that can change the presenter's PM rows
    // The command frame, the receive state and the status, as SIO leaves them.
    put(CDEVIC, device);
    put(CCOMND, command);
    put16(CAUX1, sector);
    put(CHKSUM, sioChecksum(data, 128));
    put16(BUFRLO, (uint16_t)(buffer + 128));
    put16(BFENLO, (uint16_t)(buffer + 128));
    put(STATUS, 0x01);
    put(DSTATS, 0x01);
    return 0x01;
}

// The OS's disk boot: the boot record's sectors through SIO into CASBUF, each copied to BOOTAD
// onwards; the boot record sets DFLAGS, DBSECT, BOOTAD and DOSINI, and the OS enters
// BOOTAD + 6 through RAMLO.
static uint16_t diskBoot()
{
    uint16_t bootad = 0, sectors = 1;
    for (uint16_t n = 1; n <= sectors; n++) {
        put(DDEVIC, 0x31);
        put(DUNIT, 0x01);
        put(DCOMND, 0x52);
        put(DSTATS, 0x40);
        put16(DBUFLO, CASBUF);
        put(DTIMLO, 0x0F);
        put16(DBYTLO, 128);
        put16(DAUX1, n);
        rt_os_siov();
        if (n == 1) {
            put(DFLAGS, guestRead(CASBUF));
            sectors = guestRead(CASBUF + 1);
            bootad = guestRead16(CASBUF + 2);
            put16(BOOTAD, bootad);
            put16(DOSINI, guestRead16(CASBUF + 4));
        }
        for (uint16_t i = 0; i < 128; i++)
            put((uint16_t)(bootad + ((n - 1) << 7) + i), guestRead((uint16_t)(CASBUF + i)));
    }
    put(DBSECT, 0);                 // counted down to 0 by the boot loop
    put16(BUFADR, (uint16_t)(bootad + (sectors << 7)));
    uint16_t run = (uint16_t)(bootad + 6);
    put16(RAMLO, run);
    return run;
}

uint16_t osColdStart()
{
    for (uint32_t a = 0; a < 0x10000; a++)
        rt_guest[a] = 0;
    coldStartConstants();
    // The OS character set, at $E000 as in AltirraOS's ROM (O9; tools/atari_font.py): the font
    // ANTIC shows at CHBASE $E0, and the bytes the game copies from it.
    for (uint16_t i = 0; i < 0x400; i++)
        rt_guest[0xE000 + i] = rt_font[i];
    uint16_t run = diskBoot();
    // NMIEN: the VBI only. DERIVED: RTCLOK advances through the boot on the reference, and no
    // DLI runs before the game sets NMIEN.
    chipWrite(0xD40E, 0x40);
    // The registers the OS enters the boot record's code with (MEASURED at boot-loader).
    rt_cpu.a = 0x07;
    rt_cpu.x = 0xF9;
    rt_cpu.y = 0xFF;
    rt_cpu.s = 0xFB;
    rt_cpu.p = 0x30;
    return run;
}

// SETVBV from entries.s's os_setvbv, on its register block.
extern "C" OsRegs rt_os_regs;
extern "C" void rt_os_setvbv() { osSetvbv(rt_os_regs); }
