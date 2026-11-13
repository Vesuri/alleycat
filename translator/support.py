"""Generated support code (`build/gen/support.s`): the NMOS 6502's decimal ADC and SBC, exact
for every operand, invalid BCD digits included (docs/translator-design.md T7). They follow
translator/interp.py's `decimal_add`, `decimal_add_flags` and `decimal_sub` step for step in
plain binary arithmetic, so their result depends on no 68000 BCD instruction.

Contract: in d0.b A, d6.b the operand, X the 6502 carry. Out d0.b the result, X the carry, and
the canonical homes of the other flags (T6): d3 (N in bit 7), d4 (zero when Z), G_V (not zero
when V). Kept: every register but d0, d3, d4, d6 and d7.
"""

from __future__ import annotations

from .flags import Effect

HELPERS = {
    "rt_adc_d": Effect(frozenset({"d0", "d3", "d4", "d6", "d7"}), True, True,
                       frozenset({"G_V"}), True),
    "rt_sbc_d": Effect(frozenset({"d0", "d3", "d4", "d6", "d7"}), True, True,
                       frozenset({"G_V"}), True),
}

TEXT = r"""
; rt_adc_d: decimal ADC (interp.decimal_add, decimal_add_flags)
rt_adc_d:
	movem.l	d1-d2,-(a7)
	subx.b	d7,d7			; d7 = -C, X kept
	neg.b	d7
	andi.w	#1,d7			; d7.w = C
	moveq	#0,d1
	move.b	d0,d1			; a
	moveq	#0,d2
	move.b	d6,d2			; b
	move.w	d1,d4			; Z from the binary sum
	add.w	d2,d4
	add.w	d7,d4
	move.w	d1,d3			; lo = (a & $0F) + (b & $0F) + C
	andi.w	#$0f,d3
	move.w	d2,d6
	andi.w	#$0f,d6
	add.w	d6,d3
	add.w	d7,d3
	cmpi.w	#$0a,d3
	bcs.s	.lo
	addq.w	#6,d3			; lo = ((lo + 6) & $0F) + $10
	andi.w	#$0f,d3
	addi.w	#$10,d3
.lo:
	move.w	d1,d7			; s = (a & $F0) + (b & $F0) + lo
	andi.w	#$f0,d7
	move.w	d2,d6
	andi.w	#$f0,d6
	add.w	d6,d7
	add.w	d3,d7
	move.b	d1,d6			; the signed sum: the high digits sign-extended, plus lo
	andi.b	#$f0,d6
	ext.w	d6
	andi.b	#$f0,d2
	ext.w	d2
	add.w	d2,d6
	add.w	d3,d6
	addi.w	#$80,d6			; V: outside -128..127
	cmpi.w	#$ff,d6
	shi	G_V
	move.b	d7,d3			; N: bit 7 of s
	cmpi.w	#$a0,d7
	bcs.s	.hi
	addi.w	#$60,d7
.hi:
	move.b	d7,d0
	lsr.w	#8,d7			; C: s >= $100
	movem.l	(a7)+,d1-d2
	neg.b	d7			; X = C
	rts

; rt_sbc_d: decimal SBC (interp.decimal_sub; the flags are the binary SBC's)
rt_sbc_d:
	movem.l	d1-d2/d5,-(a7)
	subx.b	d7,d7
	neg.b	d7
	andi.w	#1,d7			; d7.w = C
	moveq	#0,d1
	move.b	d0,d1			; a
	moveq	#0,d2
	move.b	d6,d2			; b
	move.b	d7,d5			; X = borrow = 1 - C
	eori.b	#1,d5
	neg.b	d5
	move.b	d1,d4
	subx.b	d2,d4			; the binary result: N, V, C
	svs	G_V
	scc	d6			; C: no borrow
	move.b	d4,d3			; N; d4 holds the result for Z
	move.w	d1,d5			; lo = (a & $0F) - (b & $0F) + C - 1
	andi.w	#$0f,d5
	move.w	d2,d0
	andi.w	#$0f,d0
	sub.w	d0,d5
	add.w	d7,d5
	subq.w	#1,d5
	bpl.s	.lo
	subq.w	#6,d5			; lo = ((lo - 6) & $0F) - $10
	andi.w	#$0f,d5
	subi.w	#$10,d5
.lo:
	andi.w	#$f0,d1			; s = (a & $F0) - (b & $F0) + lo
	andi.w	#$f0,d2
	sub.w	d2,d1
	add.w	d5,d1
	bpl.s	.hi
	subi.w	#$60,d1
.hi:
	move.b	d1,d0
	movem.l	(a7)+,d1-d2/d5
	neg.b	d6			; X = C
	rts
"""
