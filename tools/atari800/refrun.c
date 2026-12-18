/* refrun: the Alley Cat reference run on libatari800 with the in-repo patches.
 *
 * Boots an ATR headless, applies a scripted input per frame, stops at named states and dumps
 * them, and optionally traces execution, interrupts, chip accesses and writes to executed
 * bytes. docs/reference-loop.md describes the options, file formats and exit codes.
 */
#include "config.h"
#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <zlib.h>

#include "atari.h"
#include "antic.h"
#include "colours.h"
#include "cpu.h"
#include "gtia.h"
#include "memory.h"
#include "pia.h"
#include "pokey.h"
#include "screen.h"
#include "libatari800/libatari800.h"
#include "survey.h"
#include "budget.h"

#ifndef ALLEYCAT_HOOKS
#error "build with -DALLEYCAT_HOOKS against the patched atari800 (tools/atari800/build.sh)"
#endif

/* Exit codes: each stop reason is distinct. */
enum {
	EXIT_OK = 0,        /* every requested state reached */
	EXIT_LIMIT = 2,     /* the frame limit came first */
	EXIT_USAGE = 3,     /* bad arguments, an unknown state name, a bad states file */
	EXIT_EMULATOR = 4,  /* emulator start failed, CPU crash (CIM) or BRK */
	EXIT_INPUT = 5,     /* bad input script */
	EXIT_IO = 6         /* cannot write the output */
};

#define MAX_STATES 64
#define MAX_EVENTS 4096

typedef struct {
	char name[64];
	char kind[8];        /* pc, frame, ram, write */
	unsigned addr;       /* pc address, ram address, chip address */
	unsigned long count; /* pc: the nth execution; frame: the frame number */
	char op[3];          /* ram: "=", "!=", "&" (any bit of value set); write: "=" */
	unsigned value;
	int after;           /* index of a state that must be reached first, or -1 */
	/* run state */
	int requested;
	int reached;
	unsigned long base;  /* pc executions counted when the prerequisite was reached */
	int frame_pending;   /* frames to complete before its frame image is written */
	unsigned long reached_frame;
} State;

typedef struct {
	unsigned long frame;   /* absolute, or the offset from the reference state */
	int ref;               /* index of the state the frame counts from, or -1 */
	char control[16];
	char value[32];
	int line;
} Event;

static State states[MAX_STATES];
static int n_states;
static Event events[MAX_EVENTS];
static int n_events;

static const char *out_dir;
static unsigned long long insn_count;   /* retired instructions so far */
static unsigned long frame_no;          /* frames emulated so far */
static UWORD cur_pc;
static unsigned long pc_count[65536];
static int requested_left;
static int crashed;
static int write_hit = -1;   /* a write state whose write happened in this instruction */

static FILE *trace_pc, *trace_irq, *trace_io, *trace_code;
/* --trace dli: each DLI's instructions, from its NMI to its RTI, and every display-list
   instruction ANTIC fetches: 12-byte records (make test-present, the DLI timing model).
     0 an instruction: 0 u8, opcode u8, pc u16, line u16, machine cycle u16 (its first), X u8,
       Y u8, 0 u16
     1 a display-list fetch: 1 u8, IR u8, its address u16, line u16, machine cycle u16, its
       operand u16 (LMS, JMP), 0 u16
     2 a frame's start: 2 u8, 0 u8, 0 u16, frame u32, 0 u32
     3 a memory read by the DLI instruction before it (its operand's, or a pointer's byte; not the
       chips' or the stack's): 3 u8, value u8, address u16, 0 u32, 0 u32
     4 a store into a byte some DLI has read in the run so far, before it lands (the keeps, T17
       point 4): 4 u8, in an interrupt u8 (1, else 0 for main code), address u16, line u16,
       machine cycle u16, the byte before u8, the byte stored u8, 0 u16
     5 the VBI's NMI: 5 u8, 0 u8, 0 u16, line u16, machine cycle u16, 0 u32 */
static FILE *trace_dli;
static int in_dli;              /* inside a DLI: from its NMI to its RTI */
static int dli_depth;           /* open interrupts (NMI, IRQ, BRK entries less RTIs) */
static UBYTE dli_seen[65536];   /* bytes some DLI has read */
static void survey_dl_hook(UWORD at, UBYTE ir, UWORD operand);
/* --trace ram: PM memory at PMBASE $A0 ($A000-$A7FF) at the start, then every CPU store into it */
#define RAM_FIRST 0xa000
#define RAM_SIZE 0x800
static FILE *trace_ram;
/* --trace readtime (docs/translator-design.md T17): every memory read a DLI makes, against the
   memory at the evaluation instant, the VBI's RTI before it, with the DLIs' own stores since
   applied (as a band generator would see it). Chip registers ($D000-$D7FF) and the stack are
   not memory reads here. dli-reads.txt: per instruction, its reads and the differing ones; and
   each differing read (up to RT_MAX_LOG). */
static FILE *trace_rt, *trace_rt_log;
static UBYTE rt_snap[0x10000];
static int rt_have;             /* a snapshot taken */
static int rt_depth;            /* open interrupts (NMI, IRQ, BRK entries less RTIs) */
static int rt_vbi = -1;         /* the depth the VBI's NMI opened, -1 none */
static long rt_store = -1;      /* a DLI's store, copied into the snapshot at the next instruction */
static unsigned long rt_reads[0x10000], rt_diffs[0x10000], rt_dlis;
static unsigned long rt_logged;
#define RT_MAX_LOG 200000
/* --trace host: the sync log and the chip accesses the host run replays (tests/m68k_host.py).
   An event's visit is the ordinal of its PC's execution since the previous event: the
   interrupted instruction's next execution, or the state's instruction. */
static FILE *trace_sync, *trace_hostio;
static unsigned long vis[65536], vis_epoch[65536], epoch = 1;
static int in_insn;          /* inside the instruction hook: the current instruction is counted */
static void sync_event(const char *what, UWORD pc, int executing);
static const char *survey_split_name;   /* --survey: the state that starts phase 1 */
static const char *budget_split_name;   /* --budget: the same, for the CPU budget */

/* Last value written to each chip register, indexed by the register's base address - $D000 after
   folding its mirrors; -1 never written. */
static int wr_latch[0x800];

/* Each scanline's players and missiles as GTIA drew them (the line hook): pm.bin with each frame
   image, and --trace pm. A line's record is PM_REGS bytes of registers, then GTIA_pm_scanline,
   one byte a colour clock from colour clock 32 (frame x 2c-64), bits 0-3 players 0-3 and bits
   4-7 missiles 0-3:
     0 GRAFP0-3   4 GRAFM   5 HPOSP0-3   9 HPOSM0-3   13 SIZEP0-3   17 SIZEM   18 COLPM0-3
     22 COLPF3   23 PRIOR   24 DMACTL (ANTIC's)   25 GRACTL   26 VDELAY   27 the CPU's writes on
     the line before ANTIC drew it (bit 0 HPOS or SIZE, bit 1 a colour or PRIOR, bit 2 GRAF)
     28 COLPF0-2   31 COLBK */
