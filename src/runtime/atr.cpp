// The user's ATR, read through AmigaDOS before the takeover and checked by SHA-256 (O8). Only
// the digest is in the executable (ALLEYCAT_ATR_SHA256, from manifest/originals.sha256 by the
// Makefile); the disk's bytes come from the user's file at run time.

#include <proto/dos.h>
#include <proto/exec.h>
#include <exec/memory.h>

#include "runtime.h"
#include "sha256.h"

#ifndef ALLEYCAT_ATR_SHA256
#error "ALLEYCAT_ATR_SHA256 is the pinned digest (the Makefile reads manifest/originals.sha256)"
#endif

Atr g_atr;

static const uint32_t kHeader = 16;
static const uint32_t kMaxSize = 1024 * 1024;

static int hexDigit(char c)
{
    if (c >= '0' && c <= '9')
        return c - '0';
    if (c >= 'a' && c <= 'f')
        return c - 'a' + 10;
    return -1;
}

static bool digestIsPinned(const uint8_t digest[32])
{
    const char* pin = ALLEYCAT_ATR_SHA256;
    for (int i = 0; i < 32; i++) {
        int hi = hexDigit(pin[2 * i]), lo = hexDigit(pin[2 * i + 1]);
        if (hi < 0 || lo < 0 || digest[i] != (uint8_t)(hi << 4 | lo))
            return false;
    }
    return pin[64] == 0;
}

bool atrLoad(const char* path, Atr& atr, const char*& why)
{
    atr.data = 0;
    atr.size = 0;
    atr.sectors = 0;
    BPTR fh = Open((CONST_STRPTR)path, MODE_OLDFILE);
    if (!fh) {
        why = "cannot be opened";
        return false;
    }
    Seek(fh, 0, OFFSET_END);
    LONG size = Seek(fh, 0, OFFSET_BEGINNING);
    if (size <= (LONG)kHeader || size > (LONG)kMaxSize) {
        Close(fh);
        why = "is not the Alley Cat disk (its size differs)";
        return false;
    }
    uint8_t* data = (uint8_t*)AllocMem((ULONG)size, MEMF_ANY);
    if (!data) {
        Close(fh);
        why = "does not fit in memory";
        return false;
    }
    LONG got = Read(fh, data, size);
    Close(fh);
    if (got != size) {
        FreeMem(data, (ULONG)size);
        why = "cannot be read";
        return false;
    }
    uint8_t digest[32];
    sha256(data, (uint32_t)size, digest);
    if (!digestIsPinned(digest)) {
        FreeMem(data, (ULONG)size);
        why = "is not the Alley Cat disk (its SHA-256 differs)";
        return false;
    }
    atr.data = data;
    atr.size = (uint32_t)size;
    atr.sectors = (uint16_t)((atr.size - kHeader) >> 7);
    return true;
}

void atrFree(Atr& atr)
{
    if (atr.data)
        FreeMem(atr.data, atr.size);
    atr.data = 0;
    atr.size = 0;
    atr.sectors = 0;
}

const uint8_t* atrSector(uint16_t n)
{
    if (n < 1 || n > g_atr.sectors)
        return 0;
    return g_atr.data + kHeader + ((uint32_t)(n - 1) << 7);
}
