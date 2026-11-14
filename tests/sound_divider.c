/* The dividers (make test-sound, docs/runtime.md "The sound"): src/runtime/sound.cpp's
   soundDivider against atari800's mzpokeysnd (tests/pokey_oracle.c), every AUDCTL with every
   pair of AUDF values, all four channels: the machine ticks between a channel's events are the
   engine's divstart. From Rescue on Fractalus's tools/pokey_divider_test.c (docs/donor-changes.md):
   its cases, with the engine itself as the oracle instead of a transcription, and the model's
   own function instead of a snapshot of it. Then the Paula period of every window
   (soundPeriod) against round(ticks x 3546895 / 1789772.5): the nearest, every one.

   Last line "divider: ok (...)" or "divider: FAIL ...". */
#include <math.h>
#include <stdio.h>

void oracle_reset(const unsigned char regs[9]);
void oracle_write(int offset, int value);
int oracle_divstart(int ch);
unsigned int sound_divider(const unsigned char *regs, int c);
unsigned short sound_period(unsigned int ticks);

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
	printf("divider: ok (%lld cases; the periods of 1-33,069 ticks the nearest, at most %.4f off)\n",
	       cases, worst);
	return 0;
}
