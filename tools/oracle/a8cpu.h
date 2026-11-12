/* atari800's own 6502 core as a host library: the 6502 oracle (docs/cpu-oracle.md). */
#ifndef A8CPU_H
#define A8CPU_H

#include <stdint.h>

struct a8_regs {
	uint16_t pc;
	uint8_t a, x, y, s, p;
};

/* Results of a8_step. */
#define A8_OK        0
#define A8_CIM      -1   /* a crashing opcode (atari800's CIM) */
#define A8_HARDWARE -2   /* an access to an address a8_hardware marked */

/* Sabotages for the controls: each corrupts one flag of the core's result. */
#define A8_SABOTAGE_NONE     0
#define A8_SABOTAGE_CMP_C    1   /* CMP #imm with A == operand clears C */
#define A8_SABOTAGE_BCD_V    2   /* decimal ADC inverts V */

/* The 64 KB of guest memory (plus atari800's two pad bytes), all RAM. */
uint8_t *a8_mem(void);
/* Mark an address as hardware: an access stops the step with A8_HARDWARE. */
void a8_hardware(uint16_t addr, int on);
/* The last hardware access: address, value written (-1 for a read). */
void a8_last_hardware(uint16_t *addr, int *value);
/* Execute one instruction from r; r is updated. Returns A8_OK, A8_CIM or A8_HARDWARE, and the
   instruction's cycles (the core's ANTIC_xpos advance) in *cycles. */
int a8_step(struct a8_regs *r, int *cycles);
void a8_sabotage(int kind);

#endif
