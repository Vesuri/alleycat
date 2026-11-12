/* atari800's own 6502 core as a host library: the 6502 oracle (docs/cpu-oracle.md).

   cpu.c is compiled from the reference's tree (tools/atari800/build.sh: the pinned 7.2.1
   source, the ALLEYCAT patches, the configure run) with the reference's flags, so the oracle
   executes the reference's code. This file supplies what cpu.c links against: flat RAM, the
   ANTIC cycle counter cpu.c counts cycles in, and loud stops for the hardware, escape and
   state-save calls an instruction test must never reach. */

#include "config.h"
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "antic.h"
#include "cpu.h"
#include "esc.h"
#include "memory.h"
#include "statesav.h"
#include "libatari800/cpu_crash.h"
#include "libatari800/statesav.h"

#include "a8cpu.h"

extern UBYTE CPU_delayed_nmi;	/* cpu.c, not in cpu.h */

/* What cpu.c links against */
UBYTE MEMORY_mem[65536 + 2];
UBYTE MEMORY_attrib[65536];
int ANTIC_xpos;
int ANTIC_xpos_limit;
int ANTIC_wsync_halt;
jmp_buf libatari800_cpu_crash;
int libatari800_continue_on_brk = 1;	/* BRK runs as the 6502's BRK */
statesav_tags_t *LIBATARI800_StateSav_tags;

static jmp_buf hw_stop;		/* _setjmp: no signal mask to save */
static uint16_t hw_addr;
static int hw_value;
static int sabotage;

static void never(const char *what)
{
	fprintf(stderr, "a8cpu: %s reached; the oracle has no machine behind the CPU\n", what);
	abort();
}

UBYTE MEMORY_HwGetByte(UWORD addr, int safe)
{
	(void) safe;
	hw_addr = addr;
	hw_value = -1;
	_longjmp(hw_stop, 1);
}

void MEMORY_HwPutByte(UWORD addr, UBYTE byte)
{
	hw_addr = addr;
	hw_value = byte;
	_longjmp(hw_stop, 1);
}

void ESC_Run(UBYTE esc_code) { (void) esc_code; never("ESC_Run"); }
void MEMORY_StateSave(UBYTE v) { (void) v; never("MEMORY_StateSave"); }
void MEMORY_StateRead(UBYTE v, UBYTE s) { (void) v; (void) s; never("MEMORY_StateRead"); }
void StateSav_SaveUBYTE(const UBYTE *d, int n) { (void) d; (void) n; never("StateSav"); }
void StateSav_SaveUWORD(const UWORD *d, int n) { (void) d; (void) n; never("StateSav"); }
void StateSav_ReadUBYTE(UBYTE *d, int n) { (void) d; (void) n; never("StateSav"); }
void StateSav_ReadUWORD(UWORD *d, int n) { (void) d; (void) n; never("StateSav"); }
ULONG StateSav_Tell(void) { never("StateSav"); return 0; }

uint8_t *a8_mem(void)
{
	return MEMORY_mem;
}

void a8_hardware(uint16_t addr, int on)
{
	MEMORY_attrib[addr] = on ? MEMORY_HARDWARE : MEMORY_RAM;
}

void a8_last_hardware(uint16_t *addr, int *value)
{
	*addr = hw_addr;
	*value = hw_value;
}

void a8_sabotage(int kind)
{
	sabotage = kind;
}

int a8_step(struct a8_regs *r, int *cycles)
{
	volatile int status = A8_OK;
	UBYTE op = MEMORY_mem[r->pc];
	UBYTE operand = MEMORY_mem[(UWORD) (r->pc + 1)];
	UBYTE a_in = r->a, p_in = r->p;

	CPU_regPC = r->pc;
	CPU_regA = r->a;
	CPU_regX = r->x;
	CPU_regY = r->y;
	CPU_regS = r->s;
	CPU_regP = (UBYTE) ((r->p & 0xcf) | 0x30);	/* cpu.c keeps B and bit 5 set */
	CPU_PutStatus();
	CPU_IRQ = 0;
	CPU_delayed_nmi = 0;
	ANTIC_wsync_halt = 0;
	ANTIC_xpos = 0;
	CPU_cim_encountered = FALSE;

	if (_setjmp(hw_stop))
		status = A8_HARDWARE;
	else if (setjmp(libatari800_cpu_crash))
		status = A8_CIM;
	else
		CPU_GO(1);	/* runs until ANTIC_xpos reaches 1: exactly one instruction */

	CPU_GetStatus();
	r->pc = CPU_regPC;
	r->a = CPU_regA;
	r->x = CPU_regX;
	r->y = CPU_regY;
	r->s = CPU_regS;
	r->p = CPU_regP;
	*cycles = ANTIC_xpos;

	if (status == A8_OK) {
		if (sabotage == A8_SABOTAGE_CMP_C && op == 0xc9 && a_in == operand)
			r->p &= (UBYTE) ~CPU_C_FLAG;
		if (sabotage == A8_SABOTAGE_BCD_V && (p_in & CPU_D_FLAG)
		    && (op == 0x69 || op == 0x65 || op == 0x75 || op == 0x6d || op == 0x7d
			|| op == 0x79 || op == 0x61 || op == 0x71))
			r->p ^= CPU_V_FLAG;
	}
	return status;
}