#define PM_REGS 32
#define PM_COVER (Screen_WIDTH / 2)
#define PM_REC (PM_REGS + PM_COVER)
#define PM_FIRST 8
#define PM_LINES 240
static UBYTE pm_frame[PM_LINES][PM_REC];
static UBYTE pm_writes[PM_LINES];
static int pm_drawn = -1;    /* the last line the hook recorded: a write after it is the next's */
static FILE *trace_pm;

static void die(int code, const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	fprintf(stderr, "refrun: ");
	vfprintf(stderr, fmt, ap);
	fprintf(stderr, "\n");
	va_end(ap);
	exit(code);
}

/* ---- parsing ---- */

static int parse_num(const char *s, unsigned long *v)
{
	char *end;
	int base = 10;
	if (*s == '$') { s++; base = 16; }
	else if (s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) { s += 2; base = 16; }
	if (!*s)
		return 0;
	errno = 0;
	*v = strtoul(s, &end, base);
	return errno == 0 && *end == 0;
}

static int find_state(const char *name)
{
	int i;
	for (i = 0; i < n_states; i++)
		if (strcmp(states[i].name, name) == 0)
			return i;
	return -1;
}

/* Fields are separated by whitespace; '#' starts a comment. */
static int split(char *line, char **f, int max)
{
	int n = 0;
	char *p = strchr(line, '#');
	if (p)
		*p = 0;
	p = strtok(line, " \t\r\n");
	while (p && n < max) {
		f[n++] = p;
		p = strtok(NULL, " \t\r\n");
	}
	return n;
}

/* States file: name kind args... [after=NAME]
 *   pc ADDR [N]          the Nth execution of ADDR (default 1), counted after the prerequisite
 *   frame N              the start of frame N
 *   ram ADDR OP VALUE    before the first instruction at which the byte satisfies OP VALUE
 *   write ADDR = VALUE   before the instruction after the CPU writes VALUE to chip address ADDR */
static void load_states(const char *path)
{
	char line[512];
	int lineno = 0;
	FILE *f = fopen(path, "r");
	if (!f)
		die(EXIT_USAGE, "cannot open states file %s", path);
	while (fgets(line, sizeof line, f)) {
		char *fld[8];
		int n, nargs;
		unsigned long v;
		State *s;
		lineno++;
		n = split(line, fld, 8);
		if (n == 0)
			continue;
		if (n_states == MAX_STATES)
			die(EXIT_USAGE, "%s:%d: too many states", path, lineno);
		s = &states[n_states];
		memset(s, 0, sizeof *s);
		s->after = -1;
		if (n < 3 || strlen(fld[0]) >= sizeof s->name)
			die(EXIT_USAGE, "%s:%d: expected: name kind args", path, lineno);
		if (find_state(fld[0]) >= 0)
			die(EXIT_USAGE, "%s:%d: state %s defined twice", path, lineno, fld[0]);
		strcpy(s->name, fld[0]);
		nargs = n;
		if (strncmp(fld[n - 1], "after=", 6) == 0) {
			s->after = find_state(fld[n - 1] + 6);
			if (s->after < 0)
				die(EXIT_USAGE, "%s:%d: after=%s is not an earlier state", path, lineno, fld[n - 1] + 6);
			nargs--;
		}
		if (strcmp(fld[1], "pc") == 0 && (nargs == 3 || nargs == 4)) {
			if (!parse_num(fld[2], &v) || v > 0xffff)
				die(EXIT_USAGE, "%s:%d: bad address %s", path, lineno, fld[2]);
			s->addr = v;
			s->count = 1;
			if (nargs == 4 && (!parse_num(fld[3], &s->count) || s->count == 0))
				die(EXIT_USAGE, "%s:%d: bad count %s", path, lineno, fld[3]);
		}
		else if (strcmp(fld[1], "frame") == 0 && nargs == 3) {
			if (!parse_num(fld[2], &s->count))
				die(EXIT_USAGE, "%s:%d: bad frame %s", path, lineno, fld[2]);
		}
		else if (strcmp(fld[1], "ram") == 0 && nargs == 5) {
			if (!parse_num(fld[2], &v) || v > 0xffff)
				die(EXIT_USAGE, "%s:%d: bad address %s", path, lineno, fld[2]);
			s->addr = v;
			if (strcmp(fld[3], "=") && strcmp(fld[3], "!=") && strcmp(fld[3], "&"))
				die(EXIT_USAGE, "%s:%d: operator must be =, != or &", path, lineno);
			strcpy(s->op, fld[3]);
			if (!parse_num(fld[4], &v) || v > 0xff)
				die(EXIT_USAGE, "%s:%d: bad value %s", path, lineno, fld[4]);
			s->value = v;
		}
		else if (strcmp(fld[1], "write") == 0 && nargs == 5) {
			if (!parse_num(fld[2], &v) || v < 0xd000 || v > 0xd7ff)
				die(EXIT_USAGE, "%s:%d: bad chip address %s", path, lineno, fld[2]);
			s->addr = v;
			if (strcmp(fld[3], "="))
				die(EXIT_USAGE, "%s:%d: write takes =", path, lineno);
			strcpy(s->op, fld[3]);
			if (!parse_num(fld[4], &v) || v > 0xff)
				die(EXIT_USAGE, "%s:%d: bad value %s", path, lineno, fld[4]);
			s->value = v;
		}
		else
			die(EXIT_USAGE, "%s:%d: unknown state kind or arguments", path, lineno);
		strcpy(s->kind, fld[1]);
		n_states++;
	}
	fclose(f);
}

/* Input script: WHEN CONTROL VALUE; a control keeps its value until changed. WHEN is a frame
 * number, or STATE+N: N frames after the frame in which STATE (from the states file) was
 * reached. Events apply in file order; a later event waits for an earlier one.
 *   joy0 centre|up|down|left|right|upleft|upright|downleft|downright
 *   trig0 down|up     start|select|option down|up
 *   key none|AKEY code (hex $xx: the atari800 key code, held while set)
 *   shift down|up     control down|up */
static void load_input(const char *path)
{
	char line[512];
	int lineno = 0;
	unsigned long last = 0;
	FILE *f = fopen(path, "r");
	if (!f)
		die(EXIT_INPUT, "cannot open input script %s", path);
	while (fgets(line, sizeof line, f)) {
		char *fld[4];
		int n;
		Event *e;
		lineno++;
		n = split(line, fld, 4);
		if (n == 0)
			continue;
		if (n != 3)
			die(EXIT_INPUT, "%s:%d: expected: frame control value", path, lineno);
		if (n_events == MAX_EVENTS)
			die(EXIT_INPUT, "%s:%d: too many events", path, lineno);
		e = &events[n_events];
		e->ref = -1;
		{
			char *plus = strchr(fld[0], '+');
			if (plus) {
				*plus = 0;
				e->ref = find_state(fld[0]);
				if (e->ref < 0)
					die(EXIT_INPUT, "%s:%d: unknown state %s", path, lineno, fld[0]);
				if (!parse_num(plus + 1, &e->frame))
					die(EXIT_INPUT, "%s:%d: bad offset %s", path, lineno, plus + 1);
			}
			else {
				if (!parse_num(fld[0], &e->frame))
					die(EXIT_INPUT, "%s:%d: bad frame %s", path, lineno, fld[0]);
				if (e->frame < last)
					die(EXIT_INPUT, "%s:%d: frames must not decrease", path, lineno);
				last = e->frame;
			}
		}
		if (strlen(fld[1]) >= sizeof e->control || strlen(fld[2]) >= sizeof e->value)
			die(EXIT_INPUT, "%s:%d: field too long", path, lineno);
		strcpy(e->control, fld[1]);
		strcpy(e->value, fld[2]);
		e->line = lineno;
		n_events++;
	}
	fclose(f);
}

