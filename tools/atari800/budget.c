/* budget.c: refrun's --budget mode, the CPU budget (docs/source-inventory.md, "CPU budget").
 *
 * Every frame's machine cycles are split into DMA and the CPU's cycles, and the CPU's cycles
 * into classes: game code per interrupt context, the OS ROM, interrupt entries, WSYNC halts,
 * and the game's idle code (wait and delay loops, from reference/budget.tsv). Each
 * instruction's cycles are what atari800 charged it (ALLEYCAT_cycles_hook). Two self-checks:
 *  - every instruction's charge equals the NMOS 6502 timing derived here from its addressing
 *    mode, page crossing and branch outcome, plus 7 for an IRQ entry taken inside it (a store
 *    to WSYNC is not checked: its charge is the store and the halt together);
 *  - per frame, the classes add up to the CPU's cycles (ALLEYCAT_go_cycles plus 7 per NMI).
 * A mismatch is a record in budget.txt; tools/budget.py fails on any.
 *
 * For the feasibility checkpoint (tools/feasibility.py), game phase only:
 *  - the profile: per screen (the frame's main loop, as tools/budget.py names it), class and
 *    address of game code, the instructions run and the branches taken;
 *  - per frame, the 8-byte granules the CPU stored into, per kind of the display ranges given
 *    with budget_display (annotations/display.csv, docs/translator-design.md T9).
 * tools/budget.py checks that the profile adds up to the frames' instructions per class.
 *
 * ALLEYCAT_BUDGET_SABOTAGE=page drops the page-crossing cycle, =nmi the NMI entries, =prof the
 * DLI class from the profile, so that each self-check is seen to fail (make budget).
 */
#include "config.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "atari.h"
#include "antic.h"
#include "cpu.h"
#include "memory.h"
#include "budget.h"

enum { B_BUSY, B_WAIT, B_DELAY, B_VBI, B_DLI, B_IRQ, B_OSNMI, B_OSIRQ, B_OSMAIN, B_ENTRY,
       B_HALT, NB };
static const char *b_name[NB] = {"busy", "wait", "delay", "vbi", "dli", "irq", "os-nmi",
                                 "os-irq", "os-main", "entry", "halt"};
enum { C_MAIN, C_VBI, C_DLI, C_IRQ, C_NMI };

/* operand modes, and how the instruction uses its operand */
enum { M_IMP, M_IMM, M_REL, M_ZP, M_ZPX, M_ZPY, M_ABS, M_ABX, M_ABY, M_IZX, M_IZY, M_IND };
enum { U_NONE, U_READ, U_WRITE, U_RMW };
static signed char base_cycles[256];   /* -1: not an opcode the game is known to run */
static unsigned char op_mode[256], op_use[256];

#define NPASS 8
#define NGAME (B_IRQ + 1)   /* the classes of game code: busy, wait, delay, vbi, dli, irq */
#define NKEY (NPASS + 2)    /* screens: a pass name, then waiting, other */
#define NDK 4               /* display kinds */
static int npass;
static UWORD pass_pc[NPASS];
static char pass_name[NPASS][32];
static unsigned char idle_kind[65536];   /* 0, B_WAIT or B_DELAY */

typedef struct {
	unsigned long frame;
	int phase;
	unsigned machine, cpu, nmi, irq, dmactl;
	int carry;
	unsigned long long cyc[NB];
	unsigned long insns[NB];
	unsigned passes[NPASS];
	unsigned dirty[NDK];
} Frame;
static Frame *frames, cur;
static unsigned long n_frames, cap_frames;

/* the profile: this frame's counts, then the game phase's per screen */
static unsigned *f_n, *f_t;                       /* [NGAME][65536] */
static unsigned *touched;                         /* cls << 16 | pc */
static unsigned long n_touched;
static unsigned long long *p_n, *p_t;             /* [NKEY][NGAME][65536] */
/* the display ranges, and the granules stored into this frame */
static int ndk;
static char dk_name[NDK][16];
static unsigned char dk_byte[65536];              /* bit k: in a range of kind k */
static unsigned char dk_seen[NDK][8192];

