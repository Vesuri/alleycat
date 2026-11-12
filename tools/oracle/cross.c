/* The oracle cross-check: atari800's 6502 core against perfect6502, instruction by instruction
   (docs/cpu-oracle.md).

   stdin: the opcode table, one "XX MNEM mode" per line (python3 -m translator.decode --table).
   For each opcode, --cases cases: random registers and a random 64 KB, the instruction at a
   random address, and every third case a boundary variant of its mode (page crossing, zero
   page and pointer wrap, JMP ($xxFF), stack wrap, decimal digits at their edges, a compare of equal values). Both cores
   run the case from the same state; the check compares A, X, Y, S, P (NV-DIZC), PC, the
   cycles and all 64 KB.

   One deviation of atari800 from the netlist is known and modelled, not exempted: built
   without WRAP_ZPAGE, cpu.c reads the high byte of a (zp,X) or (zp),Y pointer at $00FF from
   $0100 instead of $0000. A case whose pointer is at $00FF and whose results differ counts as
   that deviation only if perfect6502, rerun with $0000 holding $0100's byte, then agrees with
   atari800 everywhere but $0000. Every (zp,X) and (zp),Y opcode must reproduce it, so the
   model stays a positive control. Anything else that differs fails.

   Prints one line per opcode and variant: cases, mismatches, and how many the model explains. */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "a8cpu.h"
#include "p6502.h"

#define MAXOPS 256

static struct { int op; char mnem[8]; char mode[8]; } ops[MAXOPS];
static int nops;

static uint64_t rng = 0x9e3779b97f4a7c15ull;
static uint32_t rnd(void)
{
	rng ^= rng << 13;
	rng ^= rng >> 7;
	rng ^= rng << 17;
	return (uint32_t) (rng >> 16);
}

static const char *variants[] = { "random", "page", "nopage", "zpwrap", "ptrwrap", "indwrap",
	"stackwrap", "bcd", "taken", "equal", NULL };
static int is(const char *a, const char *b) { return !strcmp(a, b); }

static int size_of(const char *mode)
{
	if (is(mode, "imp") || is(mode, "acc")) return 1;
	if (is(mode, "abs") || is(mode, "abx") || is(mode, "aby") || is(mode, "ind")) return 3;
	return 2;
}

static int stack_op(const char *m)
{
	return is(m, "PHA") || is(m, "PHP") || is(m, "PLA") || is(m, "PLP") || is(m, "RTS")
	    || is(m, "RTI") || is(m, "JSR") || is(m, "BRK") || is(m, "TXS") || is(m, "TSX");
}

static const uint8_t bcd_edges[] = { 0x00, 0x01, 0x09, 0x0a, 0x0f, 0x10, 0x19, 0x1a, 0x49,
	0x50, 0x79, 0x7f, 0x80, 0x89, 0x99, 0x9a, 0x9f, 0xa0, 0xf9, 0xfa, 0xff };
#define NBCD (sizeof bcd_edges)

/* The variants of a mode, in the order cases cycle through them */
static int pick_variant(int i, int k)
{
	const char *mo = ops[i].mode, *mn = ops[i].mnem;
	int list[8], n = 0;
	if (is(mo, "abx") || is(mo, "aby")) { list[n++] = 1; list[n++] = 2; }
	if (is(mo, "izy")) { list[n++] = 1; list[n++] = 2; list[n++] = 4; }
	if (is(mo, "izx")) list[n++] = 4;
	if (is(mo, "zpx") || is(mo, "zpy")) list[n++] = 3;
	if (is(mo, "ind")) list[n++] = 5;
	if (is(mo, "rel")) { list[n++] = 8; list[n++] = 1; }
	if (stack_op(mn)) list[n++] = 6;
	if (is(mn, "ADC") || is(mn, "SBC")) list[n++] = 7;
	if ((is(mn, "CMP") || is(mn, "CPX") || is(mn, "CPY"))
	    && (is(mo, "imm") || is(mo, "zp") || is(mo, "abs"))) list[n++] = 9;
	if (n == 0 || k % 3 != 0)
		return 0;
	return list[(k / 3) % n];
}

struct result { struct a8_regs r; int cycles; int status; };

/* The case's memory and registers */
static uint8_t mem0[65536], mem_a8[65536], mem_p[65536];