/* The frame an event applies in, or -1 while its reference state is not reached. */
static long event_due(const Event *e)
{
	if (e->ref < 0)
		return (long) e->frame;
	if (!states[e->ref].reached)
		return -1;
	return (long) (states[e->ref].reached_frame + e->frame);
}

static int updown(const Event *e)
{
	if (strcmp(e->value, "down") == 0)
		return 1;
	if (strcmp(e->value, "up") == 0)
		return 0;
	die(EXIT_INPUT, "input line %d: %s takes down or up", e->line, e->control);
	return 0;
}

static void apply_event(input_template_t *in, const Event *e)
{
	static const struct { const char *name; int bits; } dirs[] = {
		{"centre", 0}, {"up", 1}, {"down", 2}, {"left", 4}, {"right", 8},
		{"upleft", 5}, {"upright", 9}, {"downleft", 6}, {"downright", 10}
	};
	unsigned i;
	unsigned long v;
	if (strcmp(e->control, "joy0") == 0) {
		for (i = 0; i < sizeof dirs / sizeof dirs[0]; i++)
			if (strcmp(e->value, dirs[i].name) == 0) {
				in->joy0 = dirs[i].bits;
				return;
			}
		die(EXIT_INPUT, "input line %d: unknown direction %s", e->line, e->value);
	}
	else if (strcmp(e->control, "trig0") == 0)
		in->trig0 = updown(e);
	else if (strcmp(e->control, "start") == 0)
		in->start = updown(e);
	else if (strcmp(e->control, "select") == 0)
		in->select = updown(e);
	else if (strcmp(e->control, "option") == 0)
		in->option = updown(e);
	else if (strcmp(e->control, "shift") == 0)
		in->shift = updown(e);
	else if (strcmp(e->control, "control") == 0)
		in->control = updown(e);
	else if (strcmp(e->control, "key") == 0) {
		if (strcmp(e->value, "none") == 0)
			in->keycode = 0;
		else if (parse_num(e->value, &v) && v > 0 && v < 0x100)
			in->keycode = v;
		else
			die(EXIT_INPUT, "input line %d: key takes none or a code", e->line);
	}
	else
		die(EXIT_INPUT, "input line %d: unknown control %s", e->line, e->control);
}

/* ---- output ---- */

static void mkdir_p(const char *path)
{
	char buf[1024];
	char *p;
	snprintf(buf, sizeof buf, "%s", path);
	for (p = buf + 1; *p; p++)
		if (*p == '/') {
			*p = 0;
			mkdir(buf, 0777);
			*p = '/';
		}
	if (mkdir(buf, 0777) != 0 && errno != EEXIST)
		die(EXIT_IO, "cannot create %s", path);
}

static FILE *open_out(const char *dir, const char *name, const char *mode)
{
	char path[1024];
	FILE *f;
	snprintf(path, sizeof path, "%s/%s", dir, name);
	f = fopen(path, mode);
	if (!f)
		die(EXIT_IO, "cannot write %s", path);
	return f;
}

static int machine_cycle(void)
{
	return ANTIC_XPOS;
}

static void write_latches(FILE *f)
{
	static const struct { const char *chip; unsigned base, count; } chips[] = {
		{"gtia", 0xd000, 0x20}, {"pokey", 0xd200, 0x10}, {"pia", 0xd300, 0x04}, {"antic", 0xd400, 0x10}
	};
	unsigned c, r;
	fprintf(f, "# last value written per register over all its mirrors; -- never written\n");
	for (c = 0; c < sizeof chips / sizeof chips[0]; c++) {
		for (r = 0; r < chips[c].count; r++) {
			int v = wr_latch[chips[c].base + r - 0xd000];
			if (v >= 0)
				fprintf(f, "%s $%04X $%02X\n", chips[c].chip, chips[c].base + r, v);
			else
				fprintf(f, "%s $%04X --\n", chips[c].chip, chips[c].base + r);
		}
	}
}

static void write_live(FILE *f)
{
	int i;
	fprintf(f, "# emulator state at the stop (not write latches)\n");
	fprintf(f, "antic dlist_counter $%04X\nantic nmist $%02X\nantic ypos %d\n",
	        ANTIC_dlist, ANTIC_NMIST, ANTIC_ypos);
	fprintf(f, "gtia collisions M0PL..M3PL $%02X $%02X $%02X $%02X\n",
	        GTIA_M0PL, GTIA_M1PL, GTIA_M2PL, GTIA_M3PL);
	fprintf(f, "gtia collisions P0PL..P3PL $%02X $%02X $%02X $%02X\n",
	        GTIA_P0PL, GTIA_P1PL, GTIA_P2PL, GTIA_P3PL);
	fprintf(f, "pokey irqst $%02X irqen $%02X skctl $%02X audctl $%02X\n",
	        POKEY_IRQST, POKEY_IRQEN, POKEY_SKCTL, POKEY_AUDCTL[0]);
	for (i = 0; i < 4; i++)
		fprintf(f, "pokey audf%d $%02X audc%d $%02X\n", i + 1, POKEY_AUDF[i], i + 1, POKEY_AUDC[i]);
	fprintf(f, "pia pactl $%02X pbctl $%02X porta $%02X portb $%02X\n",
	        PIA_PACTL, PIA_PBCTL, PIA_PORTA, PIA_PORTB);
}

static void state_dir(const State *s, char *buf, size_t n)
{
	snprintf(buf, n, "%s/%s", out_dir, s->name);
}

static void put_u16(FILE *f, unsigned v) { fputc(v & 0xff, f); fputc((v >> 8) & 0xff, f); }
static void put_u32(FILE *f, unsigned long v) { put_u16(f, v & 0xffff); put_u16(f, (v >> 16) & 0xffff); }

