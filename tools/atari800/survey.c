/* survey.c: refrun's --survey mode, the external-surface survey (docs/external-surface.md).
 *
 * Aggregates, over a whole run, what the guest uses outside its own RAM: executed code per
 * interrupt context, the memory operands of every instruction (decoded from the registers
 * before it runs, checked against the chip hooks and the RAM writer array), chip register
 * values and the scanlines they are accessed on, control transfers between RAM and ROM,
 * decimal mode, writes to code (with the old and new byte), the display lists ANTIC fetches,
 * each instruction's bytes at its first execution, and the traced control-flow edges out of RAM
 * code: every non-sequential step that is not an interrupt entry or an RTI (taken branches,
 * jumps, calls and returns; the static map checks them, docs/static-map.md). survey_close writes
 * OUTDIR/survey.txt; tools/survey.py reads it.
 */
#include "config.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "atari.h"
#include "antic.h"
#include "cpu.h"
#include "gtia.h"
#include "memory.h"
#include "pokey.h"
#include "survey.h"

enum { C_MAIN, C_VBI, C_DLI, C_IRQ, C_NMI, NCTX };
static const char *ctx_name[NCTX] = {"main", "vbi", "dli", "irq", "nmi"};

/* operand modes and accesses */
enum { M_IMP, M_IMM, M_REL, M_ZP, M_ZPX, M_ZPY, M_ABS, M_ABX, M_ABY, M_IZX, M_IZY, M_IND, M_JSR, M_JMP };
enum { A_NONE = 0, A_R = 1, A_W = 2, A_RW = 3 };
static unsigned char op_mode[256], op_acc[256];

/* pair kinds */
enum { K_READ = 1, K_WRITE, K_XFER, K_OPVAR, K_DECIMAL, K_DSET, K_CODEW, K_IND, K_RTI, K_EAMISS,
       K_EDGE };
static const char *kind_name[] = {"", "read", "write", "xfer", "opvar", "decimal", "dset",
                                  "codewrite", "ind", "rti-unmatched", "ea-mismatch", "edge"};

#define HASH_BITS 21
#define HASH_SIZE (1u << HASH_BITS)
typedef struct { unsigned long long key; unsigned long count; } Pair;
static Pair *pairs;
static unsigned long n_pairs;

#define NREG 68
#define NLINE 312
static unsigned long exec_n[2][NCTX][65536];
static short first_op[65536];
/* the instruction's bytes at its first execution, packed low byte first */
static long first_bytes[65536];
static unsigned long hw_val[2][2][NREG][256];
static unsigned long hw_line[2][2][NREG][NCTX][NLINE];
static unsigned hw_frame_writes[NREG], hw_frame_max[2][NREG];
static unsigned long frames[2], ints[2][NCTX];
static unsigned ints_frame[NCTX], ints_max[2][NCTX];   /* interrupts per frame, and the most */
/* ALLEYCAT_SURVEY_SABOTAGE set: abs,X ignores X, so the self-checks must fail (make survey) */
static int sabotage;
/* game phase, code outside the OS ROM: 1 if a RAM byte's first access was a read, 2 a write */
static UBYTE first_acc[65536];

/* the interrupt context stack: the context and S at the handler's first instruction */
static struct { int ctx; int s_in; } cstack[64];
static int csp, pop_pending;

static int enabled, phase;
static unsigned long split_frame;
static const char *split_name;
static unsigned long cur_frame;
static int int_pending = -1;     /* the kind of an interrupt entered since the last instruction */
static UWORD int_pc, prev_pc;
static int prev_op = -1;

/* the instruction being executed: its predicted memory operand */
static struct {
	int valid, acc, hw, seen;   /* seen: A_R and A_W bits from the chip hooks */
	UWORD pc, ea;
} pend;

/* display lists: the instructions ANTIC fetched this frame */
#define MAX_DL 600
static struct { int ypos; UWORD at, operand; UBYTE ir; } dl_this[MAX_DL];
static int n_dl, dl_overflow;
static char dl_regs[160];
typedef struct { char *sig; int phase; unsigned long first, last, count; } DlEntry;
#define DL_TABLE 16384
static DlEntry dl_table[DL_TABLE];
static unsigned long n_dl_sigs;

static void fail(const char *msg)
{
	fprintf(stderr, "refrun: survey: %s\n", msg);
	exit(6);
}