static unsigned long mix_n[2][NB][256];
static unsigned long long mix_c[2][NB][256];

/* self-check and idle-store records, aggregated */
typedef struct { int kind, phase, ctx; UWORD pc; UBYTE op; int a, b; unsigned long n; } Rec;
#define NREC 4096
static Rec recs[NREC];
static int n_recs;
static unsigned long recs_dropped;

static int enabled, phase, sabotage_page, sabotage_nmi, sabotage_prof;
static const char *split_name;
static struct { int ctx; int s_in; } cstack[64];
static int csp, pop_pending;

/* the instruction in flight */
static int in_insn, i_cls, i_exp, i_irq, i_wsync, i_ctx, i_taken;
static UWORD i_pc;
static UBYTE i_op;
/* a JSR from a wait loop: its callee is waiting too, until the RTS back to S */
static int inherit_s = -1;
static unsigned last_clock;
static int last_xpos;
static unsigned long long last_go, last_wsync;

static void fail(const char *m)
{
	fprintf(stderr, "refrun: budget: %s\n", m);
	exit(3);
}

static void rec(int kind, UWORD pc, UBYTE op, int a, int b)
{
	int i;
	for (i = 0; i < n_recs; i++)
		if (recs[i].kind == kind && recs[i].phase == phase && recs[i].ctx == i_ctx
		    && recs[i].pc == pc && recs[i].op == op && recs[i].a == a && recs[i].b == b) {
			recs[i].n++;
			return;
		}
	if (n_recs == NREC) {
		recs_dropped++;
		return;
	}
	recs[n_recs].kind = kind;
	recs[n_recs].phase = phase;
	recs[n_recs].ctx = i_ctx;
	recs[n_recs].pc = pc;
	recs[n_recs].op = op;
	recs[n_recs].a = a;
	recs[n_recs].b = b;
	recs[n_recs].n = 1;
	n_recs++;
}
enum { R_INSN = 1, R_FRAME, R_IDLESTORE, R_UNKNOWN };
static const char *rec_name[] = {"", "cycle-mismatch", "frame-mismatch", "idle-store",
                                 "unknown-opcode"};

/* NMOS 6502 timing from the addressing mode and the use of the operand (MOS datasheet rules):
   reads of abs,X, abs,Y and (zp),Y take one more cycle when the index crosses a page, taken
   branches one more and another on a page crossing. Only the documented opcodes and LAX abs and
   abs,Y (the game's undocumented ones, docs/external-surface.md). */
