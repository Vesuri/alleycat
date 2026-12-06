/* The POKEY oracle for make test-sound (docs/runtime.md, "The sound"): atari800 7.2.1's own
   sound engine, src/mzpokeysnd.c (the default, ENABLE_NEW_POKEY), compiled in unchanged with the
   reference build's config.h (NONLINEAR_MIXING: every channel's level is its own, 0-15), and
   driven tick by tick at the machine clock. Its tables, its event rules (the poly5 gate a channel
   event late, the high-pass latch) and its divider rules are what the model is checked against.

   The canonical state (oracle_reset): POKEY as ResetPokeyState leaves it (every poly at
   position 0), the nine registers written through Update_pokey_sound_mz, then STIMER, which
   reloads the four counters and sets channels 1 and 2 low and 3 and 4 high. Tick 0 is that
   write; a channel's first event comes at its divider.

   The resampling filter is not used: the engine is stepped below it (advance_ticks), and
   MZPOKEYSND_Init, which would build it, is not called. */
#include "mzpokeysnd.c"

#include <stdlib.h>

/* what the engine links against in atari800, unused here */
int Atari800_tv_mode = Atari800_TV_NTSC;
int GTIA_speaker = 0;
SLONG POKEYSND_playback_freq = 44100;
UBYTE POKEYSND_num_pokeys = 1;
int POKEYSND_snd_flags = 0;
int POKEYSND_volume = 0x100;
void (*POKEYSND_Process_ptr)(void *sndbuffer, int sndn) = NULL;
void (*POKEYSND_Update_ptr)(UWORD addr, UBYTE val, UBYTE chip, UBYTE gain) = NULL;
void (*POKEYSND_UpdateConsol_ptr)(int set) = NULL;
UBYTE *POKEYSND_process_buffer = NULL;
unsigned int POKEYSND_process_buffer_length = 0;
unsigned int POKEYSND_process_buffer_fill = 0;
void (*POKEYSND_GenerateSync)(unsigned int num_ticks) = NULL;
void REMEZ_CreateFilter(double h[], int numtaps, int numband, double bands[], const double des[],
                        const double weight[], int type)
{
	(void) h; (void) numtaps; (void) numband; (void) bands; (void) des; (void) weight; (void) type;
	abort();
}

static int s_tables = 0;
static PokeyState *ps = &pokey_states[0];

/* regs: AUDF1, AUDC1, ... AUDF4, AUDC4, AUDCTL, as atari800's POKEY recorder writes them */
void oracle_reset(const unsigned char regs[9])
{
	int i;
	if (!s_tables) {
		build_poly4();
		build_poly5();
		build_poly9();
		build_poly17();
		s_tables = 1;
	}
	ResetPokeyState(ps);
	Update_pokey_sound_mz(POKEY_OFFSET_AUDCTL, regs[8], 0, 1);
	for (i = 0; i < 8; i++)
		Update_pokey_sound_mz((UWORD) i, regs[i], 0, 1);
	Update_pokey_sound_mz(POKEY_OFFSET_STIMER, 0, 0, 1);
}

void oracle_step(int ticks)
{
	advance_ticks(ps, ticks);
}

/* a channel's level, 0 or its volume */
int oracle_level(int ch)
{
	switch (ch) {
	case 0: return ps->outvol_0;
	case 1: return ps->outvol_1;
	case 2: return ps->outvol_2;
	default: return ps->outvol_3;
	}
}

/* `n` levels of channel `ch`, one every `step` ticks from tick `step` on: each the level after
   the events of its tick */
void oracle_levels(int ch, int step, int n, unsigned char *out)
{
	int i;
	for (i = 0; i < n; i++) {
		advance_ticks(ps, step);
		out[i] = (unsigned char) oracle_level(ch);
	}
}

/* `n` window sums of channel `ch`'s level != 0, `window` ticks each, from tick 0: the box
   average the model's samples carry (tick t's level is the one after its events, constant to
   the next event) */
void oracle_windows(int ch, int window, int n, unsigned int *out)
{
	int i;
	int level = oracle_level(ch) != 0;
	for (i = 0; i < n; i++) {
		unsigned int sum = 0;
		int left = window;
		while (left) {
			/* to the next event of any channel or the window's end: the levels hold between */
			int dt = left;
			if (ps->c0divpos < dt) dt = ps->c0divpos;
			if (ps->c1divpos < dt) dt = ps->c1divpos;
			if (ps->c2divpos < dt) dt = ps->c2divpos;
			if (ps->c3divpos < dt) dt = ps->c3divpos;
			if (dt < 1) dt = 1;
			if (level)
				sum += (unsigned int) dt;
			advance_ticks(ps, dt);
			left -= dt;
			level = oracle_level(ch) != 0;
		}
		out[i] = sum;
	}
}