static void init_ops(void)
{
	int op;
	for (op = 0; op < 256; op++) {
		int cc = op & 3, aaa = op >> 5, bbb = (op >> 2) & 7, m = M_IMP, a = A_NONE;
		if (cc == 1 || cc == 3) {
			static const int modes[8] = {M_IZX, M_ZP, M_IMM, M_ABS, M_IZY, M_ZPX, M_ABY, M_ABX};
			m = modes[bbb];
			if (cc == 3 && (aaa == 4 || aaa == 5) && (bbb == 5 || bbb == 7))
				m = bbb == 5 ? M_ZPY : M_ABY;   /* SAX/LAX zp,Y; SHA/LAX abs,Y */
			if (m != M_IMM)
				a = aaa == 4 ? A_W : aaa == 5 ? A_R : cc == 1 ? A_R : A_RW;
		}
		else if (cc == 2) {
			switch (bbb) {
			case 0: m = aaa >= 4 ? M_IMM : M_IMP; break;
			case 1: m = M_ZP; break;
			case 3: m = M_ABS; break;
			case 5: m = (aaa == 4 || aaa == 5) ? M_ZPY : M_ZPX; break;
			case 7: m = (aaa == 4 || aaa == 5) ? M_ABY : M_ABX; break;
			default: m = M_IMP;
			}
			if (m != M_IMP && m != M_IMM)
				a = aaa == 4 ? A_W : aaa == 5 ? A_R : A_RW;
			/* $x2 with aaa < 4 and $x2/$xA columns with bbb 4 are KIL; $1A.. NOP: implied */
		}
		else {
			switch (bbb) {
			case 0:
				m = aaa == 1 ? M_JSR : aaa >= 4 ? M_IMM : M_IMP;
				break;
			case 1: m = M_ZP; a = aaa == 4 ? A_W : A_R; break;
			case 3:
				if (aaa == 2) m = M_JMP;
				else if (aaa == 3) { m = M_IND; a = A_R; }
				else { m = M_ABS; a = aaa == 4 ? A_W : A_R; }
				break;
			case 4: m = M_REL; break;
			case 5: m = M_ZPX; a = aaa == 4 ? A_W : A_R; break;
			case 7: m = M_ABX; a = aaa == 4 ? A_W : A_R; break;
			default: m = M_IMP;
			}
			/* the unofficial NOPs with operands skip them in atari800 without reading */
			if ((bbb == 1 && (aaa == 0 || aaa == 2 || aaa == 3)) || (bbb == 3 && aaa == 0)
			    || (bbb == 5 && aaa != 4 && aaa != 5) || (bbb == 7 && aaa != 4 && aaa != 5))
				a = A_NONE;
		}
		op_mode[op] = m;
		op_acc[op] = a;
	}
}

static int op_len(int op)
{
	switch (op_mode[op]) {
	case M_IMP: return 1;
	case M_ABS: case M_ABX: case M_ABY: case M_IND: case M_JSR: case M_JMP: return 3;
	default: return 2;
	}
}

static void pair_add(int kind, int ctx, unsigned pc, unsigned addr, unsigned extra)
{
	unsigned long long key = ((unsigned long long) kind << 52) | ((unsigned long long) phase << 51)
	                         | ((unsigned long long) ctx << 48) | ((unsigned long long) (extra & 0xffff) << 32)
	                         | ((unsigned long long) (pc & 0xffff) << 16) | (addr & 0xffff);
	unsigned long long h = key * 0x9e3779b97f4a7c15ULL;
	unsigned i = (unsigned) (h >> (64 - HASH_BITS));
	for (;;) {
		if (pairs[i].count == 0) {
			if (++n_pairs > HASH_SIZE / 2)
				fail("pair table full");
			pairs[i].key = key;
			pairs[i].count = 1;
			return;
		}
		if (pairs[i].key == key) {
			pairs[i].count++;
			return;
		}
		i = (i + 1) & (HASH_SIZE - 1);
	}
}

static int cur_ctx(void)
{
	return csp ? cstack[csp - 1].ctx : C_MAIN;
}

/* GTIA repeats every $20 bytes, POKEY and ANTIC every $10, PIA every 4; other pages -1 */
static int hw_reg(UWORD addr)
{
	switch (addr & 0xff00) {
	case 0xd000: return addr & 0x1f;
	case 0xd200: return 0x20 + (addr & 0x0f);
	case 0xd300: return 0x30 + (addr & 0x03);
	case 0xd400: return 0x34 + (addr & 0x0f);
	default: return -1;
	}
}