static void reach(State *s, const char *why)
{
	char dir[1024];
	FILE *f;
	int i, me = (int) (s - states);
	s->reached = 1;
	s->reached_frame = frame_no;
	if (survey_split_name && strcmp(s->name, survey_split_name) == 0)
		survey_split(frame_no);
	if (budget_split_name && strcmp(s->name, budget_split_name) == 0)
		budget_split(frame_no);
	/* states that wait for this one count their pc executions from here */
	for (i = 0; i < n_states; i++)
		if (states[i].after == me)
			states[i].base = pc_count[states[i].addr];
	if (!s->requested)
		return;
	if (trace_sync) {
		char what[80];
		snprintf(what, sizeof what, "state %s", s->name);
		sync_event(what, CPU_regPC, in_insn);
	}
	state_dir(s, dir, sizeof dir);
	mkdir_p(dir);
	f = open_out(dir, "ram.bin", "wb");
	if (fwrite(MEMORY_mem, 1, 0x10000, f) != 0x10000)
		die(EXIT_IO, "short write in %s", dir);
	fclose(f);
	/* the last writer of each RAM byte, u32 little-endian: a PC, $1FFFA (the NMI entry push),
	   $1FFFE (the IRQ entry push), $20000 (the emulator) or $FFFFFFFF (never written) */
	f = open_out(dir, "writer.bin", "wb");
	for (i = 0; i < 0x10000; i++)
		put_u32(f, ALLEYCAT_writer[i]);
	fclose(f);
	f = open_out(dir, "cpu.txt", "w");
	fprintf(f, "PC $%04X\nA $%02X\nX $%02X\nY $%02X\nS $%02X\nP $%02X\n",
	        CPU_regPC, CPU_regA, CPU_regX, CPU_regY, CPU_regS, CPU_regP);
	fclose(f);
	f = open_out(dir, "chips.txt", "w");
	write_latches(f);
	write_live(f);
	fclose(f);
	if (trace_sync) {
		/* the execution counts so far: the host run's coverage is the difference of two. A
		   state reached in the instruction hook is before that instruction (as its event's
		   instruction count is), so its own count is not in them. */
		f = open_out(dir, "coverage.bin", "wb");
		for (i = 0; i < 0x10000; i++)
			put_u32(f, pc_count[i] - (in_insn && i == CPU_regPC ? 1 : 0));
		fclose(f);
	}
	f = open_out(dir, "info.txt", "w");
	fprintf(f, "state %s\nreason %s\nframe %lu\nline %d\ncycle %d\ninstructions %llu\n",
	        s->name, why, frame_no, ANTIC_ypos, machine_cycle(), insn_count);
	fclose(f);
	/* a frame state is reached before its frame is drawn; any other mid-frame, so its image is
	   the next frame, the first drawn wholly after it */
	s->frame_pending = s->kind[0] == 'f' ? 1 : 2;
	printf("refrun: stop %s reason=%s frame=%lu line=%d cycle=%d instructions=%llu pc=$%04X\n",
	       s->name, why, frame_no, ANTIC_ypos, machine_cycle(), insn_count, CPU_regPC);
	requested_left--;
}

static void line_hook(int line)
{
	UBYTE *r;
	int k;
	if (line < PM_FIRST || line >= PM_FIRST + PM_LINES)
		return;
	r = pm_frame[line - PM_FIRST];
	r[0] = GTIA_GRAFP0; r[1] = GTIA_GRAFP1; r[2] = GTIA_GRAFP2; r[3] = GTIA_GRAFP3;
	r[4] = GTIA_GRAFM;
	r[5] = GTIA_HPOSP0; r[6] = GTIA_HPOSP1; r[7] = GTIA_HPOSP2; r[8] = GTIA_HPOSP3;
	r[9] = GTIA_HPOSM0; r[10] = GTIA_HPOSM1; r[11] = GTIA_HPOSM2; r[12] = GTIA_HPOSM3;
	r[13] = GTIA_SIZEP0; r[14] = GTIA_SIZEP1; r[15] = GTIA_SIZEP2; r[16] = GTIA_SIZEP3;
	r[17] = GTIA_SIZEM;
	r[18] = GTIA_COLPM0; r[19] = GTIA_COLPM1; r[20] = GTIA_COLPM2; r[21] = GTIA_COLPM3;
	r[22] = GTIA_COLPF3; r[23] = GTIA_PRIOR; r[24] = ANTIC_DMACTL; r[25] = GTIA_GRACTL;
	r[26] = GTIA_VDELAY; r[27] = pm_writes[line - PM_FIRST];
	r[28] = GTIA_COLPF0; r[29] = GTIA_COLPF1; r[30] = GTIA_COLPF2; r[31] = GTIA_COLBK;
	pm_writes[line - PM_FIRST] = 0;
	pm_drawn = line;
	memcpy(r + PM_REGS, GTIA_pm_scanline, PM_COVER);
	/* --trace pm: the lines with a player or missile on them, without the coverage */
	if (trace_pm) {
		for (k = 0; k < PM_COVER && !r[PM_REGS + k]; k++)
			;
		if (k < PM_COVER) {
			put_u32(trace_pm, frame_no);
			fputc(line, trace_pm);
			fwrite(r, 1, PM_REGS, trace_pm);
		}
	}
}

/* a CPU write to a GTIA player, missile or colour register on a line before ANTIC draws it */
static void pm_write(UWORD addr)
{
	unsigned r = addr & 0x1f;
	int line = ANTIC_ypos - PM_FIRST + (ANTIC_ypos == pm_drawn);
	if ((addr & 0xff00) != 0xd000 || line < 0 || line >= PM_LINES)
		return;
	if (r <= 0x0c)
		pm_writes[line] |= 1;
	else if (r <= 0x11)
		pm_writes[line] |= 4;
	else if (r <= 0x1b)
		pm_writes[line] |= 2;
}

static void write_pm(const char *dir, const char *name)
{
	FILE *f = open_out(dir, name, "wb");
	if (fwrite(pm_frame, 1, sizeof pm_frame, f) != sizeof pm_frame)
		die(EXIT_IO, "short write in %s", dir);
	fclose(f);
}

/* The first frame drawn wholly after the state: 384x240, as a PPM and as the Atari colour bytes
   GTIA put out (frame.bin, one byte a pixel, the screen buffer itself). */
static void write_frame(const State *s)
{
	char dir[1024];
	const UBYTE *src = (const UBYTE *) Screen_atari;
	int i;
	FILE *f;
	state_dir(s, dir, sizeof dir);
	f = open_out(dir, "frame.bin", "wb");
	for (i = 0; i < Screen_WIDTH * Screen_HEIGHT; i++)
		fputc(src[i], f);
	fclose(f);
	write_pm(dir, "pm.bin");
	f = open_out(dir, "frame.ppm", "wb");
	fprintf(f, "P6\n%d %d\n255\n", Screen_WIDTH, Screen_HEIGHT);
	for (i = 0; i < Screen_WIDTH * Screen_HEIGHT; i++) {
		int c = Colours_table[src[i]];
		fputc((c >> 16) & 0xff, f);
		fputc((c >> 8) & 0xff, f);
		fputc(c & 0xff, f);
	}
	fclose(f);
}

/* --frames FIRST:LAST: colour bytes, PM trace, and the alley checkpoint. */
static unsigned long frames_first = 1, frames_last = 0;

static void write_range_frame(void)
{
	char dir[1024], name[32];
	const UBYTE *src = (const UBYTE *) Screen_atari;
	FILE *f;
	snprintf(dir, sizeof dir, "%s/frames", out_dir);
	mkdir_p(dir);
	snprintf(name, sizeof name, "%05lu.bin", frame_no);
	f = open_out(dir, name, "wb");
	fwrite(src, 1, (size_t) Screen_WIDTH * Screen_HEIGHT, f);
	fclose(f);
	snprintf(name, sizeof name, "%05lu.pm", frame_no);
	write_pm(dir, name);
	snprintf(name, sizeof name, "%05lu.state", frame_no);
	f = open_out(dir, name, "w");
	/* Cat X, Y, motion, mode, walk-in flag and lives, sampled at frame end. */
	fprintf(f, "%u %u %u %u %u %u\n", MEMORY_mem[0x9987], MEMORY_mem[0x9996],
	        MEMORY_mem[0x9995], MEMORY_mem[0x998f], MEMORY_mem[0x990f], MEMORY_mem[0x02a5]);
	fclose(f);
}

