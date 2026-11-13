// The chip registers as the runtime's C services see them (docs/runtime.md, "The chip
// registers"). A write latches its value in rt_chip_latch, as the chip entries in entries.s do,
// for the presenter and the sound and serial models to read. A read gives the value of a machine
// with nothing plugged in and no key held, MEASURED on the reference at game-entry through the
// shadows the OS VBI copies them to: POT0-7 $E4, TRIG0-3 1, PORTA and PORTB $FF (STICK0-3 $0F),
// the light pen 0, SKSTAT bit 2 set (no key). Input (open work) replaces these.

#include "runtime.h"

extern "C" uint8_t rt_chip_latch[0x50];

uint16_t g_chipReadUnknown = 0;

// The latch's index: GTIA $00-$1F, POKEY $20-$2F, PIA $30-$33, ANTIC $40-$4F; $FF for none.
static uint8_t latchIndex(uint16_t a)
{
    switch (a & 0xFF00) {
    case 0xD000: return (uint8_t)(a & 0x1F);
    case 0xD200: return (uint8_t)(0x20 | (a & 0x0F));
    case 0xD300: return (uint8_t)(0x30 | (a & 0x03));
    case 0xD400: return (uint8_t)(0x40 | (a & 0x0F));
    default: return 0xFF;
    }
}

void chipWrite(uint16_t a, uint8_t v)
{
    uint8_t i = latchIndex(a);
    if (i != 0xFF)
        rt_chip_latch[i] = v;
}

uint8_t chipRead(uint16_t a)
{
    if (a >= 0xD200 && a <= 0xD207)
        return 0xE4;                    // POT0-7
    switch (a) {
    case 0xD010: case 0xD011: case 0xD012: case 0xD013:
        return 0x01;                    // TRIG0-3
    case 0xD300: case 0xD301:
        return 0xFF;                    // PORTA, PORTB
    case 0xD40C: case 0xD40D:
        return 0x00;                    // PENH, PENV
    case 0xD20F:
        return 0xFF;                    // SKSTAT
    case 0xD209:
        return 0xFF;                    // KBCODE (read only while a key is held)
    case 0xD40F:
        return 0x5F;                    // NMIST: the VBI (MEASURED at every VBI on the tapes)
    default:
        g_chipReadUnknown = a;          // no value for it: the caller stops
        return 0xFF;
    }
}