static unsigned reg_addr(int r)
{
	if (r < 0x20) return 0xd000 + r;
	if (r < 0x30) return 0xd200 + r - 0x20;
	if (r < 0x34) return 0xd300 + r - 0x30;
	return 0xd400 + r - 0x34;
}

/* a RAM or ROM operand: recorded for code outside the OS ROM, in OS RAM or in ROM */
static void note_mem(int kind, UWORD pc, unsigned addr)
{
	if (phase == 1 && pc < 0xc000 && MEMORY_attrib[addr] == MEMORY_RAM && !first_acc[addr])
		first_acc[addr] = kind == K_READ ? 1 : 2;
	if (pc < 0xc000 && (addr < 0x480 || addr >= 0xc000) && MEMORY_attrib[addr] != MEMORY_HARDWARE)
		pair_add(kind, cur_ctx(), pc, addr, 0);
}

/* Check the previous instruction's predicted operand against what the hooks saw. */
static void verify(void)
{
	if (!pend.valid)
		return;
	pend.valid = 0;
	if (pend.hw) {
		if ((pend.acc & ~pend.seen) != 0)
			pair_add(K_EAMISS, cur_ctx(), pend.pc, pend.ea, 0x10 | (pend.acc & ~pend.seen));
	}
	else if ((pend.acc & A_W) && MEMORY_attrib[pend.ea] == MEMORY_RAM
	         && ALLEYCAT_writer[pend.ea] != pend.pc)
		pair_add(K_EAMISS, cur_ctx(), pend.pc, pend.ea, 0x20);
}

static UWORD zp_word(unsigned p)
{
	return MEMORY_mem[p & 0xff] | (MEMORY_mem[(p + 1) & 0xff] << 8);
}

void survey_open(const char *split)
{
	int i;
	enabled = 1;
	split_name = split;
	pairs = calloc(HASH_SIZE, sizeof *pairs);
	if (!pairs)
		fail("out of memory");
	for (i = 0; i < 65536; i++)
		first_op[i] = -1;
	init_ops();
	sabotage = getenv("ALLEYCAT_SURVEY_SABOTAGE") != NULL;
}

void survey_split(unsigned long frame)
{
	if (enabled && phase == 0) {
		phase = 1;
		split_frame = frame;
	}
}