/* ---- the host trace ---- */

/* One line of host-sync.txt: the event, its PC and visit, the registers, the instructions
   retired before it (a state reached in the instruction hook is before its instruction), the
   frame, and the CRC-32 of each 4 KB block of $0000-$BFFF with page one at and below S zeroed
   (the dead stack, which the host's frames need not match: T13). */
static void sync_event(const char *what, UWORD pc, int executing)
{
	static UBYTE ram[0xc000];
	unsigned long visit = (vis_epoch[pc] == epoch ? vis[pc] : 0) + (executing ? 0 : 1);
	int b;
	CPU_GetStatus();
	memcpy(ram, MEMORY_mem, sizeof ram);
	memset(ram + 0x100, 0, (size_t) CPU_regS + 1);
	fprintf(trace_sync, "%s pc=$%04X visit=%lu a=$%02X x=$%02X y=$%02X s=$%02X p=$%02X "
	        "instructions=%llu frame=%lu crc=", what, pc, visit, CPU_regA, CPU_regX, CPU_regY,
	        CPU_regS, CPU_regP, insn_count - (executing ? 1 : 0), frame_no);
	for (b = 0; b < 12; b++)
		fprintf(trace_sync, "%s%08lx", b ? "," : "",
		        (unsigned long) crc32(0L, ram + b * 0x1000, 0x1000));
	fputc('\n', trace_sync);
	epoch++;
	if (executing) {
		vis_epoch[pc] = epoch;
		vis[pc] = 1;
	}
}

/* host-io.bin, 10 bytes per chip access: instruction count u32, PC u16, address u16, 0 read or
   1 write u8, value u8 (little-endian) */
static void host_io(int write, UWORD addr, UBYTE value)
{
	put_u32(trace_hostio, (unsigned long) insn_count);
	put_u16(trace_hostio, cur_pc);
	put_u16(trace_hostio, addr);
	fputc(write, trace_hostio);
	fputc(value, trace_hostio);
}

/* ---- hooks ---- */

/* NMOS 6502 instruction length, undocumented opcodes included. */
static int insn_length(UBYTE op)
{
	int c = op & 0x1f;
	switch (c) {
	case 0x00:
		return op == 0x20 ? 3 : (op == 0x00 || op == 0x40 || op == 0x60) ? 1 : 2;
	case 0x02:
		return (op == 0x82 || op == 0xa2 || op == 0xc2 || op == 0xe2) ? 2 : 1;
	case 0x12: case 0x08: case 0x0a: case 0x18: case 0x1a:
		return 1;
	case 0x19: case 0x1b: case 0x0c: case 0x0d: case 0x0e: case 0x0f:
	case 0x1c: case 0x1d: case 0x1e: case 0x1f:
		return 3;
	default:
		return 2;
	}
}

static int ram_true(const State *s)
{
	UBYTE b = MEMORY_mem[s->addr];
	if (s->op[0] == '=')
		return b == s->value;
	if (s->op[0] == '!')
		return b != s->value;
	return (b & s->value) != 0;
}

/* A state is armed once its prerequisite is reached. */
static int armed(const State *s)
{
	return !s->reached && (s->after < 0 || states[s->after].reached);
}

static void check_insn_states(void)
{
	int i;
	if (write_hit >= 0) {
		State *w = &states[write_hit];
		write_hit = -1;
		reach(w, "write");
	}
	for (i = 0; i < n_states; i++) {
		State *s = &states[i];
		if (!armed(s))
			continue;
		if (s->kind[0] == 'p') {
			if (cur_pc == s->addr && pc_count[cur_pc] - s->base == s->count)
				reach(s, "pc");
		}
		else if (s->kind[0] == 'r') {
			if (ram_true(s))
				reach(s, "ram");
		}
	}
}

/* the 6502's effective address of op at pc, X and Y as now; *kind 1 a read, 2 a store, 3 both;
   ptr the pointer's address for (zp,X) and (zp),Y, else -1. 0 for no memory operand. */
static int rt_operand(UWORD pc, UBYTE op, int *kind, long *ptr)
{
	UBYTE cc = op & 3, aaa = op >> 5, bbb = (op >> 2) & 7;
	UBYTE b1 = MEMORY_mem[(UWORD) (pc + 1)];
	UWORD ab = (UWORD) (b1 | MEMORY_mem[(UWORD) (pc + 2)] << 8);
	UBYTE x = CPU_regX, y = CPU_regY;
	int mode = -1;          /* 0 zp, 1 zp,X, 2 zp,Y, 3 abs, 4 abs,X, 5 abs,Y, 6 (zp,X), 7 (zp),Y */
	*ptr = -1;
	*kind = 0;
	if (cc == 1) {
		static const int m[8] = {6, 0, -1, 3, 7, 1, 5, 4};
		mode = m[bbb];
		*kind = aaa == 4 ? 2 : 1;
	}
	else if (cc == 2) {
		static const int m[8] = {-1, 0, -1, 3, -1, 1, -1, 4};
		mode = m[bbb];
		if (aaa == 4 || aaa == 5) {
			if (mode == 1) mode = 2;
			if (mode == 4) mode = 5;
		}
		*kind = aaa == 4 ? 2 : aaa == 5 ? 1 : 3;
		if (mode < 0 && !(aaa == 5 && bbb == 0))
			mode = -1;
	}
	else if (cc == 0) {
		static const int m[8] = {-1, 0, -1, 3, -1, 1, -1, 4};
		if (aaa >= 4 || (aaa == 1 && (bbb == 1 || bbb == 3))) {
			mode = m[bbb];
			*kind = aaa == 4 ? 2 : 1;
		}
		if (aaa == 4 && bbb == 7)
			mode = -1;
	}
	else if (aaa == 5) {    /* LAX */
		static const int m[8] = {6, 0, -1, 3, 7, 2, -1, 5};
		mode = m[bbb];
		*kind = 1;
		if (mode < 0)
			die(EXIT_EMULATOR, "--trace readtime: opcode $%02X in a DLI at $%04X", op, pc);
	}
	else
		die(EXIT_EMULATOR, "--trace readtime: opcode $%02X in a DLI at $%04X", op, pc);
	switch (mode) {
	case 0: return b1;
	case 1: return (UBYTE) (b1 + x);
	case 2: return (UBYTE) (b1 + y);
	case 3: return ab;
	case 4: return (UWORD) (ab + x);
	case 5: return (UWORD) (ab + y);
	case 6: *ptr = (UBYTE) (b1 + x);
		return MEMORY_mem[*ptr] | MEMORY_mem[(UBYTE) (*ptr + 1)] << 8;
	case 7: *ptr = b1;
		return (UWORD) ((MEMORY_mem[b1] | MEMORY_mem[(UBYTE) (b1 + 1)] << 8) + y);
	default:
		*kind = 0;
		return 0;
	}
}

