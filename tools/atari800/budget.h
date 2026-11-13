/* budget.h: refrun's --budget mode (budget.c, docs/source-inventory.md "CPU budget"). */
#ifndef ALLEYCAT_BUDGET_H
#define ALLEYCAT_BUDGET_H
#include <stdio.h>
#include "atari.h"

/* Start accounting with the idle-code table at path; frames before the state named split is
   reached are phase 0, after it 1. Exits with a message if the table is bad. */
void budget_open(const char *path, const char *split);
/* The display ranges (annotations/display.csv: kind,first,last), for the granules stored per
   frame; optional. */
void budget_display(const char *path);
void budget_split(unsigned long frame);
void budget_insn(UWORD pc, UBYTE op);
void budget_cycles(int cycles);
void budget_irq(int kind, UWORD pc);
void budget_hw(int write, UWORD addr, UBYTE value);
void budget_frame(unsigned long frame);
void budget_close(FILE *f);
#endif
