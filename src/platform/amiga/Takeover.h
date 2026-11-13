// Taking the machine from the OS and giving it back (Takeover.cpp).
#pragma once

// uint8_t and the rest come from the framework's SASCCompat.h, which the Makefile includes first.

// Real vertical blanks since the takeover (50 Hz PAL).
extern volatile uint32_t g_vbiCount;
// Quit at this many vertical blanks (main's QUITAFTER argument); 0 for never.
extern uint32_t g_quitAfter;

// Opens graphics.library, saves the OS display and interrupt state, and takes the display, the
// level-3 autovector (entries.s's rt_level3) and the scheduler. False if graphics.library does not open.
bool takeover();
// Gives everything back as it was saved; safe to call if takeover() failed.
void handBack();