static void init_ops(void)
{
	static const char *documented =
		"00 01 05 06 08 09 0A 0D 0E 10 11 15 16 18 19 1D 1E 20 21 24 25 26 28 29 2A 2C 2D 2E "
		"30 31 35 36 38 39 3D 3E 40 41 45 46 48 49 4A 4C 4D 4E 50 51 55 56 58 59 5D 5E 60 61 "
		"65 66 68 69 6A 6C 6D 6E 70 71 75 76 78 79 7D 7E 81 84 85 86 88 8A 8C 8D 8E 90 91 94 "
		"95 96 98 99 9A 9D A0 A1 A2 A4 A5 A6 A8 A9 AA AC AD AE B0 B1 B4 B5 B6 B8 B9 BA BC BD "
		"BE C0 C1 C4 C5 C6 C8 C9 CA CC CD CE D0 D1 D5 D6 D8 D9 DD DE E0 E1 E4 E5 E6 E8 E9 EA "
		"EC ED EE F0 F1 F5 F6 F8 F9 FD FE AF BF";
	const char *p;
	int op;
	memset(base_cycles, -1, sizeof base_cycles);
	for (p = documented; *p; p += 3) {
		int cc, aaa, bbb, m = M_IMP, u = U_NONE, c;
		op = (int) strtol(p, NULL, 16);
		cc = op & 3; aaa = op >> 5; bbb = (op >> 2) & 7;
		if (cc == 1 || cc == 3) {   /* ORA AND EOR ADC STA LDA CMP SBC; LAX */
			static const int modes[8] = {M_IZX, M_ZP, M_IMM, M_ABS, M_IZY, M_ZPX, M_ABY, M_ABX};
			m = modes[bbb];
			if (cc == 3 && bbb == 7)
				m = M_ABY;
			u = aaa == 4 ? U_WRITE : U_READ;
		}
		else if (cc == 2) {   /* ASL ROL LSR ROR STX LDX DEC INC, and implied */
			static const int modes[8] = {M_IMM, M_ZP, M_IMP, M_ABS, M_IMP, M_ZPX, M_IMP, M_ABX};
			m = modes[bbb];
			if ((aaa == 4 || aaa == 5) && m == M_ZPX) m = M_ZPY;
			if (aaa == 5 && m == M_ABX) m = M_ABY;
			if (m != M_IMP)
				u = aaa == 4 ? U_WRITE : aaa == 5 ? U_READ : U_RMW;
		}
		else {   /* BIT JMP STY LDY CPY CPX, branches, flags, stack, BRK JSR RTI RTS */
			static const int modes[8] = {M_IMM, M_ZP, M_IMP, M_ABS, M_REL, M_ZPX, M_IMP, M_ABX};
			m = modes[bbb];
			if (bbb == 0 && aaa < 4) m = M_IMP;
			if (m != M_IMP && m != M_REL)
				u = aaa == 4 ? U_WRITE : U_READ;
			if (op == 0x4c) { m = M_ABS; u = U_NONE; }
			if (op == 0x6c) { m = M_IND; u = U_NONE; }
		}
		switch (m) {
		case M_IMP: c = 2; break;
		case M_IMM: case M_REL: c = 2; break;
		case M_ZP: c = 3; break;
		case M_ZPX: case M_ZPY: case M_ABS: c = 4; break;
		case M_ABX: case M_ABY: c = 4; break;
		case M_IZX: c = 6; break;
		case M_IZY: c = 5; break;
		default: c = 5; break;   /* JMP (ind) */
		}
		if (u == U_WRITE && (m == M_ABX || m == M_ABY || m == M_IZY)) c++;
		if (u == U_RMW) c += (m == M_ABX) ? 3 : 2;
		switch (op) {
		case 0x00: c = 7; break;                         /* BRK */
		case 0x20: case 0x40: case 0x60: c = 6; break;   /* JSR RTI RTS */
		case 0x08: case 0x48: c = 3; break;              /* PHP PHA */
		case 0x28: case 0x68: c = 4; break;              /* PLP PLA */
		case 0x4c: c = 3; break;                         /* JMP abs */
		}
		base_cycles[op] = (signed char) c;
		op_mode[op] = (unsigned char) m;
		op_use[op] = (unsigned char) u;
	}
}

static unsigned word_at(unsigned a)
{
	return MEMORY_mem[a & 0xffff] | (MEMORY_mem[(a + 1) & 0xffff] << 8);
}

static unsigned zp_word(unsigned p)
{
	return MEMORY_mem[p & 0xff] | (MEMORY_mem[(p + 1) & 0xff] << 8);
}

static unsigned parse_addr(const char *s, const char **end)
{
	char *e;
	unsigned long v;
	if (*s != '$')
		fail("budget table: an address must be $hex");
	v = strtoul(s + 1, &e, 16);
	if (e == s + 1 || v > 0xffff)
		fail("budget table: bad address");
	*end = e;
	return (unsigned) v;
}