void survey_insn(UWORD pc, UBYTE op)
{
	int ctx, m, a;
	unsigned ea = 0, opnd;
	if (!enabled)
		return;
	verify();
	if (pop_pending) {
		csp--;
		pop_pending = 0;
	}
	if (csp && cstack[csp - 1].s_in < 0)
		cstack[csp - 1].s_in = CPU_regS;
	ctx = cur_ctx();
	exec_n[phase][ctx][pc]++;
	if (first_op[pc] < 0) {
		int k, n = op_len(op);
		first_op[pc] = op;
		first_bytes[pc] = 0;
		for (k = 0; k < n; k++)
			first_bytes[pc] |= (long) MEMORY_mem[(UWORD) (pc + k)] << (8 * k);
	}
	else if (first_op[pc] != op)
		pair_add(K_OPVAR, ctx, pc, 0, op);
	if (CPU_regP & 0x08) {
		pair_add(K_DSET, ctx, pc, 0, 0);
		/* ADC, SBC (and $EB), RRA, ISC */
		if ((op & 0xe3) == 0x61 || (op & 0xe3) == 0xe1 || op == 0xeb || (op & 0xe3) == 0x63
		    || (op & 0xe3) == 0xe3)
			pair_add(K_DECIMAL, ctx, pc, 0, op);
	}
	if (int_pending >= 0) {
		pair_add(K_XFER, ctx, int_pc, pc, 0x100 | int_pending);
		int_pending = -1;
	}
	else {
		if (prev_op >= 0 && (prev_pc >= 0xc000) != (pc >= 0xc000))
			pair_add(K_XFER, ctx, prev_pc, pc, prev_op);
		if (prev_op >= 0 && prev_op != 0x40 && prev_pc < 0xc000
		    && pc != (UWORD) (prev_pc + op_len(prev_op)))
			pair_add(K_EDGE, ctx, prev_pc, pc, prev_op);
	}
	prev_pc = pc;
	prev_op = op;

	if (op == 0x40) {
		if (csp && CPU_regS == cstack[csp - 1].s_in)
			pop_pending = 1;
		else
			pair_add(K_RTI, ctx, pc, 0, 0);
	}

	m = op_mode[op];
	a = op_acc[op];
	opnd = MEMORY_mem[(UWORD) (pc + 1)];
	switch (m) {
	case M_ZP: ea = opnd; break;
	case M_ZPX: ea = (opnd + CPU_regX) & 0xff; break;
	case M_ZPY: ea = (opnd + CPU_regY) & 0xff; break;
	case M_ABS: case M_ABX: case M_ABY: case M_IND:
		ea = opnd | (MEMORY_mem[(UWORD) (pc + 2)] << 8);
		if (m == M_ABX && !sabotage) ea = (ea + CPU_regX) & 0xffff;
		if (m == M_ABY) ea = (ea + CPU_regY) & 0xffff;
		break;
	case M_IZX:
		opnd = (opnd + CPU_regX) & 0xff;
		note_mem(K_READ, pc, opnd);
		note_mem(K_READ, pc, (opnd + 1) & 0xff);
		ea = zp_word(opnd);
		break;
	case M_IZY:
		note_mem(K_READ, pc, opnd);
		note_mem(K_READ, pc, (opnd + 1) & 0xff);
		ea = (zp_word(opnd) + CPU_regY) & 0xffff;
		break;
	default:
		break;
	}
	if (m == M_IND) {
		/* JMP (abs) reads the vector, with the NMOS page wrap */
		unsigned hi = (ea & 0xff00) | ((ea + 1) & 0xff);
		note_mem(K_READ, pc, ea);
		note_mem(K_READ, pc, hi);
		pair_add(K_IND, ctx, pc, MEMORY_mem[ea] | (MEMORY_mem[hi] << 8), 0);
		return;
	}
	if (a == A_NONE)
		return;
	pend.valid = 1;
	pend.pc = pc;
	pend.ea = (UWORD) ea;
	pend.acc = a;
	pend.seen = 0;
	pend.hw = MEMORY_attrib[ea] == MEMORY_HARDWARE;
	if (!pend.hw) {
		if (a & A_R) note_mem(K_READ, pc, ea);
		if (a & A_W) note_mem(K_WRITE, pc, ea);
	}
}

void survey_irq(int kind, UWORD pc)
{
	int ctx;
	if (!enabled || kind == 2)
		return;
	verify();
	if (pop_pending) {
		/* an NMI right after an RTI: the RTI's context has ended */
		csp--;
		pop_pending = 0;
	}
	if (kind == 1)
		ctx = C_IRQ;
	else
		ctx = (ANTIC_NMIST & 0x80) ? C_DLI : (ANTIC_NMIST & 0x40) ? C_VBI : C_NMI;
	if (csp == (int) (sizeof cstack / sizeof cstack[0]))
		fail("interrupt nesting too deep");
	cstack[csp].ctx = ctx;
	cstack[csp].s_in = -1;
	csp++;
	ints[phase][ctx]++;
	ints_frame[ctx]++;
	pair_add(K_XFER, ctx, 0, ANTIC_ypos, 0x200 | (kind == 1 ? (~POKEY_IRQST & 0xff) : ANTIC_NMIST));
	int_pending = kind;
	int_pc = pc;
}

void survey_hw(int write, UWORD addr, UBYTE value)
{
	int r, ctx;
	if (!enabled)
		return;
	ctx = cur_ctx();
	if (pend.valid && pend.hw && pend.ea == addr)
		pend.seen |= write ? A_W : A_R;
	else
		pair_add(K_EAMISS, ctx, prev_pc, addr, write ? 0x42 : 0x41);
	/* prev_pc is the instruction being executed */
	pair_add(write ? K_WRITE : K_READ, ctx, prev_pc, addr, 0);
	r = hw_reg(addr);
	if (r < 0)
		return;
	hw_val[phase][write][r][value]++;
	if (ANTIC_ypos >= 0 && ANTIC_ypos < NLINE)
		hw_line[phase][write][r][ctx][ANTIC_ypos]++;
	if (write)
		hw_frame_writes[r]++;
}

void survey_codewrite(UWORD addr, UBYTE old, UBYTE value)
{
	if (enabled)
		pair_add(K_CODEW, cur_ctx(), prev_pc, addr, old << 8 | value);
}