static void make_case(int i, int v, int k, struct a8_regs *r)
{
	const char *mo = ops[i].mode, *mn = ops[i].mnem;
	int size = size_of(mo);
	for (int a = 0; a < 65536; a += 4) {
		uint32_t w = rnd();
		memcpy(mem0 + a, &w, 4);
	}
	r->a = rnd();
	r->x = rnd();
	r->y = rnd();
	r->s = rnd();
	r->p = (rnd() & 0xcf) | 0x30;
	uint16_t pc = 0x0200 + rnd() % (0xefff - 0x0200);
	uint8_t lo = rnd(), hi = rnd();

	switch (v) {
	case 1:		/* page: the index or branch crosses a page */
		if (is(mo, "abx")) do { lo = rnd(); r->x = rnd(); } while (lo + r->x <= 0xff);
		else if (is(mo, "aby")) do { lo = rnd(); r->y = rnd(); } while (lo + r->y <= 0xff);
		else if (is(mo, "izy")) {
			lo = rnd() % 0xff;
			do { mem0[lo] = rnd(); r->y = rnd(); } while (mem0[lo] + r->y <= 0xff);
		} else if (is(mo, "rel")) {
			pc = (pc & 0xff00) | (0xf0 + rnd() % 0x0e);
			lo = 0x10 + rnd() % 0x60;
		}
		break;
	case 2:		/* nopage */
		if (is(mo, "abx")) do { lo = rnd(); r->x = rnd(); } while (lo + r->x > 0xff);
		else if (is(mo, "aby")) do { lo = rnd(); r->y = rnd(); } while (lo + r->y > 0xff);
		else if (is(mo, "izy")) {
			lo = rnd() % 0xff;
			do { mem0[lo] = rnd(); r->y = rnd(); } while (mem0[lo] + r->y > 0xff);
		}
		break;
	case 3:		/* zpwrap: the zero page index wraps */
		if (is(mo, "zpx")) do { lo = rnd(); r->x = rnd(); } while (lo + r->x <= 0xff);
		else do { lo = rnd(); r->y = rnd(); } while (lo + r->y <= 0xff);
		break;
	case 4:		/* ptrwrap: the pointer's two bytes straddle $00FF/$0000 */
		if (is(mo, "izx")) lo = (uint8_t) (0xff - r->x);
		else lo = 0xff;
		break;
	case 5:		/* indwrap: JMP ($xxFF) */
		lo = 0xff;
		break;
	case 6: {	/* stackwrap */
		static const uint8_t s[] = { 0x00, 0x01, 0x02, 0xfe, 0xff };
		r->s = s[(k / 3) % 5];
		break;
	}
	case 7:		/* bcd: decimal mode with digits at their edges */
		r->p |= 0x08;
		r->a = bcd_edges[rnd() % NBCD];
		if (is(mo, "imm")) lo = bcd_edges[rnd() % NBCD];
		break;
	case 8:		/* taken: the branch condition holds */
		break;
	case 9: {	/* equal: the compared register equals the operand */
		uint8_t reg = is(mn, "CPX") ? r->x : is(mn, "CPY") ? r->y : r->a;
		if (is(mo, "imm")) lo = reg;
		else if (is(mo, "zp")) mem0[lo] = reg;
		else mem0[(uint16_t) (lo | hi << 8)] = reg;
		break;
	}
	}
	if (is(mo, "rel") && (v == 8 || v == 1)) {
		/* make the branch taken */
		int op = ops[i].op, flag = (op >> 6) & 3, want = (op >> 5) & 1;
		uint8_t bit = flag == 0 ? 0x80 : flag == 1 ? 0x40 : flag == 2 ? 0x01 : 0x02;
		r->p = want ? (r->p | bit) : (r->p & ~bit);
		if (v == 8 && (k & 8)) lo = 0x80 | rnd();	/* backwards */
	}
	/* keep the code clear of the stack byte the setup's PHA writes, and of the top of memory */
	for (;;) {
		int clash = 0;
		for (int b = 0; b < size; b++)
			if ((uint16_t) (pc + b) == 0x100 + r->s)
				clash = 1;
		if (!clash)
			break;
		pc += 0x200;
	}
	mem0[0x100 + r->s] = r->p;
	mem0[pc] = ops[i].op;
	if (size > 1) mem0[(uint16_t) (pc + 1)] = lo;
	if (size > 2) mem0[(uint16_t) (pc + 2)] = hi;
	r->pc = pc;
}

/* The case's pointer is at $00FF: atari800's zp-pointer-wrap deviation applies */
static int zp_pointer_wrap(int i, const struct a8_regs *in)
{
	uint8_t zp = mem0[(uint16_t) (in->pc + 1)];
	if (is(ops[i].mode, "izy")) return zp == 0xff;
	if (is(ops[i].mode, "izx")) return (uint8_t) (zp + in->x) == 0xff;
	return 0;
}

static int same(const struct a8_regs *a, int ca, const struct a8_regs *b, int cb)
{
	return ca == cb && a->pc == b->pc && a->a == b->a && a->x == b->x && a->y == b->y
	    && a->s == b->s && (a->p & 0xcf) == (b->p & 0xcf);
}

static void show(const char *who, const struct a8_regs *r, int cyc)
{
	printf("    %-10s PC=%04X A=%02X X=%02X Y=%02X S=%02X P=%02X cycles=%d\n", who, r->pc,
	       r->a, r->x, r->y, r->s, r->p & 0xcf, cyc);
}