void budget_open(const char *path, const char *split)
{
	FILE *f = fopen(path, "r");
	char line[512];
	const char *s;
	if (!f)
		fail("cannot read the budget table");
	while (fgets(line, sizeof line, f)) {
		char kind[16], range[32], name[64];
		unsigned lo, hi, a;
		if (line[0] == '#' || line[0] == '\n')
			continue;
		if (sscanf(line, "%15s %31s %63s", kind, range, name) != 3)
			fail("budget table: a row needs kind, range and name");
		lo = parse_addr(range, &s);
		hi = lo;
		if (*s == '-')
			hi = parse_addr(s + 1, &s);
		if (*s || hi < lo)
			fail("budget table: bad range");
		if (!strcmp(kind, "pass")) {
			if (npass == NPASS || hi != lo)
				fail("budget table: too many pass rows, or a pass row with a range");
			pass_pc[npass] = (UWORD) lo;
			snprintf(pass_name[npass], sizeof pass_name[npass], "%s", name);
			npass++;
			continue;
		}
		if (strcmp(kind, "wait") && strcmp(kind, "delay"))
			fail("budget table: kind must be wait, delay or pass");
		for (a = lo; a <= hi; a++) {
			if (idle_kind[a])
				fail("budget table: overlapping ranges");
			idle_kind[a] = kind[0] == 'w' ? B_WAIT : B_DELAY;
		}
	}
	fclose(f);
	init_ops();
	s = getenv("ALLEYCAT_BUDGET_SABOTAGE");
	sabotage_page = s && !strcmp(s, "page");
	sabotage_nmi = s && !strcmp(s, "nmi");
	sabotage_prof = s && !strcmp(s, "prof");
	f_n = calloc((size_t) NGAME * 65536, sizeof *f_n);
	f_t = calloc((size_t) NGAME * 65536, sizeof *f_t);
	touched = malloc((size_t) NGAME * 65536 * sizeof *touched);
	p_n = calloc((size_t) NKEY * NGAME * 65536, sizeof *p_n);
	p_t = calloc((size_t) NKEY * NGAME * 65536, sizeof *p_t);
	if (!f_n || !f_t || !touched || !p_n || !p_t)
		fail("out of memory");
	split_name = split;
	enabled = 1;
	last_clock = ANTIC_screenline_cpu_clock;
	last_xpos = ANTIC_xpos;
	last_go = ALLEYCAT_go_cycles;
	last_wsync = ALLEYCAT_wsync_cycles;
}

void budget_display(const char *path)
{
	FILE *f = fopen(path, "r");
	char line[256];
	if (!f)
		fail("cannot read the display ranges");
	while (fgets(line, sizeof line, f)) {
		char kind[16];
		const char *s, *t;
		unsigned lo, hi, a;
		int k;
		char *c1 = strchr(line, ','), *c2;
		if (line[0] == '#' || line[0] == '\n' || !strncmp(line, "kind,", 5))
			continue;
		c2 = c1 ? strchr(c1 + 1, ',') : NULL;
		if (!c1 || !c2 || c1 - line >= (int) sizeof kind)
			fail("display ranges: a row is kind,first,last");
		memcpy(kind, line, (size_t) (c1 - line));
		kind[c1 - line] = 0;
		lo = parse_addr(c1 + 1, &s);
		hi = parse_addr(c2 + 1, &t);
		if (s != c2 || (*t && *t != '\n' && *t != '\r') || hi < lo)
			fail("display ranges: bad range");
		for (k = 0; k < ndk && strcmp(dk_name[k], kind); k++)
			;
		if (k == ndk) {
			if (ndk == NDK)
				fail("display ranges: too many kinds");
			snprintf(dk_name[ndk++], sizeof dk_name[0], "%s", kind);
		}
		for (a = lo; a <= hi; a++)
			dk_byte[a] |= (unsigned char) (1 << k);
	}
	fclose(f);
}

void budget_split(unsigned long frame)
{
	(void) frame;
	if (enabled)
		phase = 1;
}

static int cur_ctx(void)
{
	return csp ? cstack[csp - 1].ctx : C_MAIN;
}