void survey_dl(UWORD at, UBYTE ir, UWORD operand)
{
	if (!enabled)
		return;
	if (n_dl == 0)
		snprintf(dl_regs, sizeof dl_regs,
		         "dmactl=%02X chactl=%02X chbase=%02X prior=%02X hscrol=%02X vscrol=%02X pmbase=%02X "
		         "gractl=%02X vdelay=%02X nmien=%02X sizep=%02X%02X%02X%02X sizem=%02X",
		         ANTIC_DMACTL, ANTIC_CHACTL, ANTIC_CHBASE, GTIA_PRIOR, ANTIC_HSCROL, ANTIC_VSCROL,
		         ANTIC_PMBASE, GTIA_GRACTL, GTIA_VDELAY, ANTIC_NMIEN, GTIA_SIZEP0, GTIA_SIZEP1,
		         GTIA_SIZEP2, GTIA_SIZEP3, GTIA_SIZEM);
	if (n_dl == MAX_DL) {
		dl_overflow = 1;
		return;
	}
	dl_this[n_dl].ypos = ANTIC_ypos;
	dl_this[n_dl].at = at;
	dl_this[n_dl].ir = ir;
	dl_this[n_dl].operand = operand;
	n_dl++;
}

static unsigned long fnv(const char *s)
{
	unsigned long h = 2166136261UL;
	while (*s)
		h = (h ^ (unsigned char) *s++) * 16777619UL;
	return h;
}

/* The frame's display list as one line: its start, the first line, the register state at the
   first fetch, and each instruction (hex IR, :operand for an LMS or a jump, xN for repeats).
   A fetch away from the next address in sequence is shown as @address. */
static void dl_frame(void)
{
	static char sig[MAX_DL * 16 + 256];
	size_t n = 0;
	int i, rep = 1;
	unsigned long h;
	unsigned j;
	if (n_dl == 0)
		n = snprintf(sig, sizeof sig, "none");
	else {
		UWORD next = dl_this[0].at;
		n = snprintf(sig, sizeof sig, "%s line=%d |", dl_regs, dl_this[0].ypos);
		for (i = 0; i < n_dl; i++) {
			int has = (dl_this[i].ir & 0x0f) == 1 || ((dl_this[i].ir & 0x0f) >= 2 && (dl_this[i].ir & 0x40));
			if (!has && i > 0 && dl_this[i].ir == dl_this[i - 1].ir && dl_this[i].at == next) {
				rep++;
				next = dl_this[i].at + 1;
				continue;
			}
			if (rep > 1) {
				n += snprintf(sig + n, sizeof sig - n, "x%d", rep);
				rep = 1;
			}
			if (dl_this[i].at != next)
				n += snprintf(sig + n, sizeof sig - n, " @%04X", dl_this[i].at);
			n += snprintf(sig + n, sizeof sig - n, " %02X", dl_this[i].ir);
			if (has)
				n += snprintf(sig + n, sizeof sig - n, ":%04X", dl_this[i].operand);
			next = dl_this[i].at + ((dl_this[i].ir & 0x0f) == 1 ? 3 : has ? 3 : 1);
			if ((dl_this[i].ir & 0x0f) == 1)
				next = dl_this[i].operand;
		}
		if (rep > 1)
			n += snprintf(sig + n, sizeof sig - n, "x%d", rep);
		if (dl_overflow)
			snprintf(sig + n, sizeof sig - n, " overflow");
	}
	h = fnv(sig);
	for (j = 0; j < DL_TABLE; j++) {
		DlEntry *e = &dl_table[(h + j) & (DL_TABLE - 1)];
		if (!e->sig) {
			if (++n_dl_sigs > DL_TABLE / 2)
				fail("display-list table full");
			e->sig = strdup(sig);
			e->phase = phase;
			e->first = e->last = cur_frame;
			e->count = 1;
			break;
		}
		if (e->phase == phase && strcmp(e->sig, sig) == 0) {
			e->last = cur_frame;
			e->count++;
			break;
		}
	}
	n_dl = 0;
	dl_overflow = 0;
}

void survey_frame(unsigned long frame)
{
	int r;
	if (!enabled)
		return;
	cur_frame = frame;
	dl_frame();
	frames[phase]++;
	for (r = 0; r < NCTX; r++) {
		if (ints_frame[r] > ints_max[phase][r])
			ints_max[phase][r] = ints_frame[r];
		ints_frame[r] = 0;
	}
	for (r = 0; r < NREG; r++) {
		if (hw_frame_writes[r] > hw_frame_max[phase][r])
			hw_frame_max[phase][r] = hw_frame_writes[r];
		hw_frame_writes[r] = 0;
	}
}