int main(int argc, char **argv)
{
	int cases = 60, sab = A8_SABOTAGE_NONE, shown_max = 3;
	for (int i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "--cases") && i + 1 < argc) cases = atoi(argv[++i]);
		else if (!strcmp(argv[i], "--seed") && i + 1 < argc) rng ^= strtoull(argv[++i], 0, 0) * 0x2545f4914f6cdd1dull;
		else if (!strcmp(argv[i], "--sabotage") && i + 1 < argc) {
			const char *s = argv[++i];
			sab = !strcmp(s, "cmp-c") ? A8_SABOTAGE_CMP_C : !strcmp(s, "bcd-v") ? A8_SABOTAGE_BCD_V : -1;
			if (sab < 0) { fprintf(stderr, "cross: unknown sabotage %s\n", s); return 2; }
		} else { fprintf(stderr, "usage: cross [--cases N] [--seed S] [--sabotage cmp-c|bcd-v] < table\n"); return 2; }
	}
	char line[100];
	while (fgets(line, sizeof line, stdin)) {
		if (nops == MAXOPS) return 2;
		if (sscanf(line, "%x %7s %7s", &ops[nops].op, ops[nops].mnem, ops[nops].mode) == 3)
			nops++;
	}
	if (nops == 0) { fprintf(stderr, "cross: no opcodes on stdin\n"); return 2; }
	a8_sabotage(sab);
	p6502_init();

	long total = 0, bad = 0, unexplained = 0, explained = 0;
	int needed = 0, missing = 0;
	for (int i = 0; i < nops; i++) {
		int n[16] = { 0 }, m[16] = { 0 }, x[16] = { 0 }, shown = 0, wraps = 0;
		for (int k = 0; k < cases; k++) {
			struct a8_regs in, ra, rp;
			int v = pick_variant(i, k);
			make_case(i, v, k, &in);
			memcpy(mem_p, mem0, sizeof mem_p);
			memcpy(a8_mem(), mem0, 65536);
			a8_mem()[65536] = a8_mem()[65537] = 0;
			ra = in;
			int ca, st = a8_step(&ra, &ca);
			memcpy(mem_a8, a8_mem(), 65536);
			rp = in;
			int cp = p6502_step(&rp, mem_p);
			if (cp < 0) { fprintf(stderr, "cross: perfect6502 did not finish $%02X\n", ops[i].op); return 2; }
			n[v]++;
			total++;
			if (st == A8_OK && same(&ra, ca, &rp, cp) && !memcmp(mem_a8, mem_p, 65536))
				continue;
			m[v]++;
			bad++;
			if (st == A8_OK && zp_pointer_wrap(i, &in)) {
				struct a8_regs rq = in;
				memcpy(mem_p, mem0, sizeof mem_p);
				mem_p[0x0000] = mem0[0x0100];
				int cq = p6502_step(&rq, mem_p);
				if (cq >= 0 && same(&ra, ca, &rq, cq) && !memcmp(mem_a8 + 1, mem_p + 1, 65535)) {
					x[v]++;
					explained++;
					wraps++;
					continue;
				}
			}
			unexplained++;
			if (shown++ < shown_max) {
				int at = -1;
				for (int a = 0; a < 65536 && at < 0; a++)
					if (mem_a8[a] != mem_p[a]) at = a;
				printf("  mismatch $%02X %s %s, %s: code %02X %02X %02X\n", ops[i].op, ops[i].mnem,
				       ops[i].mode, variants[v], mem0[in.pc], mem0[(uint16_t) (in.pc + 1)],
				       mem0[(uint16_t) (in.pc + 2)]);
				show("in", &in, 0);
				show("atari800", &ra, ca);
				show("perfect", &rp, cp);
				if (st != A8_OK) printf("    atari800 status %d\n", st);
				if (at >= 0) printf("    memory differs first at $%04X: atari800 %02X, perfect %02X\n", at, mem_a8[at], mem_p[at]);
			}
		}
		if (is(ops[i].mode, "izx") || is(ops[i].mode, "izy")) {
			needed++;
			if (!wraps) {
				printf("  $%02X %s %s: the zp-pointer-wrap deviation was not reproduced\n",
				       ops[i].op, ops[i].mnem, ops[i].mode);
				missing++;
			}
		}
		for (int v = 0; variants[v]; v++) {
			if (!n[v])
				continue;
			printf("%02X %-4s %-4s %-9s %4d cases %4d mismatches %4d zp-pointer-wrap %s\n",
			       ops[i].op, ops[i].mnem, ops[i].mode, variants[v], n[v], m[v], x[v],
			       m[v] == x[v] ? "ok" : "MISMATCH");
		}
		fflush(stdout);
	}
	printf("cross: %d opcodes, %ld cases, %ld mismatches: %ld zp-pointer-wrap (reproduced on %d "
	       "of %d indirect opcodes), %ld unexplained\n", nops, total, bad, explained,
	       needed - missing, needed, unexplained);
	if (total == 0) return 1;
	return unexplained || missing ? 1 : 0;
}
