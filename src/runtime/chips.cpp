// The chip registers as the runtime's C services see them (docs/runtime.md, "The chip
// registers"): chipRead and chipWrite, defined by runtime.h's inline forms (the latch, the
// platform's input state, and a machine with nothing else plugged in).

#include "runtime.h"

uint16_t g_chipReadUnknown = 0;

// The input state; a machine with nothing held until the platform's input starts.
volatile uint8_t rt_in_porta = 0xFF, rt_in_trig0 = 0x01, rt_in_consol = 0x07, rt_in_kbcode = 0xFF,
                 rt_in_skstat = 0xFF, rt_in_irq = 0;

void chipWrite(uint16_t a, uint8_t v) { chipWriteInline(a, v); }

uint8_t chipRead(uint16_t a) { return chipReadInline(a); }
