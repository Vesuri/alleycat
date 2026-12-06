/* The dividers (make test-sound, docs/runtime.md "The sound"): src/runtime/sound.cpp's
   soundDivider against atari800's mzpokeysnd (tests/pokey_oracle.c), every AUDCTL with every
   pair of AUDF values, all four channels: the machine ticks between a channel's events are the
   engine's divstart. From Rescue on Fractalus's tools/pokey_divider_test.c (docs/donor-changes.md):
   its cases, with the engine itself as the oracle instead of a transcription, and the model's
   own function instead of a snapshot of it. Then the Paula period of every window
   (soundPeriod) against round(ticks x 3546895 / 1789772.5): the nearest, every one; and on an
   NTSC display (g_soundNtsc) 2 x ticks, Paula's clock POKEY's twice. And a beat loop's period
   (beatPeriod) on both, against round(ticks x ratio / windows), the nearest, over loops of 1-128
   windows (either neighbour within 1e-4 of a half, the PAL ratio's truncation).

   Last line "divider: ok (...)" or "divider: FAIL ...". */
#include <math.h>
#include <stdio.h>

void oracle_reset(const unsigned char regs[9]);
void oracle_write(int offset, int value);
int oracle_divstart(int ch);
unsigned int sound_divider(const unsigned char *regs, int c);
unsigned short sound_period(unsigned int ticks);
unsigned short sound_beat_period(unsigned int ticks, unsigned short windows);
void sound_set_ntsc(int ntsc);

int main(void)
{
	unsigned char regs[9] = {0};
	long long cases = 0;
	int ctl, lo, hi, c;
	unsigned int t;
	double worst = 0;
	int off = 0;
	oracle_reset(regs);
	for (ctl = 0; ctl < 256; ctl++) {
		regs[8] = (unsigned char) ctl;
		oracle_write(8, ctl);
		for (lo = 0; lo < 256; lo++) {
			regs[0] = regs[4] = (unsigned char) lo;
			oracle_write(0, lo);
			oracle_write(4, lo);
			for (hi = 0; hi < 256; hi++) {
				regs[2] = regs[6] = (unsigned char) hi;
				oracle_write(2, hi);
				oracle_write(6, hi);
				for (c = 0; c < 4; c++) {
					unsigned int got = sound_divider(regs, c);
					unsigned int want = (unsigned int) oracle_divstart(c);
					if (got != want) {
						printf("divider: FAIL AUDCTL $%02X channel %d AUDF $%02X/$%02X: %u ticks, "
						       "atari800 %u\n", ctl, c + 1, lo, hi, got, want);
						return 1;
					}
					cases++;
				}
			}
		}
	}
	for (t = 1; t <= 33069; t++) {
		double exact = t * 3546895.0 / 1789772.5;
		double d = fabs(sound_period(t) - exact);
		if (d > worst)
			worst = d;
		if ((unsigned) lround(exact) != sound_period(t))
			off++;
	}
	if (off || sound_period(33070) != 0) {
		printf("divider: FAIL %d periods not the nearest (%.3f off at worst)\n", off, worst);
		return 1;
	}
	sound_set_ntsc(1);
	for (t = 1; t <= 32767; t++)
		if (sound_period(t) != 2 * t) {
			printf("divider: FAIL NTSC: %u ticks give period %u, not %u\n", t, sound_period(t), 2 * t);
			return 1;
		}
	for (t = 32768; t <= 33069; t++)
		if (sound_period(t) != 0) {
			printf("divider: FAIL NTSC: %u ticks give a period, past Paula's longest\n", t);
			return 1;
		}
	/* beat loops: windows 1-128, each loop's period from 124 to 65,535 at a stride */
	{
		int ntsc, n;
		long long beats = 0;
		for (ntsc = 0; ntsc < 2; ntsc++) {
			double ratio = ntsc ? 2.0 : 3546895.0 / 1789772.5;
			sound_set_ntsc(ntsc);
			for (n = 1; n <= 128; n++)
				for (t = (unsigned) (62 * n); t * ratio / n < 65535.4; t += 7 + (unsigned) n) {
					double exact = t * ratio / n;
					/* within 1e-4 of a half either neighbour: the PAL ratio's 16.16 products truncate,
					   under 5e-5 of a period (MEASURED: 1,946 ticks over 3 windows, 1285.500004,
					   gives 1285) */
					if (fabs(exact - floor(exact) - 0.5) < 1e-4)
						continue;
					if ((unsigned) lround(exact) != sound_beat_period(t, (unsigned short) n)) {
						printf("divider: FAIL %s beat loop of %d windows over %u ticks: period %u, "
						       "want %ld\n", ntsc ? "NTSC" : "PAL", n, t,
						       sound_beat_period(t, (unsigned short) n), lround(exact));
						return 1;
					}
					beats++;
				}
		}
		sound_set_ntsc(0);
		printf("divider: ok (%lld cases; the periods of 1-33,069 ticks the nearest, at most %.4f off; "
		       "NTSC's 1-32,767 twice the ticks; %lld beat loops' periods the nearest on both)\n",
		       cases, worst, beats);
	}
	return 0;
}