static void rt_read(UWORD pc, long a)
{
	if (a >= 0xd000 && a < 0xd800)
		return;
	rt_reads[pc]++;
	if (rt_snap[a] != MEMORY_mem[a]) {
		rt_diffs[pc]++;
		if (rt_logged++ < RT_MAX_LOG)
			fprintf(trace_rt_log, "frame=%lu line=%d pc=$%04X addr=$%04lX instant=$%02X read=$%02X writer=$%05lX\n",
			        frame_no, ANTIC_ypos, pc, a, rt_snap[a], MEMORY_mem[a],
			        (unsigned long) ALLEYCAT_writer[a]);
	}
}

static void rt_insn(UWORD pc, UBYTE op)
{
	int kind, a;
	long ptr;
	if (rt_store >= 0) {
		rt_snap[rt_store] = MEMORY_mem[rt_store];
		rt_store = -1;
	}
	if (op == 0x40) {       /* RTI */
		rt_depth--;
		if (rt_depth == rt_vbi) {
			memcpy(rt_snap, MEMORY_mem, sizeof rt_snap);
			rt_have = 1;
			rt_vbi = -1;
		}
	}
	if (!in_dli || !rt_have)
		return;
	a = rt_operand(pc, op, &kind, &ptr);
	if (ptr >= 0) {
		rt_read(pc, ptr);
		rt_read(pc, (UBYTE) (ptr + 1));
	}
	if (kind & 1)
		rt_read(pc, a);
	if ((kind & 2) && !(a >= 0xd000 && a < 0xd800))
		rt_store = a;
}

static int rt_operand(UWORD pc, UBYTE op, int *kind, long *ptr);

static void dli_read(long a)
{
	if (a >= 0xd000 && a < 0xd800)
		return;
	dli_seen[a] = 1;
	fputc(3, trace_dli);
	fputc(MEMORY_mem[a], trace_dli);
	put_u16(trace_dli, (UWORD) a);
	put_u32(trace_dli, 0);
	put_u32(trace_dli, 0);
}

/* --trace dli: the reads of a DLI's instruction, before it runs */
static void dli_reads(UWORD pc, UBYTE op)
{
	int kind, a;
	long ptr;
	a = rt_operand(pc, op, &kind, &ptr);
	if (ptr >= 0) {
		dli_read(ptr);
		dli_read((UBYTE) (ptr + 1));
	}
	if (kind & 1)
		dli_read(a);
}

static void dli_store_hook(UWORD addr, UBYTE value)
{
	if (!dli_seen[addr])
		return;
	fputc(4, trace_dli);
	fputc(dli_depth > 0, trace_dli);
	put_u16(trace_dli, addr);
	put_u16(trace_dli, ANTIC_ypos);
	put_u16(trace_dli, machine_cycle());
	fputc(MEMORY_mem[addr], trace_dli);
	fputc(value, trace_dli);
	put_u16(trace_dli, 0);
}

static void insn_hook(void)
{
	UWORD pc = CPU_regPC;
	UBYTE op = MEMORY_mem[pc];
	int len = insn_length(op), i;
	cur_pc = pc;
	ALLEYCAT_writer_pc = pc;
	insn_count++;
	pc_count[pc]++;
	if (vis_epoch[pc] != epoch) {
		vis_epoch[pc] = epoch;
		vis[pc] = 0;
	}
	vis[pc]++;
	survey_insn(pc, op);
	budget_insn(pc, op);
	for (i = 0; i < len; i++)
		ALLEYCAT_exec_map[(UWORD) (pc + i)] = 1;
	if (trace_rt)
		rt_insn(pc, op);
	if (trace_dli && in_dli) {
		fputc(0, trace_dli);
		fputc(op, trace_dli);
		put_u16(trace_dli, pc);
		put_u16(trace_dli, ANTIC_ypos);
		put_u16(trace_dli, machine_cycle());
		fputc(CPU_regX, trace_dli);
		fputc(CPU_regY, trace_dli);
		put_u16(trace_dli, 0);
		dli_reads(pc, op);
	}
	if (trace_dli && op == 0x40 && dli_depth > 0)
		dli_depth--;
	if (in_dli && op == 0x40)
		in_dli = 0;
	if (trace_pc) {
		/* 12 bytes: frame u32, line u16, machine cycle u16, pc u16, opcode u8, pad u8 */
		put_u32(trace_pc, frame_no);
		put_u16(trace_pc, ANTIC_ypos);
		put_u16(trace_pc, machine_cycle());
		put_u16(trace_pc, pc);
		fputc(op, trace_pc);
		fputc(0, trace_pc);
	}
	/* an RTI ends the interrupt handler the irq trace's last open nmi, irq or brk entered */
	if (trace_irq && op == 0x40)
		fprintf(trace_irq, "rti instructions=%llu frame=%lu line=%d cycle=%d pc=$%04X\n",
		        insn_count, frame_no, ANTIC_ypos, machine_cycle(), pc);
	in_insn = 1;
	check_insn_states();
	in_insn = 0;
}

static void irq_hook(int kind, UWORD pc)
{
	static const char *names[] = {"nmi", "irq", "brk"};
	static const UWORD vectors[] = {0xfffa, 0xfffe, 0xfffe};
	survey_irq(kind, pc);
	budget_irq(kind, pc);
	if (trace_dli) {
		dli_depth++;
		if (kind == 0 && !(ANTIC_NMIST & 0x80)) {
			fputc(5, trace_dli);
			fputc(0, trace_dli);
			put_u16(trace_dli, 0);
			put_u16(trace_dli, ANTIC_ypos);
			put_u16(trace_dli, machine_cycle());
			put_u32(trace_dli, 0);
		}
	}
	if ((trace_dli || trace_rt) && kind == 0 && (ANTIC_NMIST & 0x80)) {
		if (in_dli)
			die(EXIT_EMULATOR, "--trace dli: a DLI's NMI inside a DLI (frame %lu line %d)", frame_no, ANTIC_ypos);
		in_dli = 1;
		rt_dlis++;
	}
	if (trace_rt) {
		if (kind == 0 && !(ANTIC_NMIST & 0x80) && rt_vbi < 0)
			rt_vbi = rt_depth;
		rt_depth++;
	}
	if (trace_sync)
		sync_event(names[kind], pc, 0);
	if (trace_irq)
		fprintf(trace_irq, "%s instructions=%llu frame=%lu line=%d cycle=%d pc=$%04X vector=$%04X nmist=$%02X irqst=$%02X\n",
		        names[kind], insn_count, frame_no, ANTIC_ypos, machine_cycle(), pc,
		        MEMORY_mem[vectors[kind]] | (MEMORY_mem[vectors[kind] + 1] << 8), ANTIC_NMIST, POKEY_IRQST);
}

static void io_line(char rw, UWORD addr, UBYTE value)
{
	fprintf(trace_io, "%c instructions=%llu frame=%lu line=%d cycle=%d pc=$%04X addr=$%04X value=$%02X\n",
	        rw, insn_count, frame_no, ANTIC_ypos, machine_cycle(), cur_pc, addr, value);
}

static void hw_read_hook(UWORD addr, UBYTE value)
{
	survey_hw(0, addr, value);
	budget_hw(0, addr, value);
	if (trace_hostio)
		host_io(0, addr, value);
	if (trace_io)
		io_line('r', addr, value);
}

