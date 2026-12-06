// Taking the machine from the OS and giving it back (Takeover.cpp).
#pragma once

// uint8_t and the rest come from the framework's SASCCompat.h, which the Makefile includes first.

#include "runtime.h"

// Real vertical blanks since the takeover (50 Hz PAL, 60 Hz NTSC).
extern volatile uint32_t g_vbiCount;
// The display's standard, from graphics.library at the takeover: NTSC (else PAL), and its frame's
// lines without interlace, 263 or 313. takeover() sets the presenter's top and the sound's
// periods by it.
extern bool g_ntsc;
extern uint16_t g_frameLines;
// Quit at this many vertical blanks (main's QUITAFTER argument); 0 for never.
extern uint32_t g_quitAfter;
// DLIs delivered (VbiDelivery.cpp).
extern uint32_t g_dliCount;
// Keyboard IRQs delivered (VbiDelivery.cpp).
extern uint32_t g_keyIrqs;
// VBIs that preempted the presenter's conversions, whose frames were dropped (entries.s).
extern "C" uint32_t g_vbiLate;

// Adapts the runtime to a 68010 or later CPU (Takeover.cpp); 0, or why it cannot run.
const char* cpuAdapt();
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

// The sound's chip memory and Paula (Audio.cpp): the memory before the takeover, the channels and
// the LED filter after it; each VBI's changed voices.
bool audioAlloc();
void audioStart();
void audioFlush(const SoundVoice v[kSoundChannels], uint8_t changed);
void audioStop();
void audioFree();

// Input (Input.cpp): the keyboard's interrupt after the takeover and before the hand back; the
// joystick sampled at each VBI.
bool inputStart();
void inputPoll();
void inputStop();
