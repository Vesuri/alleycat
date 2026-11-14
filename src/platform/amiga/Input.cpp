// Input's Amiga half (docs/runtime.md, "Input"): the joystick in port 1 as the Atari's stick 0 and
// trigger, the keyboard as POKEY's, and F1-F3 as the console keys. It keeps the runtime's input
// state (runtime.h, rt_in_*), which chips.cpp's reads and the VBI delivery's keyboard IRQ use.
//
// From Rescue on Fractalus's PlatformAmiga.cpp (docs/donor-changes.md): pollJoystick (JOY1DAT's
// quadrature pairs, CIA-A PRA bit 7 for the fire button), keyboardHandler (the code from CIA-A's
// SDR, the handshake, F1-F3 on CONSOL), kAtariKeys, keyboardInit and keyboardShutdown (the
// serial port's ICR vector taken from keyboard.device through ciaa.resource, and given back).
// Changed: the joystick and the keys feed the Atari's registers only (PORTA, TRIG0, KBCODE,
// SKSTAT, IRQST), never game state, in every screen; a key's press raises POKEY's keyboard IRQ,
// which the OS's handler delivers to CH (VbiDelivery.cpp); SHIFT and CONTROL as KBCODE's bits;
// no arrow keys or SHIFT as the stick, no CD32 pad and no flight commands; the Atari's own - and
// = keys and ESC and TAB in the map, no BREAK (the game's tapes press no key but the space bar);
// the handshake timed by the beam, three raster lines (at least 128 us of the 85 the keyboard
// needs), not by a counted loop.

#include <proto/exec.h>
#include <proto/cia.h>
#include <exec/interrupts.h>
#include <resources/cia.h>
#include <hardware/cia.h>

#include "framework/AmigaHardware.h"
#include "runtime.h"
#include "Takeover.h"

extern "C" uint8_t rt_chip_latch[0x50];

namespace {

const uint8_t kIrqen = 0x2E;            // IRQEN's latch (chips.cpp)

// Amiga raw key codes: the console keys and the modifiers.
const uint8_t kRawF1 = 0x50, kRawF2 = 0x51, kRawF3 = 0x52;
const uint8_t kRawLShift = 0x60, kRawRShift = 0x61, kRawCtrl = 0x63;

// The Atari keys by Amiga raw key: KBCODE without SHIFT and CONTROL.
struct AtariKey {
    uint8_t rawkey, kbcode;
};
const AtariKey kAtariKeys[] = {
    {0x20, 0x3F}, {0x35, 0x15}, {0x33, 0x12}, {0x22, 0x3A}, {0x12, 0x2A}, {0x23, 0x38},  // A-F
    {0x24, 0x3D}, {0x25, 0x39}, {0x17, 0x0D}, {0x26, 0x01}, {0x27, 0x05}, {0x28, 0x00},  // G-L
    {0x37, 0x25}, {0x36, 0x23}, {0x18, 0x08}, {0x19, 0x0A}, {0x10, 0x2F}, {0x13, 0x28},  // M-R
    {0x21, 0x3E}, {0x14, 0x2D}, {0x16, 0x0B}, {0x34, 0x10}, {0x11, 0x2E}, {0x32, 0x16},  // S-X
    {0x15, 0x2B}, {0x31, 0x17},                                                          // Y Z
    {0x0A, 0x32}, {0x01, 0x1F}, {0x02, 0x1E}, {0x03, 0x1A}, {0x04, 0x18},                // 0-4
    {0x05, 0x1D}, {0x06, 0x1B}, {0x07, 0x33}, {0x08, 0x35}, {0x09, 0x30},                // 5-9
    {0x44, 0x0C}, {0x43, 0x0C},             // RETURN, and the keypad's Enter
    {0x41, 0x34},                           // BACK S
    {0x40, 0x21},                           // the space bar
    {0x45, 0x1C}, {0x42, 0x2C},             // ESC, TAB
    {0x0B, 0x0E}, {0x0C, 0x0F},             // - =
    {0x38, 0x20}, {0x39, 0x22}, {0x3A, 0x26}, {0x29, 0x02},  // , . / ;
};

struct Library* s_ciaa = 0;
struct Interrupt s_interrupt;
struct Interrupt* s_saved = 0;          // keyboard.device's vector, given back by inputStop
uint8_t s_held = 0xFF;                  // the Atari key held: its raw key, $FF for none
uint8_t s_shift = 0;                    // bit 0 the left SHIFT, bit 1 the right
bool s_ctrl = false;

// Three raster line transitions of VHPOSR's vertical byte: at least two whole lines, 128 us.
void handshakeWait()
{
    uint8_t prev = (uint8_t)(*vhposrPointer >> 8);
    for (uint16_t lines = 3; lines;) {
        uint8_t now = (uint8_t)(*vhposrPointer >> 8);
        if (now != prev) {
            prev = now;
            lines--;
        }
    }
}

void consolKey(uint8_t bit, bool down)
{
    if (down)
        rt_in_consol = (uint8_t)(rt_in_consol & ~bit);
    else
        rt_in_consol = (uint8_t)(rt_in_consol | bit);
}

// CIA-A's serial port interrupt, through ciaa.resource, which has read and cleared the ICR: a
// whole key code is in SDR.
uint32_t keyboardHandler()
{
    uint8_t sdr = *ciaasdrPointer;
    // The handshake (HRM Appendix G): KDAT low for at least 85 us, by SP's output mode.
    *ciaacraPointer |= CIACRAF_SPMODE;
    handshakeWait();
    *ciaacraPointer &= (uint8_t)~CIACRAF_SPMODE;
    // SDR holds the code inverted and rotated left: the raw key in bits 0-6, bit 7 set on release.
    uint8_t code = (uint8_t)~sdr;
    code = (uint8_t)((code >> 1) | (code << 7));
    uint8_t raw = (uint8_t)(code & 0x7F);
    bool down = !(code & 0x80);
    switch (raw) {
    case kRawF1: consolKey(0x01, down); return 0;      // START
    case kRawF2: consolKey(0x02, down); return 0;      // SELECT
    case kRawF3: consolKey(0x04, down); return 0;      // OPTION
    case kRawLShift:
    case kRawRShift: {
        uint8_t bit = raw == kRawLShift ? 1 : 2;
        s_shift = (uint8_t)(down ? s_shift | bit : s_shift & ~bit);
        rt_in_skstat = (uint8_t)(s_shift ? rt_in_skstat & ~0x08 : rt_in_skstat | 0x08);
        return 0;
    }
    case kRawCtrl:
        s_ctrl = down;
        return 0;
    default:
        break;
    }
    if (!down) {
        if (raw == s_held) {
            s_held = 0xFF;
            rt_in_skstat = (uint8_t)(rt_in_skstat | 0x04);
        }
        return 0;
    }
    for (unsigned i = 0; i < sizeof kAtariKeys / sizeof kAtariKeys[0]; i++)
        if (kAtariKeys[i].rawkey == raw) {
            // POKEY: the code with the modifiers, SKSTAT bit 2 clear while it is held, and the
            // keyboard's IRQ request while IRQEN enables it.
            rt_in_kbcode = (uint8_t)(kAtariKeys[i].kbcode | (s_shift ? 0x40 : 0) |
                                     (s_ctrl ? 0x80 : 0));
            rt_in_skstat = (uint8_t)(rt_in_skstat & ~0x04);
            s_held = raw;
            if (rt_chip_latch[kIrqen] & 0x40)
                rt_in_irq = 1;
            break;
        }
    return 0;
}

}  // namespace

