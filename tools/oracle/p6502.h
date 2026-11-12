/* perfect6502, the NMOS 6502 netlist, driven one instruction at a time (docs/cpu-oracle.md). */
#ifndef P6502_H
#define P6502_H

#include <stdint.h>
#include "a8cpu.h"

void p6502_init(void);
/* Run one instruction from r over mem (64 KB, updated): load the registers through a setup
   program served from an overlay, run the instruction, settle it with a NOP, read back.
   Returns the cycles from the instruction's opcode fetch to the next one, or -1 if the chip
   never fetched the next opcode. */
int p6502_step(struct a8_regs *r, uint8_t *mem);

#endif
