// Taking the machine from the OS and giving it back (Takeover.cpp).
#pragma once

// uint8_t and the rest come from the framework's SASCCompat.h, which the Makefile includes first.

// Real vertical blanks since the takeover (50 Hz PAL).
extern volatile uint32_t g_vbiCount;
// Quit at this many vertical blanks (main's QUITAFTER argument); 0 for never.
extern uint32_t g_quitAfter;
// DLIs delivered (VbiDelivery.cpp).
extern uint32_t g_dliCount;
// VBIs that preempted the presenter's conversions, whose frames were dropped (entries.s).
extern "C" uint32_t g_vbiLate;

// Opens graphics.library, saves the OS display and interrupt state, and takes the display, the
// level-3 autovector (entries.s's rt_level3) and the scheduler. False if graphics.library does not open.
bool takeover();
// Gives everything back as it was saved; safe to call if takeover() failed.
void handBack();

// The presenter's chip memory and DMA (Display.cpp): the memory before the takeover, the copper,
// the bitplanes and the copper interrupt after it; a frame's list shows from the next VERTB.
bool displayAlloc();
void displayStart();
void displayShow(int list);
void displayFree();