// After the takeover: the serial port's ICR vector, taken from keyboard.device.
bool inputStart()
{
    s_ciaa = (struct Library*)OpenResource((CONST_STRPTR)CIAANAME);
    if (!s_ciaa)
        return false;
    s_interrupt.is_Node.ln_Type = NT_INTERRUPT;
    s_interrupt.is_Node.ln_Pri = 0;
    s_interrupt.is_Node.ln_Name = (char*)"AlleyCat keyboard";
    s_interrupt.is_Data = 0;
    s_interrupt.is_Code = (void (*)())keyboardHandler;
    // AddICRVector returns 0, or the vector already there (keyboard.device's), which is taken.
    s_saved = AddICRVector(s_ciaa, CIAICRB_SP, &s_interrupt);
    if (s_saved) {
        RemICRVector(s_ciaa, CIAICRB_SP, s_saved);
        AddICRVector(s_ciaa, CIAICRB_SP, &s_interrupt);
    }
    return true;
}

// At each VBI, before the OS's VBI reads PORTA and TRIG0: the joystick in port 1. JOY1DAT holds
// two quadrature counters (HRM, "Reading the joystick"): up and left on the vertical one, down and
// right on the horizontal one.
void inputPoll()
{
    uint16_t j = *joy1datPointer;
    uint16_t y1 = (uint16_t)(j >> 9 & 1), y0 = (uint16_t)(j >> 8 & 1);
    uint16_t x1 = (uint16_t)(j >> 1 & 1), x0 = (uint16_t)(j & 1);
    uint8_t porta = 0xFF;
    if (y0 ^ y1)
        porta &= (uint8_t)~0x01;        // up
    if (x0 ^ x1)
        porta &= (uint8_t)~0x02;        // down
    if (y1)
        porta &= (uint8_t)~0x04;        // left
    if (x1)
        porta &= (uint8_t)~0x08;        // right
    rt_in_porta = porta;
    rt_in_trig0 = (*ciaapraPointer & CIAF_GAMEPORT1) ? 0x01 : 0x00;
}

// Before the hand back: keyboard.device's vector again.
void inputStop()
{
    if (!s_ciaa)
        return;
    RemICRVector(s_ciaa, CIAICRB_SP, &s_interrupt);
    if (s_saved)
        AddICRVector(s_ciaa, CIAICRB_SP, s_saved);
    s_saved = 0;
    s_ciaa = 0;
}
