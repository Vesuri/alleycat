/* survey.h: refrun's --survey mode (survey.c, docs/external-surface.md). */
#ifndef ALLEYCAT_SURVEY_H
#define ALLEYCAT_SURVEY_H
#include <stdio.h>
#include "atari.h"

/* Start surveying; records before the state named split is reached are phase 0, after it 1. */
void survey_open(const char *split);
void survey_split(unsigned long frame);
void survey_insn(UWORD pc, UBYTE op);
void survey_irq(int kind, UWORD pc);
void survey_hw(int write, UWORD addr, UBYTE value);
void survey_codewrite(UWORD addr, UBYTE old, UBYTE value);
void survey_dl(UWORD at, UBYTE ir, UWORD operand);
void survey_frame(unsigned long frame);
void survey_close(FILE *f);
#endif