static void hw_write_hook(UWORD addr, UBYTE value)
{
	int i;
	survey_hw(1, addr, value);
	budget_hw(1, addr, value);
	pm_write(addr);
	if (addr >= 0xd000 && addr < 0xd800) {
		/* GTIA repeats every $20 bytes, POKEY and ANTIC every $10, PIA every 4 */
		static const unsigned mask[8] = {0x1f, 0xff, 0x0f, 0x03, 0x0f, 0xff, 0xff, 0xff};
		unsigned page = addr & 0xff00;
		wr_latch[page + (addr & mask[(page >> 8) & 7]) - 0xd000] = value;
	}
	for (i = 0; i < n_states && write_hit < 0; i++)
		if (states[i].kind[0] == 'w' && armed(&states[i]) && states[i].addr == addr
		    && states[i].value == value)
			write_hit = i;
	if (trace_hostio)
		host_io(1, addr, value);
	if (trace_io)
		io_line('w', addr, value);
}

static void code_write_hook(UWORD addr, UBYTE old, UBYTE value)
{
	survey_codewrite(addr, old, value);
	if (trace_code)
		fprintf(trace_code, "codewrite instructions=%llu frame=%lu line=%d cycle=%d pc=$%04X addr=$%04X old=$%02X new=$%02X\n",
		        insn_count, frame_no, ANTIC_ypos, machine_cycle(), cur_pc, addr, old, value);
}

/* the display-list fetches, for --trace dli and --survey */
static void survey_dl_hook(UWORD at, UBYTE ir, UWORD operand)
{
	if (trace_dli) {
		fputc(1, trace_dli);
		fputc(ir, trace_dli);
		put_u16(trace_dli, at);
		put_u16(trace_dli, ANTIC_ypos);
		put_u16(trace_dli, machine_cycle());
		put_u16(trace_dli, operand);
		put_u16(trace_dli, 0);
	}
	if (survey_split_name)
		survey_dl(at, ir, operand);
}

static void ram_write_hook(UWORD addr, UBYTE value)
{
	if (addr < RAM_FIRST || addr >= RAM_FIRST + RAM_SIZE)
		return;
	/* 16 bytes: instruction count u32 (this instruction's, as io.log's), frame u32, line u16,
	   machine cycle u8, value u8, address u16, the storing instruction's PC u16 */
	put_u32(trace_ram, (unsigned long) insn_count);
	put_u32(trace_ram, frame_no);
	put_u16(trace_ram, ANTIC_ypos);
	fputc(machine_cycle(), trace_ram);
	fputc(value, trace_ram);
	put_u16(trace_ram, addr);
	put_u16(trace_ram, cur_pc);
}

static int images_pending(void)
{
	int i;
	for (i = 0; i < n_states; i++)
		if (states[i].frame_pending)
			return 1;
	return 0;
}

/* ---- main ---- */

static void usage(void)
{
	fprintf(stderr,
	        "usage: refrun --atr FILE --out DIR --states FILE --stop NAME[,NAME...]\n"
	        "              [--input SCRIPT] [--video ntsc|pal] [--seed N] [--max-frames N]\n"
	        "              [--trace pc,irq,io,code,host,pm,ram,dli,pokey,readtime] [--survey SPLIT] [--config FILE]\n"
	        "              [--budget SPLIT --budget-table FILE [--budget-display FILE]]\n"
	        "              [--frames FIRST:LAST]\n");
	exit(EXIT_USAGE);
}