void survey_close(FILE *f)
{
	unsigned long i;
	int p, c, r, w, v, l;
	if (!enabled)
		return;
	verify();
	fprintf(f, "# refrun survey (docs/external-surface.md); phase 0 before %s, 1 from it\n", split_name);
	if (phase)
		fprintf(f, "split %s %lu\n", split_name, split_frame);
	else
		fprintf(f, "split %s never\n", split_name);
	for (p = 0; p < 2; p++) {
		fprintf(f, "frames %d %lu\n", p, frames[p]);
		for (c = 0; c < NCTX; c++)
			if (ints[p][c])
				fprintf(f, "interrupts %d %s %lu max/frame=%u\n", p, ctx_name[c], ints[p][c], ints_max[p][c]);
	}
	for (p = 0; p < 2; p++)
		for (c = 0; c < NCTX; c++)
			for (i = 0; i < 65536; i++)
				if (exec_n[p][c][i]) {
					int k, n = op_len(first_op[i] & 0xff);
					fprintf(f, "exec %d %s $%04lX $%02X %lu ", p, ctx_name[c], i, first_op[i] & 0xff,
					        exec_n[p][c][i]);
					for (k = 0; k < n; k++)
						fprintf(f, "%02lX", (first_bytes[i] >> (8 * k)) & 0xff);
					fputc('\n', f);
				}
	for (i = 0; i < HASH_SIZE; i++) {
		unsigned long long k = pairs[i].key;
		int kind = (int) (k >> 52), ph = (int) ((k >> 51) & 1), cx = (int) ((k >> 48) & 7);
		unsigned extra = (unsigned) ((k >> 32) & 0xffff), pc = (unsigned) ((k >> 16) & 0xffff),
		         addr = (unsigned) (k & 0xffff);
		if (!pairs[i].count)
			continue;
		if (kind == K_XFER && (extra & 0x200))
			fprintf(f, "entry %d %s line=%u status=$%02X %lu\n", ph, ctx_name[cx], addr, extra & 0xff,
			        pairs[i].count);
		else if (kind == K_XFER)
			fprintf(f, "xfer %d %s $%04X $%04X %s%02X %lu\n", ph, ctx_name[cx], pc, addr,
			        (extra & 0x100) ? "int" : "$", extra & 0xff, pairs[i].count);
		else if (kind == K_CODEW)
			fprintf(f, "codewrite %d %s $%04X $%04X $%02X $%02X %lu\n", ph, ctx_name[cx], pc, addr,
			        extra >> 8, extra & 0xff, pairs[i].count);
		else
			fprintf(f, "%s %d %s $%04X $%04X $%02X %lu\n", kind_name[kind], ph, ctx_name[cx], pc, addr,
			        extra & 0xff, pairs[i].count);
	}
	for (p = 0; p < 2; p++)
		for (w = 0; w < 2; w++)
			for (r = 0; r < NREG; r++) {
				for (v = 0; v < 256; v++)
					if (hw_val[p][w][r][v])
						fprintf(f, "hwval %d %s $%04X $%02X %lu\n", p, w ? "w" : "r", reg_addr(r), v,
						        hw_val[p][w][r][v]);
				for (c = 0; c < NCTX; c++)
					for (l = 0; l < NLINE; l++)
						if (hw_line[p][w][r][c][l])
							fprintf(f, "hwline %d %s $%04X %s %d %lu\n", p, w ? "w" : "r", reg_addr(r),
							        ctx_name[c], l, hw_line[p][w][r][c][l]);
				if (w && hw_frame_max[p][r])
					fprintf(f, "hwmax %d $%04X %u\n", p, reg_addr(r), hw_frame_max[p][r]);
			}
	/* RAM the game read before writing it: its inputs from the load image and the OS */
	for (i = 0; i < 65536; i++)
		if (first_acc[i] == 1) {
			unsigned long j = i;
			while (j + 1 < 65536 && first_acc[j + 1] == 1)
				j++;
			fprintf(f, "readfirst $%04lX $%04lX\n", i, j);
			i = j;
		}
	for (i = 0; i < DL_TABLE; i++)
		if (dl_table[i].sig)
			fprintf(f, "dl %d %lu %lu %lu %s\n", dl_table[i].phase, dl_table[i].first, dl_table[i].last,
			        dl_table[i].count, dl_table[i].sig);
}
