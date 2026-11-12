/* Klaus Dormann's 6502 tests on atari800's core (docs/cpu-oracle.md).

   usage: klaus [--sabotage cmp-c|bcd-v] FILE LOAD START [MAX_INSTRUCTIONS]

   The tests are b2's builds (pinned in manifest/oracle.tsv): the functional test (6502.bin,
   the whole 64 KB, from $0400) and the decimal test for the NMOS 6502 (d0.bin, at $0200, from
   $0200: every ADC and SBC in decimal mode over all 256 x 256 operands and both carries,
   invalid digits included, with A, N, V, Z and C checked). Both end by storing a result at
   $FF00: 0 is a pass. A trap is a JMP or branch to itself: the PC does not move. */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <libgen.h>

#include "a8cpu.h"

int main(int argc, char **argv)
{
	if (argc > 2 && !strcmp(argv[1], "--sabotage")) {
		int kind = !strcmp(argv[2], "cmp-c") ? A8_SABOTAGE_CMP_C
			 : !strcmp(argv[2], "bcd-v") ? A8_SABOTAGE_BCD_V : -1;
		if (kind < 0) {
			fprintf(stderr, "klaus: unknown sabotage %s\n", argv[2]);
			return 2;
		}
		a8_sabotage(kind);
		argv += 2;
		argc -= 2;
	}
	if (argc < 4) {
		fprintf(stderr, "usage: klaus [--sabotage cmp-c|bcd-v] FILE LOAD START [MAX_INSTRUCTIONS]\n");
		return 2;
	}
	unsigned load = strtoul(argv[2], 0, 16), start = strtoul(argv[3], 0, 16);
	long max = argc > 4 ? atol(argv[4]) : 200000000L;
	FILE *f = fopen(argv[1], "rb");
	const char *name = basename(argv[1]);
	if (!f) { perror(name); return 2; }
	uint8_t *mem = a8_mem();
	memset(mem, 0, 65536 + 2);
	size_t n = fread(mem + load, 1, 65536 - load, f);
	fclose(f);
	if (n == 0) { fprintf(stderr, "klaus: %s is empty\n", name); return 2; }
	a8_hardware(0xff00, 1);

	struct a8_regs r = { (uint16_t) start, 0, 0, 0, 0xff, 0x34 };
	long insns = 0, cycles = 0;
	for (; insns < max; insns++) {
		uint16_t pc = r.pc;
		int cyc, st = a8_step(&r, &cyc);
		cycles += cyc;
		if (st == A8_HARDWARE) {
			uint16_t a;
			int v;
			a8_last_hardware(&a, &v);
			if (a != 0xff00 || v < 0) {
				printf("klaus: %s: access to $%04X at $%04X\n", name, a, pc);
				return 1;
			}
			printf("klaus: %s: result %d at $%04X after %ld instructions, %ld cycles: %s\n",
			       name, v, pc, insns + 1, cycles, v == 0 ? "pass" : "FAIL");
			return v == 0 ? 0 : 1;
		}
		if (st != A8_OK) {
			printf("klaus: %s: status %d at $%04X\n", name, st, pc);
			return 1;
		}
		if (r.pc == pc) {
			printf("klaus: %s: trap at $%04X after %ld instructions: FAIL "
			       "(A=%02X X=%02X Y=%02X S=%02X P=%02X)\n", name, pc, insns, r.a, r.x,
			       r.y, r.s, r.p);
			return 1;
		}
	}
	printf("klaus: %s: no result after %ld instructions: FAIL\n", name, max);
	return 1;
}