int main(int argc, char **argv)
{
	const char *atr = NULL, *states_path = NULL, *stop = NULL, *input_path = NULL;
	const char *video = "ntsc", *trace = "", *config = NULL, *budget_table = NULL;
	const char *budget_display_path = NULL;
	unsigned long seed = 0, max_frames = 6000;
	char *a8argv[20];
	int a8argc = 0, i, next_event = 0, rc;
	input_template_t input;
	FILE *f;

	for (i = 1; i < argc; i++) {
		const char *o = argv[i];
		if (i + 1 >= argc)
			usage();
		if (!strcmp(o, "--atr")) atr = argv[++i];
		else if (!strcmp(o, "--out")) out_dir = argv[++i];
		else if (!strcmp(o, "--states")) states_path = argv[++i];
		else if (!strcmp(o, "--stop")) stop = argv[++i];
		else if (!strcmp(o, "--input")) input_path = argv[++i];
		else if (!strcmp(o, "--video")) video = argv[++i];
		else if (!strcmp(o, "--trace")) trace = argv[++i];
		else if (!strcmp(o, "--config")) config = argv[++i];
		else if (!strcmp(o, "--survey")) survey_split_name = argv[++i];
		else if (!strcmp(o, "--budget")) budget_split_name = argv[++i];
		else if (!strcmp(o, "--budget-table")) budget_table = argv[++i];
		else if (!strcmp(o, "--budget-display")) budget_display_path = argv[++i];
		else if (!strcmp(o, "--seed")) { if (!parse_num(argv[++i], &seed)) usage(); }
		else if (!strcmp(o, "--max-frames")) { if (!parse_num(argv[++i], &max_frames)) usage(); }
		else if (!strcmp(o, "--frames")) {
			if (sscanf(argv[++i], "%lu:%lu", &frames_first, &frames_last) != 2 || frames_last < frames_first)
				usage();
		}
		else usage();
	}
	if (!atr || !out_dir || !states_path || !stop || !config)
		usage();
	if (strcmp(video, "ntsc") && strcmp(video, "pal"))
		usage();
	{
		/* atari800 falls back to the user's own config when the file is missing */
		struct stat st;
		if (stat(config, &st) != 0 || !S_ISREG(st.st_mode))
			die(EXIT_USAGE, "config file %s does not exist", config);
	}

	load_states(states_path);
	{
		char buf[1024], *p;
		snprintf(buf, sizeof buf, "%s", stop);
		for (p = strtok(buf, ","); p; p = strtok(NULL, ",")) {
			int k = find_state(p);
			if (k < 0)
				die(EXIT_USAGE, "unknown state %s (not in %s)", p, states_path);
			if (!states[k].requested) {
				states[k].requested = 1;
				requested_left++;
			}
		}
	}
	if (requested_left == 0)
		usage();
	if (survey_split_name && find_state(survey_split_name) < 0)
		die(EXIT_USAGE, "unknown survey split state %s (not in %s)", survey_split_name, states_path);
	if (budget_split_name && find_state(budget_split_name) < 0)
		die(EXIT_USAGE, "unknown budget split state %s (not in %s)", budget_split_name, states_path);
	if (!budget_split_name != !budget_table || (budget_display_path && !budget_split_name))
		usage();
	if (input_path)
		load_input(input_path);

	mkdir_p(out_dir);
	if (strstr(trace, "pc")) trace_pc = open_out(out_dir, "trace-pc.bin", "wb");
	if (strstr(trace, "irq")) trace_irq = open_out(out_dir, "irq.log", "w");
	if (strstr(trace, "io")) trace_io = open_out(out_dir, "io.log", "w");
	if (strstr(trace, "pm")) trace_pm = open_out(out_dir, "pm.trace", "wb");
	if (strstr(trace, "code")) trace_code = open_out(out_dir, "codewrite.log", "w");
	if (strstr(trace, "ram")) trace_ram = open_out(out_dir, "ram.trace", "wb");
	if (strstr(trace, "readtime")) {
		trace_rt = open_out(out_dir, "dli-reads.txt", "w");
		trace_rt_log = open_out(out_dir, "dli-reads.log", "w");
	}
	if (strstr(trace, "dli")) trace_dli = open_out(out_dir, "trace-dli.bin", "wb");
	if (strstr(trace, "host")) {
		trace_sync = open_out(out_dir, "host-sync.txt", "w");
		trace_hostio = open_out(out_dir, "host-io.bin", "wb");
	}
	for (i = 0; i < 0x800; i++)
		wr_latch[i] = -1;
	for (i = 0; i < 0x10000; i++)
		ALLEYCAT_writer[i] = ALLEYCAT_WRITER_NONE;

	ALLEYCAT_random_seed = (int) (seed % 0x7fffffff);
	ALLEYCAT_insn_hook = insn_hook;
	ALLEYCAT_irq_hook = irq_hook;
	ALLEYCAT_hw_read_hook = hw_read_hook;
	ALLEYCAT_hw_write_hook = hw_write_hook;
	ALLEYCAT_code_write_hook = code_write_hook;
	ALLEYCAT_line_hook = line_hook;
	if (trace_ram && trace_dli)
		die(EXIT_USAGE, "--trace ram and dli both take the RAM write hook");
	if (trace_ram)
		ALLEYCAT_ram_write_hook = ram_write_hook;
	if (trace_dli)
		ALLEYCAT_ram_write_hook = dli_store_hook;
	if (survey_split_name)
		survey_open(survey_split_name);
	if (survey_split_name || trace_dli)
		ALLEYCAT_dl_hook = survey_dl_hook;
	if (budget_split_name) {
		budget_open(budget_table, budget_split_name);
		if (budget_display_path)
			budget_display(budget_display_path);
		ALLEYCAT_cycles_hook = budget_cycles;
	}

	/* Atari 800, 48 KB, built-in AltirraOS, no SIO patch (the OS's own SIO code runs), no host
	   clock; an empty config so no user setting applies. */
	a8argv[a8argc++] = "atari800";
	a8argv[a8argc++] = "-config";
	a8argv[a8argc++] = (char *) config;
	a8argv[a8argc++] = "-atari";
	a8argv[a8argc++] = "-800-rev";
	a8argv[a8argc++] = "altirra";
	a8argv[a8argc++] = strcmp(video, "pal") ? "-ntsc" : "-pal";
	a8argv[a8argc++] = "-nopatch";
	a8argv[a8argc++] = "-nortime";
	if (strstr(trace, "pokey")) {
		/* --trace pokey: atari800's own POKEY recorder, AUDF1, AUDC1 ... AUDF4, AUDC4 and AUDCTL
		   once a frame (pokeyrec.c, at the scanline count of a frame) */
		static char rec_path[1024];
		snprintf(rec_path, sizeof rec_path, "%s/pokeyrec.dat", out_dir);
		a8argv[a8argc++] = "-pokeyrec";
		a8argv[a8argc++] = "-pokeyrec-file";
		a8argv[a8argc++] = rec_path;
		a8argv[a8argc++] = "-pokeyrec-interval";
		a8argv[a8argc++] = strcmp(video, "pal") ? "262" : "312";
	}
	a8argv[a8argc++] = (char *) atr;
	a8argv[a8argc] = NULL;
	libatari800_continue_emulation_on_brk(0);
	if (!libatari800_init(a8argc, a8argv))
		die(EXIT_EMULATOR, "libatari800_init failed");
	libatari800_clear_input_array(&input);
	if (trace_ram)
		fwrite(MEMORY_mem + RAM_FIRST, 1, RAM_SIZE, trace_ram);

	f = open_out(out_dir, "run.txt", "w");
	fprintf(f, "atari800 7.2.1 libatari800, patched (tools/atari800/patches)\n"
	           "machine 800 48K, os altirra, video %s, sio patch off, seed %lu\n", video, seed);
	fclose(f);

	for (frame_no = 0; frame_no < max_frames
	     && (requested_left > 0 || images_pending() || frame_no <= frames_last); frame_no++) {
		for (i = 0; i < n_states; i++)
			if (states[i].kind[0] == 'f' && armed(&states[i]) && states[i].count == frame_no)
				reach(&states[i], "frame");
		while (next_event < n_events) {
			long due = event_due(&events[next_event]);
			if (due < 0 || (unsigned long) due > frame_no)
				break;
			apply_event(&input, &events[next_event++]);
		}
		if (trace_dli) {
			fputc(2, trace_dli);
			fputc(0, trace_dli);
			put_u16(trace_dli, 0);
			put_u32(trace_dli, frame_no);
			put_u32(trace_dli, 0);
		}
		rc = libatari800_next_frame(&input);
		if (!rc && libatari800_error_code != LIBATARI800_DLIST_ERROR) {
			crashed = 1;
			fprintf(stderr, "refrun: emulator stop at frame %lu: %s (pc=$%04X)\n",
			        frame_no, libatari800_error_message(), CPU_regPC);
		}
		survey_frame(frame_no);
		budget_frame(frame_no);
		for (i = 0; i < n_states; i++)
			if (states[i].frame_pending && --states[i].frame_pending == 0)
				write_frame(&states[i]);
		if (frame_no >= frames_first && frame_no <= frames_last)
			write_range_frame();
		if (crashed)
			break;
	}

	f = open_out(out_dir, "coverage.bin", "wb");
	for (i = 0; i < 0x10000; i++)
		put_u32(f, pc_count[i]);
	fclose(f);
	if (trace_pc) fclose(trace_pc);
	if (trace_irq) fclose(trace_irq);
	if (trace_io) fclose(trace_io);
	if (trace_code) fclose(trace_code);
	if (trace_ram) fclose(trace_ram);
	if (trace_dli) fclose(trace_dli);
	if (trace_rt) {
		fprintf(trace_rt, "dlis %lu differing %lu\n", rt_dlis, rt_logged);
		for (i = 0; i < 0x10000; i++)
			if (rt_reads[i])
				fprintf(trace_rt, "pc $%04X reads %lu differ %lu\n", i, rt_reads[i], rt_diffs[i]);
		fclose(trace_rt);
		fclose(trace_rt_log);
	}
	if (trace_pm) fclose(trace_pm);
	if (trace_sync) fclose(trace_sync);
	if (trace_hostio) fclose(trace_hostio);
	if (survey_split_name) {
		f = open_out(out_dir, "survey.txt", "w");
		survey_close(f);
		fclose(f);
	}
	if (budget_split_name) {
		f = open_out(out_dir, "budget.txt", "w");
		budget_close(f);
		fclose(f);
	}

	if (crashed)
		return EXIT_EMULATOR;
	if (requested_left > 0) {
		for (i = 0; i < n_states; i++)
			if (states[i].requested && !states[i].reached)
				fprintf(stderr, "refrun: state %s not reached in %lu frames\n", states[i].name, max_frames);
		printf("refrun: result limit\n");
		return EXIT_LIMIT;
	}
	printf("refrun: result ok frames=%lu instructions=%llu\n", frame_no, insn_count);
	return EXIT_OK;
}