/* each channel's level summed over the next `ticks` ticks into out[0..3] (volume-only: its
   volume) */
void oracle_vsums(int ticks, unsigned int out[4])
{
	int c;
	for (c = 0; c < 4; c++)
		out[c] = 0;
	while (ticks) {
		int dt = ticks;
		if (ps->c0divpos < dt) dt = ps->c0divpos;
		if (ps->c1divpos < dt) dt = ps->c1divpos;
		if (ps->c2divpos < dt) dt = ps->c2divpos;
		if (ps->c3divpos < dt) dt = ps->c3divpos;
		if (dt < 1) dt = 1;
		for (c = 0; c < 4; c++)
			out[c] += (unsigned int) (oracle_level(c) * dt);
		advance_ticks(ps, dt);
		ticks -= dt;
	}
}

/* `count` window sums of channel `ch` from here on the grid of a beat loop: windows of
   floor((i + 1) t / n) - floor(i t / n) ticks, i counted mod n (the grid repeats every t ticks) */
void oracle_grid(int ch, unsigned int t, unsigned int n, unsigned int count, unsigned int *out)
{
	unsigned int i, q = t / n, r = t % n, err = 0;
	for (i = 0; i < count; i++) {
		unsigned int w = q;
		err += r;
		if (err >= n) {
			err -= n;
			w++;
		}
		oracle_windows(ch, (int) w, 1, &out[i]);
	}
}

/* a register write as atari800 makes it (offset 0-15) */
void oracle_write(int offset, int value)
{
	Update_pokey_sound_mz((UWORD) offset, (UBYTE) value, 0, 1);
}

/* the counters as STIMER and the dividers set them */
int oracle_divstart(int ch)
{
	switch (ch) {
	case 0: return ps->c0divstart;
	case 1: return ps->c1divstart;
	case 2: return ps->c2divstart;
	default: return ps->c3divstart;
	}
}

/* the engine's whole sound state but the change queue: the counters, the polys and every
   flip-flop; equal states run on alike */
void oracle_state(int out[20])
{
	out[0] = ps->c0divpos; out[1] = ps->c1divpos; out[2] = ps->c2divpos; out[3] = ps->c3divpos;
	out[4] = ps->poly4pos; out[5] = ps->poly5pos; out[6] = ps->poly9pos; out[7] = ps->poly17pos;
	out[8] = ps->c0t1; out[9] = ps->c0t2; out[10] = ps->c0t3;
	out[11] = ps->c1t1; out[12] = ps->c1t2; out[13] = ps->c1t3;
	out[14] = ps->c2t1; out[15] = ps->c2t2;
	out[16] = ps->c3t1; out[17] = ps->c3t2;
	out[18] = ps->outvol_0 | ps->outvol_1 << 4 | ps->outvol_2 << 8 | ps->outvol_3 << 12;
	out[19] = 0;
}

/* channel ch's gate: t1, the poly5 bit its last event latched */
int oracle_gate(int ch)
{
	switch (ch) {
	case 0: return ps->c0t1;
	case 1: return ps->c1t1;
	case 2: return ps->c2t1;
	default: return ps->c3t1;
	}
}

/* channel ch's gate after each of its next `n` events, `d` ticks apart: the poly5 bit the event
   latched, which the following event obeys */
void oracle_gates(int ch, int d, int n, unsigned char *out)
{
	int i;
	for (i = 0; i < n; i++) {
		int left = d;
		while (left) {
			int dt = left;
			if (ps->c0divpos < dt) dt = ps->c0divpos;
			if (ps->c1divpos < dt) dt = ps->c1divpos;
			if (ps->c2divpos < dt) dt = ps->c2divpos;
			if (ps->c3divpos < dt) dt = ps->c3divpos;
			if (dt < 1) dt = 1;
			advance_ticks(ps, dt);
			left -= dt;
		}
		out[i] = (unsigned char) oracle_gate(ch);
	}
}

/* the engine's tables, for the model's own (each entry's bit 0) */
int oracle_poly4(int i) { return poly4tbl[i] & 1; }
int oracle_poly5(int i) { return poly5tbl[i] & 1; }
int oracle_poly17(int i) { return poly17tbl[i] & 1; }