void budget_insn(UWORD pc, UBYTE op)
{
	int m, page = 0, k;
	unsigned ea = 0, opnd;
	if (!enabled)
		return;
	if (pop_pending) {
		csp--;
		pop_pending = 0;
	}
	if (csp && cstack[csp - 1].s_in < 0)
		cstack[csp - 1].s_in = CPU_regS;
	i_ctx = cur_ctx();
	if (op == 0x40 && csp && CPU_regS == cstack[csp - 1].s_in)
		pop_pending = 1;
	cur.dmactl |= ANTIC_DMACTL;

	in_insn = 1;
	i_pc = pc;
	i_op = op;
	i_irq = 0;
	i_wsync = 0;
	i_taken = 0;
	if (base_cycles[op] < 0) {
		rec(R_UNKNOWN, pc, op, 0, 0);
		i_exp = -1;
	}
	else {
		m = op_mode[op];
		opnd = word_at(pc + 1);
		switch (m) {
		case M_ZP: ea = opnd & 0xff; break;
		case M_ZPX: ea = (opnd + CPU_regX) & 0xff; break;
		case M_ZPY: ea = (opnd + CPU_regY) & 0xff; break;
		case M_ABS: ea = opnd; break;
		case M_ABX: ea = (opnd + CPU_regX) & 0xffff; page = ((opnd & 0xff) + CPU_regX) > 0xff; break;
		case M_ABY: ea = (opnd + CPU_regY) & 0xffff; page = ((opnd & 0xff) + CPU_regY) > 0xff; break;
		case M_IZX: ea = zp_word(opnd + CPU_regX); break;
		case M_IZY: k = zp_word(opnd); ea = (k + CPU_regY) & 0xffff; page = ((k & 0xff) + CPU_regY) > 0xff; break;
		}
		i_exp = base_cycles[op];
		if (op_use[op] == U_READ && page && !sabotage_page)
			i_exp++;
		if (m == M_REL) {
			static const int flag[4] = {0x80, 0x40, 0x01, 0x02};   /* N V C Z */
			int taken = ((CPU_regP & flag[op >> 6]) != 0) == ((op & 0x20) != 0);
			unsigned next = (pc + 2) & 0xffff, target = (next + (SBYTE) MEMORY_mem[(pc + 1) & 0xffff]) & 0xffff;
			if (taken)
				i_exp += 1 + (((next ^ target) & 0xff00) && !sabotage_page);
			i_taken = taken;
		}
		if ((op_use[op] == U_WRITE || op_use[op] == U_RMW) && dk_byte[ea]) {
			for (k = 0; k < ndk; k++)
				if (dk_byte[ea] & (1 << k) && !dk_seen[k][ea >> 3]) {
					dk_seen[k][ea >> 3] = 1;
					cur.dirty[k]++;
				}
		}
	}

	switch (i_ctx) {
	case C_MAIN:
		if (pc >= 0xc000) i_cls = B_OSMAIN;
		else if (inherit_s >= 0) i_cls = B_WAIT;
		else i_cls = idle_kind[pc] ? idle_kind[pc] : B_BUSY;
		break;
	case C_IRQ: i_cls = pc >= 0xc000 ? B_OSIRQ : B_IRQ; break;
	case C_DLI: i_cls = pc >= 0xc000 ? B_OSNMI : B_DLI; break;
	default: i_cls = pc >= 0xc000 ? B_OSNMI : B_VBI; break;
	}
	if (i_cls == B_WAIT || i_cls == B_DELAY) {
		/* idle code changes no RAM: no store, no RMW and no push, except a wait loop's JSR */
		int store = base_cycles[op] >= 0 && (op_use[op] == U_WRITE || op_use[op] == U_RMW)
		            && (ea < 0xd000 || ea >= 0xd800);
		if (store || op == 0x48 || op == 0x08 || (op == 0x20 && i_cls == B_DELAY))
			rec(R_IDLESTORE, pc, op, (int) ea, 0);
		if (op == 0x20 && i_cls == B_WAIT && inherit_s < 0)
			inherit_s = CPU_regS;
	}
	for (k = 0; k < npass; k++)
		if (pc == pass_pc[k] && i_ctx == C_MAIN)
			cur.passes[k]++;
}

