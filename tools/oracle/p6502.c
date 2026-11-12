/* perfect6502, the NMOS 6502 netlist, driven one instruction at a time (docs/cpu-oracle.md).

   The bus and register functions are perfect6502.c's (pinned in manifest/oracle.tsv), copied
   because perfect6502.c serves every memory cycle from its own memory[] in a static function,
   and this driver must decide, at each opcode fetch (the SYNC pin), what the chip is served.

   The netlist has no register write path, so each case loads its registers by running a setup
   program served from an overlay (reads only; it never touches memory):

     LDX #s  TXS  LDA #p  PHA  LDA #a  LDX #x  LDY #y  PLP  JMP pc

   PHA writes p to $0100+s, a free stack byte that the case already holds (the generator puts
   p there), so after the setup memory is exactly the case's. The tenth fetch is the
   instruction under test, served from memory with the overlay cleared. Its cycles are the
   memory cycles from its fetch to the next one (the 6502 accesses memory every cycle). The
   next opcode is served as NOP, whose execution completes the instruction's last register
   write; the registers are read at the fetch after the NOP, and that fetch is served as JMP to
   the next case's setup program. */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "types.h"
#include "netlist_sim.h"
#include "netlist_6502.h"

#include "p6502.h"

/* The SYNC pin: visual6502's node 539, commented out in netlist_6502.h */
#define NODE_SYNC 539
#define SETUP_LEN 16

enum { WAIT_SETUP, SETUP, TEST, SETTLE, DONE };

static void *chip;
static uint8_t *mem_;
static uint8_t scratch[65536];
static uint8_t over[65536];
static uint8_t over_on[65536];
static int state, nfetch, cyc, cycles;
static int booting;		/* the reset sequence fetches before it reads the vector */
static uint16_t base = 0xF000, newpc;
static struct a8_regs want, got;

static uint16_t readAddressBus(void *s)
{
	return readNodes(s, 16, (nodenum_t[]){ ab0, ab1, ab2, ab3, ab4, ab5, ab6, ab7, ab8, ab9,
		ab10, ab11, ab12, ab13, ab14, ab15 });
}
static uint8_t readDataBus(void *s)
{
	return readNodes(s, 8, (nodenum_t[]){ db0, db1, db2, db3, db4, db5, db6, db7 });
}
static void writeDataBus(void *s, uint8_t d)
{
	writeNodes(s, 8, (nodenum_t[]){ db0, db1, db2, db3, db4, db5, db6, db7 }, d);
}
static uint8_t readA(void *s) { return readNodes(s, 8, (nodenum_t[]){ a0, a1, a2, a3, a4, a5, a6, a7 }); }
static uint8_t readX(void *s) { return readNodes(s, 8, (nodenum_t[]){ x0, x1, x2, x3, x4, x5, x6, x7 }); }
static uint8_t readY(void *s) { return readNodes(s, 8, (nodenum_t[]){ y0, y1, y2, y3, y4, y5, y6, y7 }); }
static uint8_t readP(void *s) { return readNodes(s, 8, (nodenum_t[]){ p0, p1, p2, p3, p4, p5, p6, p7 }); }
static uint8_t readSP(void *s) { return readNodes(s, 8, (nodenum_t[]){ s0, s1, s2, s3, s4, s5, s6, s7 }); }

static void put(uint16_t a, uint8_t v)
{
	over[a] = v;
	over_on[a] = 1;
}

static void put_setup(void)
{
	const uint8_t p[SETUP_LEN] = { 0xa2, want.s, 0x9a, 0xa9, want.p, 0x48, 0xa9, want.a,
		0xa2, want.x, 0xa0, want.y, 0x28, 0x4c, (uint8_t) want.pc, (uint8_t) (want.pc >> 8) };
	for (int i = 0; i < SETUP_LEN; i++)
		put((uint16_t) (base + i), p[i]);
}

static int overlaps(uint16_t a, int n, uint16_t b, int m)
{
	for (int i = 0; i < n; i++)
		for (int j = 0; j < m; j++)
			if ((uint16_t) (a + i) == (uint16_t) (b + j))
				return 1;
	return 0;
}

/* An opcode fetch at a, before it is served */
static void on_fetch(uint16_t a)
{
	switch (state) {
	case WAIT_SETUP:
		if (a != base && booting)
			break;
		if (a != base) {
			fprintf(stderr, "p6502: fetch at $%04X, expected the setup at $%04X\n", a, base);
			exit(2);
		}
		booting = 0;
		state = SETUP;
		nfetch = 1;
		break;
	case SETUP:
		if (++nfetch < 10)
			break;
		memset(over_on, 0, sizeof over_on);
		state = TEST;
		cyc = 0;
		break;
	case TEST:
		cycles = cyc;
		newpc = a;
		state = SETTLE;
		put(a, 0xea);
		break;
	case SETTLE:
		got.pc = newpc;
		got.a = readA(chip);
		got.x = readX(chip);
		got.y = readY(chip);
		got.s = readSP(chip);
		got.p = readP(chip);
		memset(over_on, 0, sizeof over_on);
		base = overlaps(a, 3, 0xF000, SETUP_LEN) ? 0x1000 : 0xF000;
		put(a, 0x4c);
		put((uint16_t) (a + 1), (uint8_t) base);
		put((uint16_t) (a + 2), (uint8_t) (base >> 8));
		state = DONE;
		break;
	}
}

/* One half cycle; the memory access is on the rising clock, as in perfect6502.c. */
static void half(void)
{
	BOOL clk = isNodeHigh(chip, clk0);
	setNode(chip, clk0, !clk);
	recalcNodeList(chip);
	if (clk)
		return;
	uint16_t a = readAddressBus(chip);
	if (isNodeHigh(chip, rw)) {
		if (isNodeHigh(chip, NODE_SYNC))
			on_fetch(a);
		writeDataBus(chip, over_on[a] ? over[a] : mem_[a]);
	} else {
		mem_[a] = readDataBus(chip);
	}
	cyc++;
}

void p6502_init(void)
{
	nodenum_t nodes = sizeof(netlist_6502_node_is_pullup) / sizeof(*netlist_6502_node_is_pullup);
	nodenum_t transistors = sizeof(netlist_6502_transdefs) / sizeof(*netlist_6502_transdefs);
	chip = setupNodesAndTransistors(netlist_6502_transdefs, netlist_6502_node_is_pullup,
					nodes, transistors, vss, vcc);
	mem_ = scratch;
	put(0xfffc, (uint8_t) base);
	put(0xfffd, (uint8_t) (base >> 8));
	setNode(chip, res, 0);
	setNode(chip, clk0, 1);
	setNode(chip, rdy, 1);
	setNode(chip, so, 0);
	setNode(chip, irq, 1);
	setNode(chip, nmi, 1);
	stabilizeChip(chip);
	state = DONE;		/* no fetch is handled while RESET is held */
	for (int i = 0; i < 16; i++)
		half();
	setNode(chip, res, 1);
	recalcNodeList(chip);
	state = WAIT_SETUP;
	booting = 1;
}

int p6502_step(struct a8_regs *r, uint8_t *mem)
{
	want = *r;
	mem_ = mem;
	put_setup();
	for (int n = 0; n < 2 * 400 && state != DONE; n++)
		half();
	if (state != DONE)
		return -1;
	state = WAIT_SETUP;
	mem_ = scratch;
	*r = got;
	return cycles;
}
