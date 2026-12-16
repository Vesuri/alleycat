	.text
	.globl	rt_present_text_row
	.type	rt_present_text_row,@function
| One normal-width mode 6 or 7 scanline. The C caller supplies the first
| glyph row for this scanline and 20 words with colour above the glyph index.
| Each table entry is three big-endian plane words and one padding word.
| The glyph data starts one byte into each plane, so use byte stores on 68000.
rt_present_text_row:
	movem.l	d2/a2-a4,-(sp)
	movea.l	20(sp),a0		| plane 0 slot
	movea.l	24(sp),a1		| prepared characters
	movea.l	28(sp),a2		| character set plus glyph row
	lea	rt_present_text_planes,a3
	clr.b	(a0)
	clr.b	41(a0)
	clr.b	10080(a0)
	clr.b	10121(a0)
	clr.b	20160(a0)
	clr.b	20201(a0)
	moveq	#19,d2
.glyph:
	move.w	(a1)+,d0
	moveq	#0,d1
	move.b	d0,d1
	lsl.w	#3,d1
	move.b	0(a2,d1.w),d0
	lsl.w	#3,d0
	lea	0(a3,d0.w),a4
	move.b	(a4)+,1(a0)
	move.b	(a4)+,2(a0)
	move.b	(a4)+,10081(a0)
	move.b	(a4)+,10082(a0)
	move.b	(a4)+,20161(a0)
	move.b	(a4),20162(a0)
	addq.l	#2,a0
	dbra	d2,.glyph
	movem.l	(sp)+,d2/a2-a4
	rts
	.size	rt_present_text_row,.-rt_present_text_row