void budget_cycles(int cycles)
{
	int cost, halt = 0;
	if (!enabled || !in_insn)
		return;
	in_insn = 0;
	if (i_exp < 0)
		cost = cycles - 7 * i_irq;
	else if (i_wsync) {
		/* atari800 resumes the CPU after WSYNC_C, which can come before the store's last
		   charged cycle: the store and the halt are measured together, the store at most
		   its own timing */
		cost = cycles - 7 * i_irq;
		if (cost > i_exp) {
			halt = cost - i_exp;
			cost = i_exp;
		}
	}
	else {
		cost = cycles - 7 * i_irq;
		if (cycles != i_exp + 7 * i_irq)
			rec(R_INSN, i_pc, i_op, i_exp + 7 * i_irq, cycles);
	}
	cur.cyc[i_cls] += cost;
	cur.cyc[B_ENTRY] += 7 * i_irq;
	cur.cyc[B_HALT] += halt;
	cur.insns[i_cls]++;
	if (i_cls < NGAME && !(sabotage_prof && i_cls == B_DLI)) {
		unsigned x = (unsigned) i_cls << 16 | i_pc;
		if (!f_n[x]++)
			touched[n_touched++] = x;
		f_t[x] += (unsigned) i_taken;
	}
	mix_n[phase][i_cls][i_op]++;
	mix_c[phase][i_cls][i_op] += cost;
	if (inherit_s >= 0 && i_op == 0x60 && i_ctx == C_MAIN && CPU_regS == inherit_s)
		inherit_s = -1;
}

void budget_irq(int kind, UWORD pc)
{
	(void) pc;
	if (!enabled || kind == 2)
		return;
	if (pop_pending) {
		csp--;
		pop_pending = 0;
	}
	if (csp == (int) (sizeof cstack / sizeof cstack[0]))
		fail("interrupt nesting too deep");
	cstack[csp].ctx = kind == 1 ? C_IRQ
	                  : (ANTIC_NMIST & 0x80) ? C_DLI : (ANTIC_NMIST & 0x40) ? C_VBI : C_NMI;
	cstack[csp].s_in = -1;
	csp++;
	if (kind == 0) {
		cur.nmi++;
		if (!sabotage_nmi)
			cur.cyc[B_ENTRY] += 7;   /* CPU_NMI charges 7, outside CPU_GO */
	}
	else {
		cur.irq++;
		if (in_insn)
			i_irq++;   /* charged inside the instruction (CLI, PLP, RTI) */
		else
			cur.cyc[B_ENTRY] += 7;
	}
}

void budget_hw(int write, UWORD addr, UBYTE value)
{
	(void) value;
	if (enabled && write && in_insn && (addr & 0xff0f) == 0xd40a)
		i_wsync = 1;
}

void budget_frame(unsigned long frame)
{
	unsigned long long go, ws, sum = 0;
	int c;
	if (!enabled)
		return;
	go = ALLEYCAT_go_cycles - last_go;
	ws = ALLEYCAT_wsync_cycles - last_wsync;
	last_go = ALLEYCAT_go_cycles;
	last_wsync = ALLEYCAT_wsync_cycles;
	cur.cyc[B_HALT] += ws;
	cur.frame = frame;
	cur.phase = phase;
	cur.machine = ANTIC_screenline_cpu_clock - last_clock;
	last_clock = ANTIC_screenline_cpu_clock;
	/* the last instruction of a frame can run past its end: ANTIC_xpos is then where the next
	   frame starts, so DMA = machine - cpu + carry */
	cur.carry = ANTIC_xpos - last_xpos;
	last_xpos = ANTIC_xpos;
	cur.cpu = (unsigned) (go + 7ULL * cur.nmi);
	for (c = 0; c < NB; c++)
		sum += cur.cyc[c];
	if (sum != cur.cpu) {
		i_ctx = C_MAIN;
		rec(R_FRAME, 0, 0, (int) cur.cpu, (int) sum);
	}
	if (n_frames == cap_frames) {
		cap_frames = cap_frames ? 2 * cap_frames : 4096;
		frames = realloc(frames, cap_frames * sizeof *frames);
		if (!frames)
			fail("out of memory");
	}
	frames[n_frames++] = cur;
	{
		/* the screen as tools/budget.py names it: the first main loop that ran, else
		   waiting (more wait than busy cycles), else other */
		int key = 0;
		unsigned long t;
		while (key < npass && !cur.passes[key])
			key++;
		if (key == npass && !(cur.cyc[B_WAIT] && cur.cyc[B_BUSY] < cur.cyc[B_WAIT]))
			key++;
		for (t = 0; t < n_touched; t++) {
			unsigned x = touched[t];
			if (phase == 1) {
				p_n[(size_t) key * NGAME * 65536 + x] += f_n[x];
				p_t[(size_t) key * NGAME * 65536 + x] += f_t[x];
			}
			f_n[x] = f_t[x] = 0;
		}
		n_touched = 0;
	}
	memset(dk_seen, 0, sizeof dk_seen);
	memset(&cur, 0, sizeof cur);
}

void budget_close(FILE *f)
{
	static const char *ctx_name[] = {"main", "vbi", "dli", "irq", "nmi"};
	unsigned long i;
	int p, c, o, k;
	if (!enabled)
		return;
	fprintf(f, "# refrun --budget: split %s\n", split_name);
	for (k = 0; k < npass; k++)
		fprintf(f, "passdef %s $%04X\n", pass_name[k], pass_pc[k]);
	fprintf(f, "# frame N phase machine cpu carry nmi irq dmactl-or, cycles per class (");
	for (c = 0; c < NB; c++)
		fprintf(f, "%s%s", c ? " " : "", b_name[c]);
	fprintf(f, "), instructions per class, passes, display granules stored per kind (");
	for (k = 0; k < ndk; k++)
		fprintf(f, "%s%s", k ? " " : "", dk_name[k]);
	fprintf(f, ")\n");
	for (k = 0; k < ndk; k++)
		fprintf(f, "displaydef %s\n", dk_name[k]);
	for (i = 0; i < n_frames; i++) {
		Frame *r = &frames[i];
		fprintf(f, "frame %lu %d %u %u %d %u %u $%02X", r->frame, r->phase, r->machine, r->cpu,
		        r->carry, r->nmi, r->irq, r->dmactl);
		for (c = 0; c < NB; c++)
			fprintf(f, " %llu", r->cyc[c]);
		for (c = 0; c < NB; c++)
			fprintf(f, " %lu", r->insns[c]);
		for (k = 0; k < npass; k++)
			fprintf(f, " %u", r->passes[k]);
		for (k = 0; k < ndk; k++)
			fprintf(f, " %u", r->dirty[k]);
		fputc('\n', f);
	}
	fprintf(f, "# prof screen class pc instructions taken (game phase, game code)\n");
	for (k = 0; k < npass + 2; k++)
		for (c = 0; c < NGAME; c++)
			for (o = 0; o < 65536; o++) {
				size_t x = ((size_t) k * NGAME + (size_t) c) * 65536 + (size_t) o;
				if (p_n[x])
					fprintf(f, "prof %s %s $%04X %llu %llu\n",
					        k < npass ? pass_name[k] : k == npass ? "waiting" : "other",
					        b_name[c], o, p_n[x], p_t[x]);
			}
	for (p = 0; p < 2; p++)
		for (c = 0; c < NB; c++)
			for (o = 0; o < 256; o++)
				if (mix_n[p][c][o])
					fprintf(f, "mix %d %s $%02X %lu %llu\n", p, b_name[c], o, mix_n[p][c][o],
					        mix_c[p][c][o]);
	for (k = 0; k < n_recs; k++)
		fprintf(f, "%s %d %s $%04X $%02X %d %d %lu\n", rec_name[recs[k].kind], recs[k].phase,
		        ctx_name[recs[k].ctx], recs[k].pc, recs[k].op, recs[k].a, recs[k].b, recs[k].n);
	if (recs_dropped)
		fprintf(f, "records-dropped %lu\n", recs_dropped);
}
