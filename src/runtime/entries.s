; The runtime's entry points for the translated program (docs/runtime.md): running guest code,
; the stops, the OS entries and the chip registers' entries.
;
; The contracts are the translator's (docs/translator-design.md): guest A, X and Y in d0, d1 and
; d2 (X and Y zero-extended words), S as a4 = guest + $0100 + S + 1, the guest memory as
; a6 = guest + $8000, the flags at an entry or exit canonical (C in X, N in d3 bit 7, Z as d4 = 0,
; V in G_V; D and I in G_D and G_I). A chip entry takes a write's value in d7.b, returns a read's
; in d7.b, takes an indexed or pointer access's guest address in d6.w, and keeps every register
; but d6, d7, a0 and a1; the CCR and X are not kept (translator/chips.py).

	xdef	rt_intena,rt_native_top,rt_run,rt_cpu,rt_guest,rt_stop
	xdef	rt_stop_site,rt_stop_dispatch,rt_stop_stack,rt_stop_code,rt_stop_brk,rt_stop_service
	xdef	os_siov,os_setvbv,os_xitvbv
	xdef	rt_chip_rx,rt_chip_wx,rt_ind_r8,rt_ind_w8
	xdef	rt_latch_consol
	xdef	rt_chip_latch,rt_level3,rt_level1,rt_level2,rt_os_level1,rt_os_level2,rt_irq_owed,rt_os_regs
	xdef	antic_w_chactl_t
	xdef	antic_w_chbase_t
	xdef	antic_w_dmactl_t
	xdef	antic_w_hscrol_t
	xdef	antic_w_pmbase_t
	xdef	antic_w_vscrol_t
	xdef	antic_w_wsync_t
	xdef	gtia_w_colbk_t
	xdef	gtia_w_colpf0_t
	xdef	gtia_w_colpf1_t
	xdef	gtia_w_colpf2_t
	xdef	gtia_w_colpf3_t
	xdef	gtia_w_colpm0_t
	xdef	gtia_w_colpm1_t
	xdef	gtia_w_colpm2_t
	xdef	gtia_w_colpm3_t
	xdef	gtia_w_gractl_t
	xdef	gtia_w_hposm0_t
	xdef	gtia_w_hposm1_t
	xdef	gtia_w_hposm2_t
	xdef	gtia_w_hposm3_t
	xdef	gtia_w_hposp0_t
	xdef	gtia_w_hposp1_t
	xdef	gtia_w_hposp2_t
	xdef	gtia_w_hposp3_t
	xdef	gtia_w_prior_t
	xdef	gtia_w_sizem_t
	xdef	gtia_w_sizep0_t
	xdef	gtia_w_sizep1_t
	xdef	gtia_w_sizep2_t
	xdef	gtia_w_sizep3_t
	xdef	rt_chip_wx_t
	xdef	rt_dli_eval_call,rt_main_a4,rt_dli_replay,rt_dli_run,rt_dli_code,rt_dli_table
	xref	rt_dli_state,rt_dli_cache,g_dliReplayed,g_dliEvaluated,rt_dli_encode
	xref	rt_dli_rec,rt_dli_cover,rt_dli_dirty,g_dliTabled,rt_dirty
	xdef	antic_r_nmist
	xdef	antic_r_penh
	xdef	antic_r_penv
	xdef	antic_r_vcount
	xdef	antic_w_chactl
	xdef	antic_w_chbase
	xdef	antic_w_dlisth
	xdef	antic_w_dlistl
	xdef	antic_w_dmactl
	xdef	antic_w_hscrol
	xdef	antic_w_nmien
	xdef	antic_w_nmires
	xdef	antic_w_pmbase
	xdef	antic_w_vscrol
	xdef	antic_w_wsync
	xdef	gtia_r_consol
	xdef	gtia_r_m0pf
	xdef	gtia_r_m0pl
	xdef	gtia_r_m1pf
	xdef	gtia_r_m1pl
	xdef	gtia_r_m2pf
	xdef	gtia_r_m2pl
	xdef	gtia_r_m3pf
	xdef	gtia_r_m3pl
	xdef	gtia_r_p0pf
	xdef	gtia_r_p0pl
	xdef	gtia_r_p1pf
	xdef	gtia_r_p1pl
	xdef	gtia_r_p2pf
	xdef	gtia_r_p2pl
	xdef	gtia_r_p3pf
	xdef	gtia_r_p3pl
	xdef	gtia_r_pal
	xdef	gtia_r_trig0
	xdef	gtia_r_trig1
	xdef	gtia_r_trig2
	xdef	gtia_r_trig3
	xdef	gtia_w_colbk
	xdef	gtia_w_colpf0
	xdef	gtia_w_colpf1
	xdef	gtia_w_colpf2
	xdef	gtia_w_colpf3
	xdef	gtia_w_colpm0
	xdef	gtia_w_colpm1
	xdef	gtia_w_colpm2
	xdef	gtia_w_colpm3
	xdef	gtia_w_consol
	xdef	gtia_w_gractl
	xdef	gtia_w_grafm
	xdef	gtia_w_grafp0
	xdef	gtia_w_grafp1
	xdef	gtia_w_grafp2
	xdef	gtia_w_grafp3
	xdef	gtia_w_hitclr
	xdef	gtia_w_hposm0
	xdef	gtia_w_hposm1
	xdef	gtia_w_hposm2
	xdef	gtia_w_hposm3
	xdef	gtia_w_hposp0
	xdef	gtia_w_hposp1
	xdef	gtia_w_hposp2
	xdef	gtia_w_hposp3
	xdef	gtia_w_prior
	xdef	gtia_w_sizem
	xdef	gtia_w_sizep0
	xdef	gtia_w_sizep1
	xdef	gtia_w_sizep2
	xdef	gtia_w_sizep3
	xdef	gtia_w_vdelay
	xdef	pia_r_pactl
	xdef	pia_r_pbctl
	xdef	pia_r_porta
	xdef	pia_r_portb
	xdef	pia_w_pactl
	xdef	pia_w_pbctl
	xdef	pia_w_porta
	xdef	pia_w_portb
	xdef	pokey_r_allpot
	xdef	pokey_r_irqst
	xdef	pokey_r_kbcode
	xdef	pokey_r_pot0
	xdef	pokey_r_pot1
	xdef	pokey_r_pot2
	xdef	pokey_r_pot3
	xdef	pokey_r_pot4
	xdef	pokey_r_pot5
	xdef	pokey_r_pot6
	xdef	pokey_r_pot7
	xdef	pokey_r_random
	xdef	pokey_r_serin
	xdef	pokey_r_skstat
	xdef	pokey_w_audc1
	xdef	pokey_w_audc2
	xdef	pokey_w_audc3
	xdef	pokey_w_audc4
	xdef	pokey_w_audctl
	xdef	pokey_w_audf1
	xdef	pokey_w_audf2
	xdef	pokey_w_audf3
	xdef	pokey_w_audf4
	xdef	pokey_w_irqen
	xdef	pokey_w_potgo
	xdef	pokey_w_serout
	xdef	pokey_w_skctl
	xdef	pokey_w_skrest
	xdef	pokey_w_stimer
	xdef	rt_hle_pace_alley,rt_hle_pace_room,rt_hle_pace_fishbowl
	xdef	rt_hle_wait_alley,rt_hle_wait_room,rt_hle_wait_title,rt_hle_wait_fishbowl
	xdef	rt_hle_skip_title
	xdef	g_inVbi,g_inDli,g_vbiLate
	xdef	rt_pm_store,rt_pm_store_ccr,rt_cpu_frames
	xdef	rt_keep,rt_keep_ccr
	xref	rt_keep_map,rt_keep_store,rt_alog_end,rt_alog_limit,rt_access_full
	xref	G_V,G_D,G_I
	xref	rt_os_siov,rt_os_setvbv,rt_vbi_service,rt_vbi_in,rt_vbi_out,g_vbiCount
	xref	rt_clock_vcount,rt_clock_random,rt_clock_wsync,rt_clock_vbi,rt_clock_alley
	xref	rt_clock_wait,rt_clock_spin,rt_in_consol,rt_passes
	xref	rt_alley_frame,g_pace,g_guest,g_k16,rt_poly17
	xref	rt_dli_service,rt_dli_label,rt_present_top,rt_present_dli,rt_vbi_present,rt_present_pm,rt_present_col
	xref	rt_sound_audc,g_soundVo
	xref	rt_present_dli_begin,rt_present_dli_w,rt_present_dli_wx,rt_present_cur
	xref	rt_collide_store,rt_collide_read,rt_collide_clear
	xref	rt_dli_nmien

; T13: the masked shifts write INTENA directly (user mode can).
rt_intena	equ	$dff09a

; runtime.h StopKind
STOP_RETURNED	equ	1
STOP_SITE	equ	2
STOP_DISPATCH	equ	3
STOP_STACK	equ	4
STOP_CODE	equ	5
STOP_BRK	equ	6
STOP_ENTRY	equ	7
STOP_SERVICE	equ	8
STOP_ACCESS	equ	9
STOP_QUIT	equ	10
; runtime.h StopRecord
SR_KIND		equ	0
SR_ADDR		equ	2
SR_NATIVE	equ	4
SR_NAME		equ	8
SR_REGS		equ	12

	section	.text,code

; ---- running guest code ------------------------------------------------------------------
; uint16_t rt_run(const void* label): enter guest code at label with rt_cpu's registers and
; flags. The guest code leaves only through a stop, which returns here with the stop's kind.
rt_run:
	move.l	4(a7),a0
	movem.l	d2-d7/a2-a6,-(a7)
	move.l	a7,rt_exit_sp
	lea	-16(a7),a1
	move.l	a1,rt_native_top	; the boot-to-game handoff resets a7 here (T10)
	clr.w	rt_stop+SR_KIND
	movea.l	rt_guest,a6
	adda.l	#$8000,a6
	moveq	#0,d0
	move.b	rt_cpu+0,d0		; A
	moveq	#0,d1
	move.b	rt_cpu+1,d1		; X
	moveq	#0,d2
	move.b	rt_cpu+2,d2		; Y
	moveq	#0,d7
	move.b	rt_cpu+3,d7		; S
	movea.l	rt_guest,a4
	adda.w	#$0101,a4
	adda.w	d7,a4			; guest + $0100 + S + 1
	move.b	rt_cpu+4,d7		; P
	move.b	d7,d3			; N: bit 7
	btst	#1,d7
	seq	d4			; Z: d4 = 0 when Z is set
	btst	#6,d7
	sne	G_V
	btst	#3,d7
	sne	G_D
	btst	#2,d7
	sne	G_I
	moveq	#0,d5
	suba.l	a1,a1
	suba.l	a2,a2
	suba.l	a3,a3
	suba.l	a5,a5
	moveq	#0,d6
	btst	#0,d7
	beq.s	.carry
	moveq	#$10,d6			; C into X
.carry:	move.w	d6,ccr
	moveq	#0,d6			; moveq keeps X
	moveq	#0,d7
	st	rt_vbi_on		; the VBI may run guest code from here (Scc keeps the CCR)
	jsr	(a0)
	movem.l	d0-d7/a0-a6,rt_stop+SR_REGS
	move.w	#STOP_RETURNED,rt_stop+SR_KIND
	clr.w	rt_stop+SR_ADDR
	clr.l	rt_stop+SR_NATIVE
	clr.l	rt_stop+SR_NAME
	bra.w	stop_exit

; ---- the stops -----------------------------------------------------------------------------
; The generated program's stops (T10-T14) jump here with the guest address in d7.w.
STOPSITE	macro
\1:	movem.l	d0-d7/a0-a6,rt_stop+SR_REGS
	move.w	#\2,rt_stop+SR_KIND
	bra.w	stop_guest
	endm
	STOPSITE	rt_stop_site,STOP_SITE
	STOPSITE	rt_stop_dispatch,STOP_DISPATCH
	STOPSITE	rt_stop_stack,STOP_STACK
	STOPSITE	rt_stop_code,STOP_CODE
	STOPSITE	rt_stop_brk,STOP_BRK
stop_guest:
	move.w	d7,rt_stop+SR_ADDR
	clr.l	rt_stop+SR_NATIVE
	clr.l	rt_stop+SR_NAME
	bra.w	stop_exit

; An entry whose service or chip model is not built yet: a loud stop naming it, with the 68000
; address after the call.
UNBUILT	macro
\1:	movem.l	d0-d7/a0-a6,rt_stop+SR_REGS
	lea	n\@,a0
	bra.w	stop_entry
	section	.data,data
n\@:	dc.b	"\1",0
	even
	section	.text,code
	endm

stop_entry:
	move.w	#STOP_ENTRY,rt_stop+SR_KIND
	clr.w	rt_stop+SR_ADDR
	move.l	(a7),rt_stop+SR_NATIVE
	move.l	a0,rt_stop+SR_NAME
	bra.w	stop_exit

; A chip access through an index or a pointer to an address that is no register of its
; direction: the address in a0.w, the name of the stop in a1.
stop_access:
	move.w	#STOP_ACCESS,rt_stop+SR_KIND
	move.w	a0,rt_stop+SR_ADDR
	move.l	(a7),rt_stop+SR_NATIVE
	move.l	a1,rt_stop+SR_NAME
	bra.w	stop_exit

; void rt_stop_service(const char* what): a C service's loud stop.
rt_stop_service:
	movem.l	d0-d7/a0-a6,rt_stop+SR_REGS
	move.w	#STOP_SERVICE,rt_stop+SR_KIND
	clr.w	rt_stop+SR_ADDR
	move.l	(a7),rt_stop+SR_NATIVE
	move.l	4(a7),rt_stop+SR_NAME
	bra.s	stop_exit

; A stop the VBI found (rt_level3): the interrupt returned here, in user mode, with the
; interrupted registers. rt_stop already holds the kind, the name and the interrupted PC.
stop_vbi:
	movem.l	d0-d7/a0-a6,rt_stop+SR_REGS
stop_exit:
	sf	rt_vbi_on		; first: from here a4 and a6 stop being the guest's
	tst.b	rt_in_irq
	beq.s	stop_user
; A stop inside a handler the VBI or a DLI runs (supervisor mode, level 3): back out of the
; interrupt through its own frame, into user mode at stop_user. The record is complete.
	sf	rt_in_irq
	sf	g_inVbi
	sf	g_inDli
	sf	rt_vbi_busy
	sf	rt_vbi_native
	sf	rt_vbi_nested
	movea.l	rt_irq_frame,a7
	clr.w	(a7)			; the frame's SR: user mode, no mask
	move.l	#stop_user,2(a7)
	rte
stop_user:
	movea.l	rt_exit_sp,a7
	movem.l	(a7)+,d2-d7/a2-a6
	moveq	#0,d0
	move.w	rt_stop+SR_KIND,d0
	rts

; ---- the OS entries (T8) -------------------------------------------------------------------
; An OS call arrives as the guest's JSR: the return address - 1 is on the guest stack, and a
; native jsr. The entry returns as the OS's RTS does: it pulls the two bytes and returns
; natively to the instruction after the JSR.

; SIOV ($E459): rt_os_siov serves the DCB's disk read from the ATR. Y = DSTATS, N and Z from Y;
; A and X are kept; C and V are not passed (dead after the boot's only call site, T6).
os_siov:
	movem.l	d0-d1,-(a7)
	move.w	#$4000,rt_intena	; no VBI in the C service: it may not hold a4 (T13)
	jsr	rt_os_siov
	move.w	#$c000,rt_intena
	moveq	#0,d2
	move.b	d0,d2
	movem.l	(a7)+,d0-d1
	addq.l	#2,a4
	move.b	d2,d3
	move.b	d2,d4
	rts

; SETVBV ($E45C): osSetvbv sets the vector, with the VBI masked so that it never sees half of
; one (the OS waits for the line instead). A, X, Y, N, Z and C as the ROM leaves them; V, D and
; I are kept, as its PHP and PLP keep them.
os_setvbv:
	lea	rt_os_regs,a0
	move.b	d0,(a0)+
	move.b	d1,(a0)+
	move.b	d2,(a0)+
	clr.b	(a0)
	move.w	#$4000,rt_intena
	jsr	rt_os_setvbv
	move.w	#$c000,rt_intena
	moveq	#0,d0
	move.b	rt_os_regs+0,d0
	moveq	#0,d1
	move.b	rt_os_regs+1,d1
	moveq	#0,d2
	move.b	rt_os_regs+2,d2
	addq.l	#2,a4			; the RTS
	move.b	rt_os_regs+3,d7
	move.b	d7,d3			; N
	btst	#1,d7
	seq	d4			; Z
	lsr.b	#1,d7			; C into X, last
	rts

; XITVBV ($E462): the deferred VBI's exit. The OS pulls Y, X and A and returns from the
; interrupt; the delivery restores the interrupted registers, flags and S, so this returns to
; it. Only the delivery's frame may be on a7.
os_xitvbv:
	cmpa.l	rt_vbi_sp,a7
	bne.s	.out
	rts
.out:	movem.l	d0-d7/a0-a6,rt_stop+SR_REGS
	lea	stop_text0,a0
	bra.w	stop_entry
	section	.data,data
stop_text0:	dc.b	"os_xitvbv outside the deferred VBI",0
	even
	section	.text,code

; ---- the VBI and the DLIs (T13) ---------------------------------------------------------
; The level-3 autovector while the machine is taken (Takeover.cpp).
;
; At VERTB, with guest code running (rt_vbi_on), it ends the frame's registers (presentSwap)
; and runs the OS's VBI (rt_vbi_service, VbiDelivery.cpp) and the deferred VBI it names, records
; the registers the next frame starts with (rt_present_top), presents the frame that ended
; (rt_vbi_present) and returns to the interrupted instruction. The deferred VBI runs with a4
; moved down 6 bytes, for the interrupt's frame and the NMI dispatch's A, X and Y, which are not
; written (T13). The deferred VBI and the presenter run at IPL 2, as the Atari's NMIs preempt
; the VBI: a DLI's copper interrupt runs inside them (in the presenter with the registers the
; VBI interrupted). VERTB is masked in the deferred VBI and the presenter's build; it preempts
; the presenter's conversions, and then runs the OS's VBI and the deferred VBI with the
; registers the first VBI saved, drops the frame it ends, and returns into the conversions
; (rt_vbi_nested). The OS's VBI runs at IPL 3. A VBI or a DLI that comes in one of exec's
; level-1 or level-2 handlers, which hold none of the guest's registers, is owed: its enable
; goes off, and rt_level12 turns it on again on the return to guest code.
;
; At a copper interrupt, which the presenter's copper list requests at each DLI's scanline, it
; runs the DLI handler VDSLST names (rt_dli_service) when NMIEN enables DLIs, then records the
; registers after it (rt_present_dli); before it, the frame's registers when the VBI's delivery
; has not taken them yet (rt_present_top). The handler starts as the OS's NMI dispatch leaves it
; (BIT NMIST, $9F, then JMP (VDSLST)): N set, V clear, Z from A AND $9F, I set, D and C the
; interrupted, and a4 moved down 3 bytes for the frame.
;
; Both save every register; the exception frame keeps the SR, so the interrupted X, N and Z
; come back with RTE, and they restore G_V, G_D and G_I as the RTI's P would. A stop the
; services find returns from the interrupt into stop_vbi, but only into user mode: when the
; interrupt came in a lower-level one, the stop waits for the next. A stop inside a handler
; unwinds through the interrupt's frame (stop_exit).
VB_SAVED	equ	15*4+3*2		; d0-a6 and G_V, G_D, G_I
VB_D0		equ	3*2
VB_A3		equ	3*2+11*4		; a3, a4 and a5 in the saved registers
VB_A4		equ	3*2+12*4
VB_A5		equ	3*2+13*4
rt_level3:
	btst	#6,$dff01c		; INTENAR's master enable: clear, the interrupt came after main
	bne.s	.on			; code masked it, whose write a 68040/060 can still hold (the
	rte				; request stays, taken at the unmask)
.on:	btst	#4,$dff01f		; INTREQR: COPER, a DLI
	bne.w	.coper
	btst	#5,$dff01f		; VERTB
	bne.s	.vertb
	move.w	#$0040,$dff09c		; the blitter: not enabled; drop it
	rte
.vertb:	tst.b	rt_vbi_on
	beq.s	.count
	btst	#5,(a7)			; in an interrupt: the presenter's conversions, or the OS's
	beq.s	.count
	tst.b	rt_vbi_native
	beq.w	.owe			; levels 1 and 2, exec's: owed
.count:	move.w	#$0020,$dff09c
	addq.l	#1,g_vbiCount
	tst.b	rt_vbi_on
	beq.w	.rte
	tst.b	rt_vbi_pend
	bne.w	.pend
	tst.b	rt_vbi_native		; in the presenter: a stop unwinds the first VBI's frame
	bne.s	.vnest
	move.l	a7,rt_irq_frame
.vnest:	movem.l	d0-d7/a0-a6,-(a7)
	move.b	G_V,-(a7)
	move.b	G_D,-(a7)
	move.b	G_I,-(a7)
	movea.l	a7,a2			; the guest's registers: as interrupted, or in the presenter
	tst.b	rt_vbi_native		; the ones the first VBI saved
	beq.s	.own
	movea.l	rt_vbi_regs,a2
	st	rt_vbi_nested
	addq.l	#1,g_vbiLate
	bra.s	.fold
.own:	move.l	a7,rt_vbi_regs		; for a DLI or a VBI in the presenter
.fold:	move.l	VB_A5(a2),-(a7)		; the guest clock's fold (T16): a5 into guest time
	jsr	rt_clock_vbi
	addq.l	#4,a7
	move.l	VB_A5(a2),d0
	sub.l	d0,VB_A3(a2)		; the wait's limit, counted from a5 = 0 too
	bcc.s	.a3
	clr.l	VB_A3(a2)
.a3:	clr.l	VB_A5(a2)
	lea	rt_vbi_in,a0
	move.b	VB_D0+3(a2),(a0)+	; A, X and Y
	move.b	VB_D0+7(a2),(a0)+
	move.b	VB_D0+11(a2),(a0)+
	moveq	#0,d7
	tst.b	G_D
	beq.s	.d
	bset	#3,d7
.d:	tst.b	G_I
	beq.s	.i
	bset	#2,d7
.i:	move.b	d7,(a0)
	move.l	VB_A4(a2),rt_main_a4	; the interrupted S, for the DLIs evaluated now (T17)
	move.l	a2,-(a7)
	jsr	rt_vbi_service
	movea.l	(a7)+,a2
	subq.l	#1,d0
	bmi.w	.top
	bne.w	.stop
	movea.l	rt_guest,a6
	adda.l	#$8000,a6
	movea.l	VB_A4(a2),a4
	subq.l	#6,a4
	lea	rt_vbi_out,a0
	movea.l	(a0)+,a1		; the label
	moveq	#0,d0
	move.b	(a0)+,d0
	moveq	#0,d1
	move.b	(a0)+,d1
	moveq	#0,d2
	move.b	(a0)+,d2
	move.b	(a0),d7			; P
	move.b	d7,d3			; N
	btst	#1,d7
	seq	d4			; Z
	btst	#6,d7
	sne	G_V
	btst	#3,d7
	sne	G_D
	btst	#2,d7
	sne	G_I
	moveq	#0,d5
	lea	-4(a7),a0
	move.l	a0,rt_vbi_sp		; a7 in the handler: os_xitvbv checks it
	st	g_inVbi			; Scc keeps the CCR
	st	rt_in_irq
	st	rt_vbi_busy
	sf	rt_vbi_native		; a DLI in it: the deferred VBI's registers
	move.w	#$0020,$dff09a		; VERTB waits in INTREQ until the conversions
	move.w	#$2200,sr		; a copper interrupt, a DLI, preempts the deferred VBI
	lsr.b	#1,d7			; C into X, last
	jsr	(a1)
	move.w	#$2300,sr
	sf	rt_in_irq
	sf	g_inVbi
.top:	jsr	rt_present_top		; the next frame starts with these registers
	tst.b	rt_vbi_nested		; in the presenter: back into it
	beq.s	.pres
	sf	rt_vbi_nested
	st	rt_vbi_native
	move.w	#$8020,$dff09a
	moveq	#0,d0
	bra.s	.vb
.pres:	st	rt_vbi_busy		; the presenter, which a DLI preempts, and the VBI its
	st	rt_vbi_native		; conversions (rt_vbi_present enables it)
	move.w	#$0020,$dff09a
	move.w	#$2200,sr
	jsr	rt_vbi_present
	move.w	#$2300,sr
	sf	rt_vbi_native
	sf	rt_vbi_busy
	move.w	#$8020,$dff09a
.vb:	tst.l	d0
	bne.s	.stop
.back:	move.b	(a7)+,G_I
	move.b	(a7)+,G_D
	move.b	(a7)+,G_V
	movem.l	(a7)+,d0-d7/a0-a6
	tst.b	rt_vbi_pend
	bne.s	.pend
.rte:	rte
.stop:	tst.b	rt_vbi_nested		; a stop in a VBI in the presenter: the presenter goes on,
	beq.s	.stop1			; and the first VBI stops
	sf	rt_vbi_nested
	st	rt_vbi_native
	move.w	#$8020,$dff09a
.stop1:	st	rt_vbi_pend
	bra.s	.back
.pend:	btst	#5,(a7)			; the frame's SR: S set means a lower interrupt
	bne.s	.rte
	move.l	2(a7),rt_stop+SR_NATIVE
	move.l	#stop_vbi,2(a7)
	sf	rt_vbi_pend
	sf	rt_vbi_on
	rte

; An interrupt of the OS's (levels 1 and 2, exec's) holds none of the guest's registers: the
; VBI or the DLI stays requested, its enable off, until rt_level12 returns to guest code.
.owe:	move.w	#$0020,$dff09a
	ori.w	#$0020,rt_irq_owed
	rte
.oweco:	move.w	#$0010,$dff09a
	ori.w	#$0010,rt_irq_owed
	rte

.coper:	tst.b	rt_vbi_on
	beq.s	.cop
	tst.b	rt_vbi_busy		; in the deferred VBI or the presenter: the DLI preempts them
	bne.s	.cop
	btst	#5,(a7)			; in one of the OS's interrupts: owed
	bne.s	.oweco
.cop:	move.w	#$0010,$dff09c
	tst.b	rt_vbi_on
	beq.w	.rte
	tst.b	rt_vbi_pend
	bne.w	.pend
	tst.b	rt_vbi_busy		; in the deferred VBI or the presenter: a stop unwinds the VBI's
	bne.s	.nest
	move.l	a7,rt_irq_frame
.nest:	movem.l	d0-d7/a0-a6,-(a7)
	move.b	G_V,-(a7)
	move.b	G_D,-(a7)
	move.b	G_I,-(a7)
	jsr	rt_dli_service
	subq.l	#1,d0
	bmi.w	.back
	bne.w	.stop
	jsr	rt_present_top		; the frame's registers, if the VBI's delivery has not yet
	jsr	rt_present_dli_begin	; the DLI's steps: its jumps first (present.cpp)
	movea.l	a7,a0			; the guest's registers: as interrupted, or in the presenter the
	tst.b	rt_vbi_native		; ones the VBI interrupted, with their D
	beq.s	.guest
	movea.l	rt_vbi_regs,a0
	move.b	2(a0),G_D
.guest:	movem.l	VB_D0(a0),d0-d2		; A, X and Y
	movea.l	rt_guest,a6
	adda.l	#$8000,a6
	movea.l	VB_A4(a0),a4
	subq.l	#3,a4
	movea.l	rt_dli_label,a1
	moveq	#-$61,d3		; N: NMIST $9F
	move.b	d0,d4
	andi.b	#$9f,d4			; Z: A AND NMIST
	sf	G_V
	st	G_I
	moveq	#0,d5
	move.b	rt_in_irq,rt_dli_irq	; the deferred VBI's state, for after the handler
	move.b	g_inVbi,rt_dli_vbi
	st	g_inDli
	sf	g_inVbi
	st	rt_in_irq
	move.b	VB_SAVED+1(a0),d7	; the interrupted SR's X: C
	andi.b	#$10,d7
	move.w	d7,ccr
	move.l	a5,rt_dli_a5		; the handler's count starts here (its timed writes)
	jsr	(a1)
	sf	g_inDli
	move.b	rt_dli_irq,rt_in_irq	; back in the deferred VBI, or out of the handlers
	move.b	rt_dli_vbi,g_inVbi
	jsr	rt_present_dli
	bra.w	.back

;; rt_dli_eval_call(label, s, log): a DLI's handler run outside any interrupt, as its band
; generator (dlieval.cpp, docs/translator-design.md T17), C-callable; returns the log's end. The
; handler starts with constants: A, X and Y 0, N set, V clear, Z from A AND $9F, I set, D clear,
; C clear, a4 the guest's S given, a5 and rt_dli_a5 0 for its timed writes' count, and a2 the
; log a cacheable handler's code writes (T17 point 5). G_V, G_D, G_I, g_inVbi and g_inDli are
; kept for the caller.
rt_dli_eval_call:
	movem.l	d2-d7/a2-a6,-(a7)
	movea.l	48(a7),a1		; the label (after the return and 11 registers)
	movea.l	52(a7),a4		; the guest's S
	movea.l	56(a7),a2		; the log
	move.b	G_V,-(a7)
	move.b	G_D,-(a7)
	move.b	G_I,-(a7)
	move.b	g_inVbi,-(a7)
	move.b	g_inDli,-(a7)
	move.l	rt_dli_a5,-(a7)
	movea.l	rt_guest,a6
	adda.l	#$8000,a6
	moveq	#0,d0
	moveq	#0,d1
	moveq	#0,d2
	moveq	#-$61,d3		; N: NMIST $9F
	moveq	#0,d4			; Z: A AND $9F, 0
	moveq	#0,d5
	sf	G_V
	sf	G_D
	st	G_I
	sf	g_inVbi
	st	g_inDli
	suba.l	a5,a5
	clr.l	rt_dli_a5
	move.w	#0,ccr			; X, C clear
	jsr	(a1)
	move.l	a2,d0			; the log's end
	move.l	(a7)+,rt_dli_a5
	move.b	(a7)+,g_inDli
	move.b	(a7)+,g_inVbi
	move.b	(a7)+,G_I
	move.b	(a7)+,G_D
	move.b	(a7)+,G_V
	movem.l	(a7)+,d2-d7/a2-a6
	rts

; The level-1 and level-2 autovectors while the machine is taken (Takeover.cpp): exec's handler,
; entered as from the interrupt, returns here; on the way back to guest code (user mode) the VBI
; and the DLI that came meanwhile (rt_irq_owed) are enabled again, with the CPU's mask up to the
; RTE, so that they come at the guest's next instruction with its registers.
; The frame for exec's RTE is the CPU's: on a 68010 or later (rt_cpu_frames) a format word
; under the PC, format 0 with the vector's offset, as an interrupt's own.
rt_level1:
	tst.b	rt_cpu_frames
	beq.s	.f
	move.w	#$0064,-(a7)
.f:	pea	rt_level12(pc)
	move.w	sr,-(a7)
	move.l	rt_os_level1,-(a7)
	rts
rt_level2:
	tst.b	rt_cpu_frames
	beq.s	.f
	move.w	#$0068,-(a7)
.f:	pea	rt_level12(pc)
	move.w	sr,-(a7)
	move.l	rt_os_level2,-(a7)
	rts
rt_level12:
	ori.w	#$0700,sr		; before the test: a VBI between them would be owed and lost
	tst.w	rt_irq_owed
	beq.s	.rte
	btst	#5,(a7)			; back to an interrupt: it returns through here or rt_level3
	bne.s	.rte
	move.w	d0,-(a7)
	move.w	rt_irq_owed,d0
	clr.w	rt_irq_owed
	ori.w	#$8000,d0
	move.w	d0,$dff09a
	move.w	(a7)+,d0
.rte:	rte

; ---- the chip registers (T8) ---------------------------------------------------------------
; Indexed and pointer accesses: d6.w is the guest address. The page's descriptor gives the
; register mask and the chip's entry table, in translator/chips.py's register order.
rt_chip_wx:
	move.w	d6,a0
	subi.w	#$d000,d6
	cmpi.w	#$0800,d6
	bcc.s	.none
	lsr.w	#5,d6
	andi.w	#$38,d6
	lea	chip_w_pages,a1
	adda.w	d6,a1
	move.w	a0,d6
	and.w	(a1),d6
	movea.l	4(a1),a1
	cmpa.w	#0,a1
	beq.s	.none
	add.w	d6,d6
	add.w	d6,d6
	movea.l	(a1,d6.w),a1
	jmp	(a1)
.none:	lea	stop_text1,a1
	bra.w	stop_access
	section	.data,data
stop_text1:	dc.b	"rt_chip_wx: no chip register",0
	even
	section	.text,code

rt_chip_rx:
	move.w	d6,a0
	subi.w	#$d000,d6
	cmpi.w	#$0800,d6
	bcc.s	.none
	lsr.w	#5,d6
	andi.w	#$38,d6
	lea	chip_r_pages,a1
	adda.w	d6,a1
	move.w	a0,d6
	and.w	(a1),d6
	movea.l	4(a1),a1
	cmpa.w	#0,a1
	beq.s	.none
	add.w	d6,d6
	add.w	d6,d6
	movea.l	(a1,d6.w),a1
	jmp	(a1)
.none:	lea	stop_text2,a1
	bra.w	stop_access
	section	.data,data
stop_text2:	dc.b	"rt_chip_rx: no chip register",0
	even
	section	.text,code

chip_none_w:				; from rt_chip_wx: a0.w is the address
	lea	stop_text3,a1
	bra.w	stop_access
	section	.data,data
stop_text3:	dc.b	"a write to a chip register that is read-only",0
	even
	section	.text,code

chip_none_r:				; from rt_chip_rx: a0.w is the address
	lea	stop_text4,a1
	bra.w	stop_access
	section	.data,data
stop_text4:	dc.b	"a read of a chip register that is write-only",0
	even
	section	.text,code

; (zp),Y at $C000 and above (T8): the chip page goes to its register; ROM data is the OS
; character set only (O9), which the cold start put in guest memory at $E000-$E3FF; any other
; ROM address stops.
rt_ind_r8:
	cmpi.w	#$d000,d6
	bcs.s	.rom
	cmpi.w	#$d800,d6
	bcs.w	rt_chip_rx
	cmpi.w	#$e000,d6
	bcs.s	.rom
	cmpi.w	#$e400,d6
	bcc.s	.rom
	eori.w	#$8000,d6
	move.b	(0,a6,d6.w),d7
	rts
.rom:	move.w	d6,a0
	lea	stop_text5,a1
	bra.w	stop_access
	section	.data,data
stop_text5:	dc.b	"rt_ind_r8: a ROM read",0
	even
	section	.text,code

; A store at $C000 and above: the chip page goes to its register; a store into ROM stops.
; In a DLI, a chip store through a pointer stops: the presenter does not place it.
rt_ind_w8:
	cmpi.w	#$d000,d6
	bcs.s	.rom
	cmpi.w	#$d800,d6
	bcc.s	.rom
	tst.b	g_inDli
	beq.w	rt_chip_wx
	move.w	d6,a0
	lea	stop_text7,a1
	bra.w	stop_access
.rom:	move.w	d6,a0
	lea	stop_text6,a1
	bra.w	stop_access
	section	.data,data
stop_text6:	dc.b	"rt_ind_w8: a store into ROM",0
stop_text7:	dc.b	"rt_ind_w8: a chip store through a pointer in a DLI",0
	even
	section	.text,code

; The registers the game writes that only hold a value: the write latches it in rt_chip_latch
; (GTIA $00-$1F, POKEY $20-$2F, PIA $30-$33, ANTIC $40-$4F, as chips.cpp), where the models that
; give it effect will read it: the presenter (display, colours, players and missiles), the sound
; and the serial and keyboard model (docs/open-work.md). tools/runtime_entries_check.py holds
; each index against the register's address in translator/chips.py.
LATCH	macro
\1:	move.b	d7,rt_chip_latch+\2
	rts
	endm
; AUDC latches; main code's write into or out of volume-only (bit 4 of the new value or of the
; latch) also goes to the sound's record (rt_sound_audc, O16) with a5, the block's end, as
; PMLATCH's: the latch and the record with the VBI masked, which takes the latch for the frame.
; A handler's write latches and sets g_soundVo, which sends the frame to the sound's check (a
; handler's volume-only is a loud stop).
AUDCLATCH	macro
\1:	btst	#4,d7
	bne.s	.rec\@
	btst	#4,rt_chip_latch+\2
	bne.s	.rec\@
	move.b	d7,rt_chip_latch+\2
	rts
.rec\@:	tst.b	g_inVbi
	bne.s	.int\@
	tst.b	g_inDli
	bne.s	.int\@
	movem.l	d0-d1,-(a7)
	moveq	#0,d0
	move.b	d7,d0
	ori.w	#\2<<8,d0
	move.l	d0,-(a7)
	move.l	a5,-(a7)
	move.w	#$4000,rt_intena
	move.b	d7,rt_chip_latch+\2
	jsr	rt_sound_audc
	move.w	#$c000,rt_intena
	addq.l	#8,a7
	movem.l	(a7)+,d0-d1
	rts
.int\@:	move.b	d7,rt_chip_latch+\2
	st	g_soundVo
	rts
	endm
; HPOS and SIZE latch, and rt_present_pm records the write for the frame being collected, with
; the guest time's line in main code (a5: the block's end) or the DLI whose handler runs
; (present.cpp, presentPmWrite); the VBI is masked in main code, as the VBI swaps the frames.
PMLATCH	macro
\1:	move.b	d7,rt_chip_latch+\2
	movem.l	d0-d1,-(a7)
	moveq	#0,d0
	move.b	d7,d0
	ori.w	#\2<<8,d0
	move.l	d0,-(a7)
	move.l	a5,-(a7)
	move.b	g_inVbi,d0
	or.b	g_inDli,d0
	bne.s	.int\@
	move.w	#$4000,rt_intena
	jsr	rt_present_pm
	move.w	#$c000,rt_intena
	bra.s	.done\@
.int\@:	jsr	rt_present_pm
.done\@:	addq.l	#8,a7
	movem.l	(a7)+,d0-d1
	rts
	endm
; A colour latch, and in main code rt_present_col records a change of it for the frame being
; collected, at the guest time's line (present.cpp, presentColWrite): the VBI is masked from
; before the compare to after the call (the VBI swaps the frames, and its own writes change the
; latch), so that the latch and the record are one step for it. A write of the value latched
; records nothing; the interrupts' writes only latch.
COLLATCH	macro
\1:	tst.b	g_inVbi
	bne.s	.int\@
	tst.b	g_inDli
	bne.s	.int\@
	move.w	#$4000,rt_intena
	cmp.b	rt_chip_latch+\2,d7
	beq.s	.same\@
	move.b	d7,rt_chip_latch+\2
	movem.l	d0-d1,-(a7)
	moveq	#0,d0
	move.b	d7,d0
	ori.w	#\2<<8,d0
	move.l	d0,-(a7)
	move.l	a5,-(a7)
	jsr	rt_present_col
	addq.l	#8,a7
	movem.l	(a7)+,d0-d1
.same\@:	move.w	#$c000,rt_intena
	rts
.int\@:	move.b	d7,rt_chip_latch+\2
	rts
	endm
	PMLATCH	gtia_w_hposp0,$00
	PMLATCH	gtia_w_hposp1,$01
	PMLATCH	gtia_w_hposp2,$02
	PMLATCH	gtia_w_hposp3,$03
	PMLATCH	gtia_w_hposm0,$04
	PMLATCH	gtia_w_hposm1,$05
	PMLATCH	gtia_w_hposm2,$06
	PMLATCH	gtia_w_hposm3,$07
	PMLATCH	gtia_w_sizep0,$08
	PMLATCH	gtia_w_sizep1,$09
	PMLATCH	gtia_w_sizep2,$0a
	PMLATCH	gtia_w_sizep3,$0b
	PMLATCH	gtia_w_sizem,$0c
	COLLATCH	gtia_w_colpm0,$12
	COLLATCH	gtia_w_colpm1,$13
	COLLATCH	gtia_w_colpm2,$14
	COLLATCH	gtia_w_colpm3,$15
	COLLATCH	gtia_w_colpf0,$16
	COLLATCH	gtia_w_colpf1,$17
	COLLATCH	gtia_w_colpf2,$18
	COLLATCH	gtia_w_colpf3,$19
	COLLATCH	gtia_w_colbk,$1a
	LATCH	gtia_w_prior,$1b
	LATCH	gtia_w_gractl,$1d
	LATCH	gtia_w_consol,$1f
	LATCH	pokey_w_audf1,$20
	AUDCLATCH	pokey_w_audc1,$21
	LATCH	pokey_w_audf2,$22
	AUDCLATCH	pokey_w_audc2,$23
	LATCH	pokey_w_audf3,$24
	AUDCLATCH	pokey_w_audc3,$25
	LATCH	pokey_w_audf4,$26
	AUDCLATCH	pokey_w_audc4,$27
	LATCH	pokey_w_audctl,$28
	LATCH	pokey_w_potgo,$2b
	LATCH	pokey_w_irqen,$2e
	LATCH	pokey_w_skctl,$2f
	LATCH	antic_w_dmactl,$40
	LATCH	antic_w_chactl,$41
	LATCH	antic_w_dlistl,$42
	LATCH	antic_w_dlisth,$43
	LATCH	antic_w_hscrol,$44
	LATCH	antic_w_vscrol,$45
	LATCH	antic_w_pmbase,$47
	LATCH	antic_w_chbase,$49
	LATCH	antic_w_nmires,$4f

; A DLI's writes the presenter places (translator/chips.py DLI_TIMED, T16): the timed entry
; latches as the untimed one (HPOS and SIZE without rt_present_pm: the step carries them) and
; records the write at the handler's count, a5 - d6.w against a5 at its start (rt_dli_a5), the
; end of its 4 cycles (present.cpp, rt_present_dli_w). WSYNC's only records: the presenter
; halts the handler to cycle 106 (presentTimeDli).
TLATCH	macro		; \1 the untimed entry, \2 the latch index
\1_t:	move.b	d7,rt_chip_latch+\2
	movem.l	d0-d1,-(a7)
	move.l	#4<<16|\2<<8,d0
	bra.w	dli_record
	endm
	TLATCH	gtia_w_hposp0,$00
	TLATCH	gtia_w_hposp1,$01
	TLATCH	gtia_w_hposp2,$02
	TLATCH	gtia_w_hposp3,$03
	TLATCH	gtia_w_hposm0,$04
	TLATCH	gtia_w_hposm1,$05
	TLATCH	gtia_w_hposm2,$06
	TLATCH	gtia_w_hposm3,$07
	TLATCH	gtia_w_sizep0,$08
	TLATCH	gtia_w_sizep1,$09
	TLATCH	gtia_w_sizep2,$0a
	TLATCH	gtia_w_sizep3,$0b
	TLATCH	gtia_w_sizem,$0c
	TLATCH	gtia_w_colpm0,$12
	TLATCH	gtia_w_colpm1,$13
	TLATCH	gtia_w_colpm2,$14
	TLATCH	gtia_w_colpm3,$15
	TLATCH	gtia_w_colpf0,$16
	TLATCH	gtia_w_colpf1,$17
	TLATCH	gtia_w_colpf2,$18
	TLATCH	gtia_w_colpf3,$19
	TLATCH	gtia_w_colbk,$1a
	TLATCH	gtia_w_prior,$1b
	TLATCH	gtia_w_gractl,$1d
	TLATCH	antic_w_dmactl,$40
	TLATCH	antic_w_chactl,$41
	TLATCH	antic_w_hscrol,$44
	TLATCH	antic_w_vscrol,$45
	TLATCH	antic_w_pmbase,$47
	TLATCH	antic_w_chbase,$49
antic_w_wsync_t:
	movem.l	d0-d1,-(a7)
	move.l	#4<<16|$4a<<8,d0
; The collecting frame's input (present.cpp's PresentInput, rt_present_cur), at the offsets
; present.cpp checks.
PI_REGS		equ	$50
PI_STEP		equ	$160
PI_NSTEPS	equ	$1960
PI_AT		equ	$1962
PI_DLIS		equ	$1964
PI_NNOTED	equ	$1c6a
PI_NOTEDOVER	equ	$1c6b
PI_NOTED	equ	$1c6c
PI_NOTEDMAX	equ	255
PI_DLI		equ	$a0		; PresentDli: first.w, n.w, x0.b, notedFirst.b
PI_DLI_ID	equ	$2480		; timing.l, record.l per DLI
PI_KEPTDLIS	equ	$2580
PI_TABLO	equ	$2581
PI_TABHI	equ	$2582
PI_TABBASE	equ	$2583
PI_TABSTALE	equ	$2584
PI_TOPTAKEN	equ	$1965
PI_SHOWN	equ	$1969
PI_X0		equ	32		; kPresentDliX0
PI_MAXDLI	equ	32
PI_STEPS	equ	1536
;; dli_record: as present.cpp's rt_present_dli_w. The write's end is a5 - rt_dli_a5 - d6.w; it
; starts `cycles` before (at 0 if that is earlier); a gap since the running DLI's last step
; becomes runs of at most 255 cycles, then the write's step (WSYNC's for index $4A), and the
; register the jumps compare with. Appended here while the steps have room for the longest gap
; (PI_WORST: 257 runs and the step); nearer their end rt_present_dli_w appends and marks the
; overflow.
PI_WORST	equ	258
dli_record:				; d0 the cycles << 16 | the index << 8, d7.b the value; d0-d1 saved
	move.b	d7,d0			; d0: 0, cycles, index, value
	movem.l	d2/a0-a1,-(a7)
	movea.l	rt_present_cur,a0
	cmpi.b	#PI_MAXDLI,PI_DLIS(a0)
	bhs.w	.out
	moveq	#0,d2
	move.w	PI_NSTEPS(a0),d2
	cmp.w	#PI_STEPS-PI_WORST,d2
	bhi.w	.slow
	lea	PI_STEP(a0),a1
	add.w	d2,d2
	add.w	d2,d2
	adda.l	d2,a1			; the next step
	move.l	a5,d1
	sub.l	rt_dli_a5,d1
	sub.w	d6,d1			; less d6.w, as a long
	bcc.s	.end
	sub.l	#$10000,d1
.end:	swap	d0			; d0: index, value, 0, cycles
	sub.w	d0,d1			; at: the end less the cycles, as a long, 0 if below
	bcc.s	.at
	sub.l	#$10000,d1
	bcc.s	.at
	moveq	#0,d1
.at:	move.w	d1,d2
	sub.w	PI_AT(a0),d2
	bls.s	.step			; no gap
	move.w	d1,PI_AT(a0)
.gap:	cmp.w	#255,d2
	bls.s	.last
	move.l	#255,(a1)+		; kStepRun, 255 cycles
	sub.w	#255,d2
	bra.s	.gap
.last:	and.l	#$ff,d2
	move.l	d2,(a1)+
.step:	add.w	d0,PI_AT(a0)
	move.l	d0,d2
	swap	d2
	lsl.l	#8,d2			; cycles, index, value, 0
	move.b	d0,d2			; cycles, index, value, cycles
	and.l	#$00ffffff,d2
	swap	d0
	lsr.w	#8,d0			; the index (the entry restores d0)
	cmp.b	#$4a,d0
	beq.s	.wsync
	or.l	#2<<24,d2		; kStepWrite
	move.b	d7,PI_REGS(a0,d0.w)
	cmp.b	#12,d0			; the steps the collision model reads: HPOS, SIZE,
	bls.s	.note			; DMACTL, GRACTL and PMBASE (present.cpp, noted)
	cmp.b	#$1d,d0
	beq.s	.note
	cmp.b	#$40,d0
	beq.s	.note
	cmp.b	#$47,d0
	beq.s	.note
	bra.s	.put
.note:	bset	#7,d0
	bra.s	.put
.wsync:	or.l	#3<<24,d2		; kStepWsync
.put:	move.l	d2,(a1)+
	move.l	a1,d2
	sub.l	a0,d2
	sub.w	#PI_STEP,d2
	lsr.w	#2,d2
	move.w	d2,PI_NSTEPS(a0)
	tst.b	d0
	bpl.s	.out
	subq.w	#1,d2			; the step's index
	moveq	#0,d1
	move.b	PI_NNOTED(a0),d1
	cmp.b	#PI_NOTEDMAX,d1
	bhs.s	.full
	addq.b	#1,PI_NNOTED(a0)
	add.w	d1,d1
	lea	PI_NOTED(a0),a1
	move.w	d2,(a1,d1.w)
	bra.s	.out
.full:	move.b	#1,PI_NOTEDOVER(a0)
.out:	movem.l	(a7)+,d2/a0-a1
	movem.l	(a7)+,d0-d1
	rts
.slow:	move.l	d0,-(a7)
	move.l	a5,d1
	sub.l	rt_dli_a5,d1
	moveq	#0,d2
	move.w	d6,d2
	sub.l	d2,d1
	move.l	d1,-(a7)
	jsr	rt_present_dli_w
	addq.l	#8,a7
	bra.s	.out
;; rt_dli_replay(e, c): a cached DLI replayed into input c, C-callable (dlieval.cpp's CacheEntry
; at the offsets it checks; docs/translator-design.md T17 point 5). d0 1 when every read of e
; finds its byte and its steps fit: then its steps appended, the registers its writes leave into
; the latch and c's registers, its noted steps noted (to PI_NOTEDMAX, then the overflow), c's
; cycles at its end, and its stores made. Else d0 0 and nothing changed.
CE_NREADS	equ	4
CE_NNOTED	equ	8
CE_RP		equ	12
CE_RV		equ	140
CE_NOTED	equ	500
CE_CODE		equ	548+4		; the code's entry, after its miss (dlicode.h)
CE_TIMING	equ	2178
CE_RECORD	equ	2182
; The replay itself, expanded in rt_dli_replay and in rt_dli_run's loop: REPLAY E,MISS with the
; entry in address register E, a0 rt_chip_latch, a1 the input, d2 its steps (PI_NSTEPS), and
; d1.b nonzero if the record already occupies its slots in this buffer. The
; entry's code (dlicode.h) compares the reads and the room: on a miss REPLAY branches to MISS
; with nothing changed. Else the code has appended the steps, written the registers, set the
; cycles and made the stores. It appends the noted steps or returns positive for overflow, which
; appends only the noted steps that fit here. d0, d1 and a2 changed;
; d2 (the first appended step's index), d3, a0 and a3 kept.
REPLAY	macro
	jsr	CE_CODE(\1)
	beq.w	\2
	bmi.s	.done\@
	move.l	a3,-(a7)
	moveq	#0,d1
	move.b	CE_NNOTED(\1),d1
	beq.s	.restore\@
	lea	CE_NOTED(\1),a3
	moveq	#0,d0
	move.b	PI_NNOTED(a1),d0
	lea	PI_NOTED(a1),a2
	adda.w	d0,a2
	adda.w	d0,a2
	add.w	d1,d0			; the count after (at most 255 + 48)
	cmp.w	#PI_NOTEDMAX,d0
	bhi.s	.over\@
	move.b	d0,PI_NNOTED(a1)
.copy\@:	subq.w	#1,d1
.n\@:	moveq	#0,d0
	move.b	(a3)+,d0
	add.w	d2,d0
	move.w	d0,(a2)+
	dbra	d1,.n\@
	bra.s	.restore\@
.over\@:	move.b	#1,PI_NOTEDOVER(a1)	; the list full, the rest over
	move.b	#PI_NOTEDMAX,PI_NNOTED(a1)
	sub.w	#PI_NOTEDMAX,d0
	sub.w	d0,d1			; the noted steps that fit
	bne.s	.copy\@
.restore\@:	movea.l	(a7)+,a3
	moveq	#0,d1			; overflow uses the normal descriptor update
.done\@:
	endm
rt_dli_replay:
	movem.l	d2-d3/a2-a4,-(a7)
	movea.l	24(a7),a4		; e (after the return and 5 registers)
	movea.l	28(a7),a1		; c
	lea	rt_chip_latch,a0
	move.w	PI_NSTEPS(a1),d2
	moveq	#0,d1
	REPLAY	a4,.miss
	moveq	#1,d0
	movem.l	(a7)+,d2-d3/a2-a4
	rts
.miss:	moveq	#0,d0
	movem.l	(a7)+,d2-d3/a2-a4
	rts
;; rt_dli_code: an entry's code before it is written, as the code (dlicode.h): dliCodeLater's jump
; here with a2 the entry. Its reads compared from the entry's own: a miss returns d0 0, Z set;
; at a hit dlieval.cpp's rt_dli_encode writes the entry's code, which then runs, from its reads.
rt_dli_code:
	movem.l	d1/a3-a5,-(a7)
	moveq	#0,d1
	move.b	CE_NREADS(a2),d1
	beq.s	.hit
	lea	CE_RP(a2),a3
	lea	CE_RV(a2),a4
	subq.w	#1,d1
.read:	movea.l	(a3)+,a5
	cmpm.b	(a5)+,(a4)+
	dbne	d1,.read
	beq.s	.hit
	movem.l	(a7)+,d1/a3-a5
	moveq	#0,d0
	rts
.hit:	movem.l	(a7)+,d1/a3-a5
	movem.l	d1/a0-a2,-(a7)		; rt_dli_encode's: d0-d1/a0-a1 its own, a2 the entry
	move.l	a2,-(a7)
	jsr	rt_dli_encode
	addq.l	#4,a7
	movem.l	(a7)+,d1/a0-a2
	jmp	CE_CODE(a2)

;; rt_dli_run(line, cycle): the frame's next DLIs before an access at `cycle` of scanline `line`,
; while each replays from the cache: dlieval.cpp's dliEvalTo for a DLI that its loop would replay,
; without its calls (docs/runtime.md, "The cache"). A DLI with NMIEN's DLIs off is passed. It
; returns at the first DLI not due, or one that needs dliEvalTo: VDSLST not the handler the frame
; found (or none evaluable), the frame's top not taken, a handler not cacheable, the input's DLIs
; full, a jump register (present.cpp's kJumpRegs) that differs from the input's, an entry of
; another handler, a read that differs, or steps that do not fit. Such a DLI is left as it was,
; but at a miss of its replay for its PresentDli begun (its first step, x0 and no steps), the
; input's cycles 0 and the display shown, which presentDliBegin then makes again. A DLI
; replayed: presentDliBegin's entry, the replay (REPLAY: the entry's code), rt_present_dli's
; count; at its return PI_DLIS, the display shown, g_dliReplayed and g_dliEvaluated by the DLIs
; replayed. a0 holds rt_chip_latch throughout (REPLAY's).
; dlieval.cpp's rt_dli_state at the offsets it checks (DR_*); its rt_dli_cache by CE_SIZE.
DR_NEXT		equ	0
DR_N		equ	1
DR_HANDLER	equ	2
DR_LABEL	equ	4
DR_BOUND	equ	8
DR_LINE		equ	10
CE_SIZE		equ	2186
rt_dli_run:
	movem.l	d2-d7/a2-a6,-(a7)
	movem.l	48(a7),d6-d7		; line, cycle (after the return and 11 registers)
	lea	rt_dli_state,a5
	lea	rt_chip_latch,a0
	movea.l	rt_present_cur,a1
	moveq	#0,d4
	move.b	DR_NEXT(a5),d4
	moveq	#0,d5			; the invariants not yet checked
	move.w	d4,d0
	mulu	#CE_SIZE,d0
	lea	rt_dli_cache,a6
	adda.l	d0,a6			; the next DLI's entry
	moveq	#0,d3
	move.b	PI_DLIS(a1),d3
	move.w	d3,d0
	add.w	d0,d0
	add.w	d0,d0
	add.w	d0,d0
	lea	PI_DLI_ID(a1),a3
	adda.w	d0,a3			; dlis * 8
	sub.w	d3,d0
	sub.w	d3,d0
	lea	PI_DLI(a1),a4
	adda.w	d0,a4			; dlis * 6, the input's next PresentDli
	; d6.b the last line due: the access's, or the one before when the access is before the
	; DLI's start (at most 255: a DLI's line is a byte)
	moveq	#PI_X0,d0
	cmp.l	d0,d7
	bge.s	.lastdue
	subq.l	#1,d6
.lastdue:	tst.l	d6
	bmi.w	.out
	cmp.l	#255,d6
	bls.s	.byline
	st	d6
.byline:	move.w	DR_HANDLER(a5),d7
	rol.w	#8,d7			; the handler as VDSLST reads as a word: its low byte first
.loop:	cmp.b	DR_N(a5),d4
	bhs.w	.out
	cmp.b	DR_LINE(a5,d4.w),d6
	bcs.w	.out			; its line after the last due
	tst.b	$4e(a0)
	bpl.w	.next			; NMIEN: no DLI
	tst.l	d5
	beq.w	.check
.ready:
	movea.l	rt_guest,a2		; VDSLST (a replay's store may reach it)
	move.w	$200(a2),d0
	cmp.w	d7,d0
	bne.w	.out
	cmp.b	#PI_MAXDLI,d3
	bhs.w	.out
	cmp.l	(a6),d5			; the entry's handler
	bne.w	.out
	; presentDliBegin: the DLI's first step and x0 (the rest of it at .miss, and the display
	; shown at .out)
	move.w	PI_NSTEPS(a1),d2
	cmp.b	PI_KEPTDLIS(a1),d3	; a descriptor left by this buffer's last use
	bhs.w	.record
	cmp.w	(a4),d2			; earlier appends end here
	bne.w	.record
	move.b	PI_NNOTED(a1),d0
	cmp.b	5(a4),d0
	bne.w	.record
	move.l	CE_RECORD(a6),d0
	beq.w	.record
	cmp.l	4(a3),d0
	bne.w	.record
	st	d1			; the same record in the same step and index slots
.replay:
	REPLAY	a6,.miss		; a miss: dliEvalTo runs it
	; rt_present_dli: the DLI's steps counted, one more DLI (PI_DLIS and the counters at .out)
	move.w	PI_NSTEPS(a1),d0
	sub.w	d2,d0
	tst.b	d1
	bne.s	.kept
	move.w	d0,2(a4)
	move.l	CE_TIMING(a6),(a3)
	move.l	CE_RECORD(a6),4(a3)
.kept:	addq.l	#8,a3
	addq.b	#1,d3
	addq.l	#6,a4
.next:	addq.b	#1,d4
	lea	CE_SIZE(a6),a6
	bra.w	.loop
.check:
	; what no replay changes, checked at the first due DLI: the bound, the top, the jump registers
	; as presentDliBegin compares them ($12-$1D, DMACTL-CHACTL, HSCROL-VSCROL, PMBASE, CHBASE),
	; which a replay's writes leave equal (each goes to the latch and the input's registers), and
	; the label
	tst.w	DR_BOUND(a5)
	beq.w	.out
	tst.b	PI_TOPTAKEN(a1)
	beq.w	.out
	move.l	$12(a0),d0
	cmp.l	PI_REGS+$12(a1),d0
	bne.w	.out
	move.l	$16(a0),d0
	cmp.l	PI_REGS+$16(a1),d0
	bne.w	.out
	move.l	$1a(a0),d0
	cmp.l	PI_REGS+$1a(a1),d0
	bne.w	.out
	move.w	$40(a0),d0
	cmp.w	PI_REGS+$40(a1),d0
	bne.w	.out
	move.w	$44(a0),d0
	cmp.w	PI_REGS+$44(a1),d0
	bne.w	.out
	move.b	$47(a0),d0
	cmp.b	PI_REGS+$47(a1),d0
	bne.w	.out
	move.b	$49(a0),d0
	cmp.b	PI_REGS+$49(a1),d0
	bne.w	.out
	move.l	DR_LABEL(a5),d5
	beq.w	.out
	bra.w	.ready
.record:
	moveq	#0,d1
	move.w	d2,(a4)
	move.b	#PI_X0,4(a4)
	move.b	PI_NNOTED(a1),5(a4)
	bra.w	.replay
.miss:	clr.w	2(a4)			; presentDliBegin's: no steps, the input's cycles 0, the
	clr.w	PI_AT(a1)		; display shown
	move.b	#1,PI_SHOWN(a1)
.out:	move.b	d4,DR_NEXT(a5)
	moveq	#0,d0
	move.b	d3,d0
	sub.b	PI_DLIS(a1),d0		; the DLIs replayed
	beq.s	.ret
	move.b	d3,PI_DLIS(a1)
	move.b	#1,PI_SHOWN(a1)
	add.l	d0,g_dliReplayed
	add.l	d0,g_dliEvaluated
.ret:	movem.l	(a7)+,d2-d7/a2-a6
	rts

; A DLI's indexed chip store (STA abs,X or abs,Y: 5 cycles): d6.w the address, d6's upper word
; the count after it. The register's entry, then rt_present_dli_wx places or refuses it.
rt_chip_wx_t:
	move.l	d6,-(a7)
	bsr.w	rt_chip_wx
	move.l	(a7)+,d6
	movem.l	d0-d1,-(a7)
	moveq	#0,d0
	move.w	d6,d0
	move.l	d0,-(a7)
	swap	d6
	move.l	a5,d0
	sub.l	rt_dli_a5,d0
	moveq	#0,d1
	move.w	d6,d1
	sub.l	d1,d0
	move.l	d0,-(a7)
	jsr	rt_present_dli_wx
	addq.l	#8,a7
	movem.l	(a7)+,d0-d1
	rts

;; rt_dli_table(line, cycle, max): the frame's next table DLIs (T17 point 1) before an access at
; `cycle` of scanline `line`, at most `max` of them, each from its counter value's record:
; dlieval.cpp's tableBatch without its calls (docs/runtime.md, "The tables"). With NMIEN's DLIs
; off it passes the due DLIs. It returns 0 at the first DLI not due, past `max`, or one left to
; dliEvalTo: VDSLST not the frame's handler (or none evaluable), the frame's top not taken, a
; register presentDliBegin compares that differs from the input's (as rt_dli_run's), the input's
; DLIs full, or steps or collision indexes that do not fit (with presentDliBegin's 18 jumps);
; and v + 1 at a due DLI whose counter value v is marked in rt_dli_dirty, or past the rows (32
; or more), for C to fill or stop. No DLI it appends changes NMIEN, VDSLST or the registers
; compared (tableOf stops on a table that writes NMIEN or counts in VDSLST; its writes go to the
; latch and the input's registers alike), so it checks them once, and its DLIs take consecutive
; counter values from the counter's. A record's identity is never 0 (refill). A DLI appended:
; presentDliBegin's entry (its first step, x0, its first collision index, its identities), the
; record's steps and indexes unless its descriptor holds the same record at the same offsets
; from this buffer's last use. At the return, for the DLIs appended: the input's steps,
; indexes, DLIs and cycles (the last write's end), the display shown, each register's last
; write but WSYNC's (whose timed entry latches nothing) in the latch and the input's registers
; (rt_dli_cover), the counter with its dirty mark, g_dliTabled and g_dliEvaluated.
; dlieval.cpp's TableRecord (TR_*, TR_SIZE bytes), TableCover (TC_*, 64 bytes) and DliState's
; table (DR_TABLE).
DR_TABLE	equ	42
TR_N		equ	1
TR_NNOTED	equ	2
TR_AT		equ	4
TR_ID		equ	8
TR_STEP		equ	16
TR_NOTED	equ	80
TR_SIZE		equ	96
TC_E		equ	4		; off.w, reg.b, row.b after the count (a word) and a pad
TR_JUMPS	equ	18		; dlieval.cpp kJumpRoom
; the frame below the 11 registers saved: the return, line, cycle, max; then, pushed after
; them, the value that ends at a fill, the first value v0, the counter's address, the value
; past the window, the value the per-DLI loop starts at and the DLIs the range kept
DT_FILL		equ	0
DT_V0		equ	4
DT_COUNTER	equ	8
DT_WEND		equ	12
DT_SLOW		equ	16
DT_M		equ	20
DT_ARGS		equ	24+44+4
rt_dli_table:
	movem.l	d2-d7/a2-a6,-(a7)
	lea	-24(a7),a7
	movem.l	DT_ARGS(a7),d6-d7	; line, cycle
	lea	rt_dli_state,a5
	movea.l	rt_present_cur,a1
	moveq	#0,d4
	move.b	DR_NEXT(a5),d4
	moveq	#PI_X0,d0		; d6.b the last line due, as rt_dli_run's
	cmp.l	d0,d7
	bge.s	.lastdue
	subq.l	#1,d6
.lastdue:	tst.l	d6
	bmi.w	.out
	cmp.l	#255,d6
	bls.s	.byline
	st	d6
.byline:	cmp.b	DR_N(a5),d4
	bhs.w	.out
	cmp.b	DR_LINE(a5,d4.w),d6
	bcs.w	.out			; none due
	lea	rt_chip_latch,a0
	tst.b	$4e(a0)
	bpl.w	.pass			; NMIEN: no DLI
	tst.l	DR_LABEL(a5)
	beq.w	.out
	tst.b	PI_TOPTAKEN(a1)
	beq.w	.out
	movea.l	rt_guest,a2
	move.w	DR_HANDLER(a5),d0
	rol.w	#8,d0			; the handler as VDSLST reads as a word: its low byte first
	cmp.w	$200(a2),d0
	bne.w	.out
	move.l	$12(a0),d0		; the registers presentDliBegin compares
	cmp.l	PI_REGS+$12(a1),d0
	bne.w	.out
	move.l	$16(a0),d0
	cmp.l	PI_REGS+$16(a1),d0
	bne.w	.out
	move.l	$1a(a0),d0
	cmp.l	PI_REGS+$1a(a1),d0
	bne.w	.out
	move.w	$40(a0),d0
	cmp.w	PI_REGS+$40(a1),d0
	bne.w	.out
	move.w	$44(a0),d0
	cmp.w	PI_REGS+$44(a1),d0
	bne.w	.out
	move.b	$47(a0),d0
	cmp.b	PI_REGS+$47(a1),d0
	bne.w	.out
	move.b	$49(a0),d0
	cmp.b	PI_REGS+$49(a1),d0
	bne.w	.out
	moveq	#0,d3			; d5 the window: the input's DLIs left, at most `max`
	move.b	PI_DLIS(a1),d3
	moveq	#PI_MAXDLI,d5
	sub.w	d3,d5
	ble.w	.out
	move.l	DT_ARGS+8(a7),d0	; max
	ble.w	.out
	cmp.l	d0,d5
	bls.s	.win1
	move.w	d0,d5
.win1:	movea.l	DR_TABLE(a5),a6
	moveq	#0,d0
	move.w	(a6),d0
	move.l	d0,DT_COUNTER(a7)
	moveq	#0,d7
	move.b	0(a2,d0.l),d7		; v, the counter's value
	move.l	d7,DT_V0(a7)
	; the fill: the first value from v marked, or past the rows
	move.l	d7,d0
	cmp.w	#32,d7
	bhs.s	.fill1			; past the rows: v itself
	move.l	rt_dli_dirty,d2
	lsr.l	d7,d2
	bne.s	.fill5
	moveq	#32,d0			; none marked: the first past the rows
	bra.s	.fill1
.fill4:	lsr.l	#8,d2			; a byte at a time
	addq.w	#8,d0
.fill5:	tst.b	d2
	beq.s	.fill4
.fill0:	btst	#0,d2
	bne.s	.fill1
	lsr.l	#1,d2
	addq.w	#1,d0
	bra.s	.fill0
.fill1:	move.l	d0,DT_FILL(a7)
	add.w	d7,d5			; d5 the value that ends the batch
	move.l	d5,DT_WEND(a7)
	cmp.w	d0,d5
	bls.s	.fill3
	move.w	d0,d5
.fill3:	move.w	d3,d0			; a3, a4 the input's next identities and PresentDli
	add.w	d0,d0
	add.w	d0,d0
	add.w	d0,d0
	lea	PI_DLI_ID(a1),a3
	adda.w	d0,a3			; dlis * 8
	sub.w	d3,d0
	sub.w	d3,d0
	lea	PI_DLI(a1),a4
	adda.w	d0,a4			; dlis * 6
	move.w	d7,d0
	mulu	#TR_SIZE,d0
	lea	rt_dli_rec,a6
	adda.w	d0,a6			; v's record
	move.w	PI_NSTEPS(a1),d2
	moveq	#0,d3
	move.b	PI_NNOTED(a1),d3
	; the buffer's table range (PI_TAB*): when DLI k0 holds v0's record at the input's next
	; step and index, the range's due DLIs within the window stay whole, but for the stale
	; records' identities and steps (a record's steps and indexes count by its row alone)
	move.l	d7,DT_SLOW(a7)
	moveq	#0,d1
	move.b	PI_DLIS(a1),d1		; k0
	cmp.b	PI_TABLO(a1),d1
	bcs.w	.klimit			; below the range
	move.b	PI_TABBASE(a1),d0
	ext.w	d0
	add.w	d1,d0
	cmp.w	d7,d0
	bne.w	.klimit			; the range holds another value at k0
	cmp.w	(a4),d2
	bne.w	.klimit			; or lays it out from another step
	cmp.b	5(a4),d3
	bne.w	.klimit			; or index
	moveq	#0,d0
	move.b	PI_TABHI(a1),d0
	sub.w	d1,d0			; the range's DLIs from k0
	move.w	d5,d1
	sub.w	d7,d1			; to the window's end or the fill
	cmp.w	d1,d0
	ble.s	.fast0
	move.w	d1,d0
.fast0:	moveq	#0,d1
	move.b	DR_N(a5),d1
	sub.w	d4,d1			; the frame's DLIs left
	cmp.w	d1,d0
	ble.s	.fast1
	move.w	d1,d0
.fast1:	tst.w	d0
	ble.w	.klimit
	lea	DR_LINE(a5,d4.w),a0	; m: the due DLIs among them
	movea.l	a0,a2
	move.w	d0,d1
	subq.w	#1,d1
.fast2:	cmp.b	(a2)+,d6
	dbcs	d1,.fast2
	bcc.s	.fast3
	subq.l	#1,a2			; the first not due
.fast3:	suba.l	a0,a2
	move.l	a2,d0
	tst.w	d0
	beq.w	.klimit
	move.l	d0,DT_M(a7)
	subq.w	#1,d0			; the last DLI's record (a2) and descriptor (a0)
	move.w	d0,d1
	mulu	#TR_SIZE,d1
	lea	0(a6,d1.l),a2
	movea.w	d0,a0
	add.w	d0,d0
	add.w	a0,d0
	add.w	d0,d0
	lea	0(a4,d0.w),a0
	moveq	#0,d2			; the input's steps and indexes past them, in their room as
	move.b	TR_N(a2),d2		; when the batches wrote them from the same step and index
	add.w	(a0),d2
	moveq	#0,d3
	move.b	TR_NNOTED(a2),d3
	add.b	5(a0),d3
	move.l	PI_TABSTALE(a1),d0	; the stale records among them
	lsr.l	d7,d0
	move.l	DT_M(a7),d1
	cmp.w	#32,d1
	bcc.s	.fast4
	neg.w	d1
	add.w	#32,d1
	lsl.l	d1,d0
	lsr.l	d1,d0
.fast4:	tst.l	d0
	bne.w	.stale
.fast5:	moveq	#-1,d0			; no longer stale
	move.l	DT_M(a7),d1
	cmp.w	#32,d1
	bcc.s	.fast6
	lsl.l	d1,d0
	not.l	d0
.fast6:	lsl.l	d7,d0
	not.l	d0
	and.l	d0,PI_TABSTALE(a1)
	add.w	d1,d7			; past them
	add.b	d1,d4
	move.w	d1,d0
	lsl.w	#3,d0
	adda.w	d0,a3
	move.w	d1,d0
	add.w	d0,d0
	add.w	d1,d0
	add.w	d0,d0
	adda.w	d0,a4
	mulu	#TR_SIZE,d1
	adda.l	d1,a6
	move.l	d7,DT_SLOW(a7)
.klimit:	movea.w	PI_KEPTDLIS(a1),a0	; a0.w the value whose DLI is the first past the kept
	move.l	a0,d0			; descriptors: PI_KEPTDLIS is a byte at an even address
	lsr.w	#8,d0
	moveq	#0,d1
	move.b	PI_DLIS(a1),d1
	sub.w	d1,d0
	bpl.s	.kept0
	moveq	#0,d0			; none kept past the input's DLIs
.kept0:	add.w	DT_V0+2(a7),d0
	movea.w	d0,a0
.loop:	cmp.b	DR_N(a5),d4
	bhs.w	.end
	cmp.b	DR_LINE(a5,d4.w),d6
	bcs.w	.end			; its line after the last due
	cmp.w	d5,d7
	bhs.w	.stop			; the window's end, or a fill
	moveq	#0,d0
	move.b	TR_N(a6),d0
	add.w	d2,d0
	cmp.w	#PI_STEPS-TR_JUMPS,d0
	bhi.w	.end			; its steps do not fit
	moveq	#0,d1
	move.b	TR_NNOTED(a6),d1
	add.w	d3,d1
	cmp.w	#PI_NOTEDMAX-TR_JUMPS,d1
	bhi.w	.end			; nor its collision indexes
	cmp.w	a0,d7			; a descriptor left by this buffer's last use
	bhs.s	.copy
	cmp.w	(a4),d2			; earlier appends end here
	bne.s	.copy
	cmp.b	5(a4),d3
	bne.s	.copy
	movea.l	TR_ID+4(a6),a2
	cmpa.l	4(a3),a2
	beq.s	.kept			; the same record in the same step and index slots
.copy:	movem.l	d0-d1/a0,-(a7)
	move.w	d2,(a4)			; the descriptor: first, n, x0, the first index
	moveq	#0,d0
	move.b	TR_N(a6),d0
	move.w	d0,2(a4)
	move.b	#PI_X0,4(a4)
	move.b	d3,5(a4)
	move.l	TR_ID(a6),(a3)		; the timing's and the record's identities
	move.l	TR_ID+4(a6),4(a3)
	lea	TR_STEP(a6),a2
	move.w	d2,d1
	add.w	d1,d1
	add.w	d1,d1
	lea	PI_STEP(a1),a0
	adda.w	d1,a0			; the input's next step
	bra.s	.step1
.step0:	move.l	(a2)+,(a0)+
.step1:	dbra	d0,.step0
	lea	TR_NOTED(a6),a2
	move.w	d3,d1
	add.w	d1,d1
	lea	PI_NOTED(a1),a0
	adda.w	d1,a0			; the input's next collision index
	moveq	#0,d0
	move.b	TR_NNOTED(a6),d0
	bra.s	.noted1
.noted0:	moveq	#0,d1
	move.b	(a2)+,d1
	add.w	d2,d1
	move.w	d1,(a0)+
.noted1:	dbra	d0,.noted0
	movem.l	(a7)+,d0-d1/a0
.kept:	move.w	d0,d2			; the input's steps and indexes
	move.w	d1,d3
	addq.l	#8,a3
	addq.l	#6,a4
	lea	TR_SIZE(a6),a6
	addq.w	#1,d7
	addq.b	#1,d4
	bra.w	.loop
.stale:	movem.l	d2-d3/a3-a4/a6,-(a7)	; d0 the stale records from v0: identities, steps
.stale0:	lsr.l	#1,d0
	bcc.s	.stale2
	move.l	TR_ID(a6),(a3)
	move.l	TR_ID+4(a6),4(a3)
	moveq	#0,d1
	move.w	(a4),d1
	add.w	d1,d1
	add.w	d1,d1
	lea	PI_STEP(a1),a2
	adda.l	d1,a2
	lea	TR_STEP(a6),a0
	moveq	#0,d1
	move.b	TR_N(a6),d1
	bra.s	.stale1
.stale3:	move.l	(a0)+,(a2)+
.stale1:	dbra	d1,.stale3
.stale2:	addq.l	#8,a3
	addq.l	#6,a4
	lea	TR_SIZE(a6),a6
	tst.l	d0
	bne.s	.stale0
	movem.l	(a7)+,d2-d3/a3-a4/a6
	bra.w	.fast5
.stop:	moveq	#0,d1
	cmp.w	DT_WEND+2(a7),d7
	bhs.s	.ended			; the window's end first: the input full or past `max`
	cmp.l	DT_FILL(a7),d7
	bne.s	.ended
	move.l	d7,d1
	addq.l	#1,d1			; v + 1, due: C fills or stops
	bra.s	.ended
.end:	moveq	#0,d1
.ended:	move.l	d7,d5			; the range: the per-DLI loop's DLIs extend it at its end,
	sub.l	DT_SLOW(a7),d5		; or make it anew
	beq.s	.range9
	move.l	DT_SLOW(a7),d0
	move.l	d0,d6
	sub.l	DT_V0(a7),d6
	add.b	PI_DLIS(a1),d6		; ks, their first DLI
	sub.b	d6,d0			; their base
	cmp.b	PI_TABHI(a1),d6
	bne.s	.range1
	cmp.b	PI_TABLO(a1),d6
	bcs.s	.range1
	cmp.b	PI_TABBASE(a1),d0
	bne.s	.range1
	add.b	d5,PI_TABHI(a1)
	moveq	#-1,d0			; their values no longer stale
	cmp.w	#32,d5
	bcc.s	.range2
	lsl.l	d5,d0
	not.l	d0
.range2:	move.l	DT_SLOW(a7),d6
	lsl.l	d6,d0
	not.l	d0
	and.l	d0,PI_TABSTALE(a1)
	bra.s	.range9
.range1:	move.b	d6,PI_TABLO(a1)
	add.b	d5,d6
	move.b	d6,PI_TABHI(a1)
	move.b	d0,PI_TABBASE(a1)
	clr.l	PI_TABSTALE(a1)
.range9:	move.l	d7,d0
	sub.l	DT_V0(a7),d0		; the DLIs appended
	beq.w	.done
	add.b	d0,PI_DLIS(a1)
	move.b	#1,PI_SHOWN(a1)
	add.l	d0,g_dliTabled
	add.l	d0,g_dliEvaluated
	move.w	d2,PI_NSTEPS(a1)
	move.b	d3,PI_NNOTED(a1)
	move.w	TR_AT-TR_SIZE(a6),PI_AT(a1)	; the last write's end
	movea.l	rt_guest,a2		; the counter, with guestWrite's dirty mark
	move.l	DT_COUNTER(a7),d0
	move.b	d7,0(a2,d0.l)
	lsr.w	#3,d0
	lea	rt_dirty,a2
	st	0(a2,d0.w)
	; each register's last write in v0..v - 1: v - 1's cover down to row v0
	move.w	d7,d0
	subq.w	#1,d0
	lsl.w	#6,d0
	lea	rt_dli_cover,a2
	adda.w	d0,a2
	move.w	(a2),d0			; the count
	addq.l	#TC_E,a2
	move.l	DT_V0(a7),d2
	lea	rt_dli_rec,a3
	lea	rt_chip_latch,a0
	bra.s	.latch1
.latch0:	move.w	(a2)+,d3		; the step's value byte in rt_dli_rec
	moveq	#0,d5
	move.b	(a2)+,d5		; the register
	cmp.b	(a2)+,d2		; the row
	bhi.s	.done			; before v0: not the batch's
	move.b	0(a3,d3.w),d3
	move.b	d3,0(a0,d5.w)
	move.b	d3,PI_REGS(a1,d5.w)
.latch1:	dbra	d0,.latch0
	bra.s	.done
.pass:	addq.b	#1,d4			; NMIEN's DLIs off: the due DLIs passed
	cmp.b	DR_N(a5),d4
	bhs.s	.out
	cmp.b	DR_LINE(a5,d4.w),d6
	bcc.s	.pass
.out:	moveq	#0,d1
.done:	move.b	d4,DR_NEXT(a5)
	move.l	d1,d0
	lea	24(a7),a7
	movem.l	(a7)+,d2-d7/a2-a6
	rts

; NMIEN: the VBI's and the DLIs' gates read the latch (VbiDelivery.cpp). Main code's write
; that turns the DLIs on or off evaluates the DLIs before it first (dlieval.cpp, T17), with the
; VBI masked.
antic_w_nmien:
	move.l	d0,-(a7)
	move.b	rt_chip_latch+$4e,d0
	eor.b	d7,d0
	bpl.s	.set			; bit 7 unchanged
	tst.b	g_inVbi
	bne.s	.set
	tst.b	g_inDli
	bne.s	.set
	movem.l	d1/d7/a0-a1,-(a7)
	move.w	#$4000,rt_intena
	move.l	a4,rt_main_a4
	move.l	a5,-(a7)
	jsr	rt_dli_nmien
	addq.l	#4,a7
	move.w	#$c000,rt_intena
	movem.l	(a7)+,d1/d7/a0-a1
.set:	move.b	d7,rt_chip_latch+$4e
	move.l	(a7)+,d0
	rts

; ---- the access log (accesses.cpp, docs/runtime.md "The access log") -----------------------
; Main code's PM stores and keeps append to the log, 8 bytes an entry: a5, the guest address, the
; byte the store replaces and the kind (0 a keep, 1 a PM store), before the store lands. The VBI
; is masked around the append, as the VBI's fold resolves the log and moves a5. A full log is
; resolved at once (rt_access_full). In an interrupt handler (g_inVbi, g_inDli: a word, at an
; even address) the store goes to C, which stops (rt_collide_store, rt_keep_store).
; Their first instruction saves the CCR by MOVE from SR, which a 68000 runs in user mode; on a
; 68010 or later, where that is privileged, cpuAdapt (Takeover.cpp) rewrites it to MOVE from CCR
; before the guest runs (rt_pm_store_ccr, rt_keep_ccr). tests/access_entry_diff.py runs both on
; the host 68000 core against this rule.

; T9: before a store that may hit PM memory, with the guest address in d6.w (the translator's
; pm_store). Keeps every register and the CCR. A store into $A300-$A7FF is logged; a6 is guest
; memory's base + $8000 (T4), so the byte is at d6.w ^ $8000 from it.
rt_pm_store:
rt_pm_store_ccr:
	move.w	sr,-(a7)
	cmpi.w	#$a300,d6
	bcs.s	.out
	cmpi.w	#$a800,d6
	bcc.s	.out
	movem.l	d0/a0,-(a7)
	tst.w	g_inVbi
	bne.s	.c			; in a handler: C stops
	move.w	#$4000,rt_intena
	move.w	d6,d0
	eori.w	#$8000,d0
	movea.l	rt_alog_end,a0
	move.l	a5,(a0)+
	move.w	d6,(a0)+
	move.b	0(a6,d0.w),(a0)+	; the byte before
	move.b	#1,(a0)+		; a PM store
	move.l	a0,rt_alog_end
	cmpa.l	rt_alog_limit,a0
	bcs.s	.done
	movem.l	d1/a1,-(a7)
	jsr	rt_access_full
	movem.l	(a7)+,d1/a1
.done:	move.w	#$c000,rt_intena
	movem.l	(a7)+,d0/a0
.out:	move.w	(a7)+,ccr
	rts
.c:	movem.l	d1/a1,-(a7)
	moveq	#0,d0
	move.w	d6,d0
	move.l	d0,-(a7)
	move.l	a5,-(a7)
	jsr	rt_collide_store
	addq.l	#8,a7
	movem.l	(a7)+,d1/a1
	movem.l	(a7)+,d0/a0
	move.w	(a7)+,ccr
	rts

; T17 point 4: before main code's store that may reach the DLIs' read set or a screen range (the
; translator's keep), with the store's host address in a1. Keeps every register and the CCR. A
; byte whose bit rt_keep_map has (bit a & 7 of byte a >> 3, a the guest address) is logged.
rt_keep:
rt_keep_ccr:
	move.w	sr,-(a7)
	movem.l	d0-d1/a0,-(a7)
	move.l	a1,d1
	sub.l	rt_guest,d1		; the guest address
	move.w	d1,d0
	lsr.w	#3,d0
	lea	rt_keep_map,a0
	btst	d1,0(a0,d0.w)
	beq.s	.out			; no byte a store keeps, or done for the frame
	tst.w	g_inVbi
	bne.s	.c			; in a handler: C stops
	move.w	#$4000,rt_intena
	movea.l	rt_alog_end,a0
	move.l	a5,(a0)+
	move.w	d1,(a0)+
	move.b	(a1),(a0)+		; the byte before
	clr.b	(a0)+			; a keep
	move.l	a0,rt_alog_end
	cmpa.l	rt_alog_limit,a0
	bcs.s	.done
	move.l	a1,-(a7)
	jsr	rt_access_full
	movea.l	(a7)+,a1
.done:	move.w	#$c000,rt_intena
.out:	movem.l	(a7)+,d0-d1/a0
	move.w	(a7)+,ccr
	rts
.c:	move.l	a1,-(a7)
	moveq	#0,d0
	move.w	d1,d0
	move.l	d0,-(a7)
	move.l	a5,-(a7)
	jsr	rt_keep_store
	addq.l	#8,a7
	movea.l	(a7)+,a1
	bra.s	.out

; The collision registers' reads and HITCLR, with the guest clock as the clock's entries take it
; (d6.w the cycles the block counts after the access).
COLLR	macro		; \1 entry, \2 the register (GTIA $08-$0F): its value back in d7.b
\1:	movem.l	d0-d1,-(a7)
	move.w	#$4000,rt_intena
	move.l	a4,rt_main_a4
	moveq	#0,d0
	move.w	d6,d0
	move.l	d0,-(a7)
	move.l	a5,-(a7)
	pea	\2.w
	jsr	rt_collide_read
	lea	12(a7),a7
	move.w	#$c000,rt_intena
	move.b	d0,d7
	movem.l	(a7)+,d0-d1
	rts
	endm
	COLLR	gtia_r_m0pl,$08
	COLLR	gtia_r_m1pl,$09
	COLLR	gtia_r_m2pl,$0a
	COLLR	gtia_r_m3pl,$0b
	COLLR	gtia_r_p0pl,$0c
	COLLR	gtia_r_p1pl,$0d
	COLLR	gtia_r_p2pl,$0e
	COLLR	gtia_r_p3pl,$0f
gtia_w_hitclr:
	movem.l	d0-d1,-(a7)
	move.w	#$4000,rt_intena
	move.l	a4,rt_main_a4
	moveq	#0,d0
	move.w	d6,d0
	move.l	d0,-(a7)
	move.l	a5,-(a7)
	jsr	rt_collide_clear
	addq.l	#8,a7
	move.w	#$c000,rt_intena
	movem.l	(a7)+,d0-d1
	rts

; CONSOL: the console keys the input keeps (runtime.h, rt_in_consol; Input.cpp on the Amiga),
; bits 0-2 active low, $07 with none held. ALLPOT reads with a constant value on a machine with
; nothing plugged in, MEASURED in the game on every tape (make survey): $FF (read only through a
; drawing routine's pointer at $7EA5).
gtia_r_consol:
	move.b	rt_in_consol,d7
	rts
pokey_r_allpot:
	move.b	#$ff,d7
	rts

; ---- the guest clock's entries (T16, clock.cpp) ---------------------------------------------
; A clock access takes in d6.w the cycles its block counts after it: its guest time is a5 - d6.
; In main code the VBI is masked from before a5 is read to after it is written, since the VBI's
; fold moves a5's count into guest time (rt_level3). In a handler (g_inVbi, g_inDli) INTENA is
; left as it is: a DLI evaluated as a band generator runs with the VBI masked by the main-code
; access that evaluates it (rt_pm_store, the collision reads, NMIEN), and enabling it there let a
; VBI swap the frame under the handler (MEASURED: the fishbowl's $8BEF reads RANDOM; the next
; DLI's steps went into the new frame, and the presenter stopped on a run past the frame's last
; scanline). The C functions keep d2-d7 and a2-a6.
CLOCK	macro		; \1 entry, \2 C function (a5, d6): a read's value back in d7.b
\1:	movem.l	d0-d1,-(a7)
	moveq	#0,d0
	move.b	g_inVbi,d0
	or.b	g_inDli,d0
	move.w	d0,-(a7)		; nonzero: in a handler
	bne.s	.in\@
	move.w	#$4000,rt_intena
.in\@:	moveq	#0,d0
	move.w	d6,d0
	move.l	d0,-(a7)
	move.l	a5,-(a7)
	jsr	\2
	addq.l	#8,a7
	tst.w	(a7)+
	bne.s	.out\@
	move.w	#$c000,rt_intena
.out\@:	move.b	d0,d7
	movem.l	(a7)+,d0-d1
	rts
	endm
	CLOCK	antic_r_vcount,rt_clock_vcount
	CLOCK	pokey_r_random_c,rt_clock_random
	CLOCK	antic_w_wsync,rt_clock_wsync

; RANDOM in main code without C (T16, clock.cpp's clockRandom): the read's guest time t, whole
; cycles, g_guest + (a5 - d6) x K by K's two words, then t mod 131,071 by one fold (2^17 is 1
; modulo it), and the 8 bits at that index of the table (rt_poly17, built before the guest
; runs). In a handler, with POKEY in reset or poly9 selected, or a count outside a word,
; rt_clock_random. d0-d6 and a2-a6 are kept; a0 and a1 are scratch, as across C.
pokey_r_random:
	tst.b	g_inVbi
	bne.w	pokey_r_random_c
	tst.b	g_inDli
	bne.w	pokey_r_random_c
	move.b	rt_chip_latch+$2f,d7
	andi.b	#3,d7
	beq.w	pokey_r_random_c	; SKCTL: POKEY held in reset
	tst.b	rt_chip_latch+$28
	bmi.w	pokey_r_random_c	; AUDCTL: poly9
	move.w	#$4000,rt_intena
	moveq	#0,d7
	move.w	d6,d7
	neg.l	d7
	add.l	a5,d7			; the read's count, a5 - d6
	cmpi.l	#$ffff,d7
	bhi.s	.c
	movea.l	d6,a1
	move.w	d7,d6
	mulu.w	g_k16+2,d7		; the count x K's fraction
	add.w	g_guest+4,d7		; with guest time's fraction
	bcc.s	.f
	addi.l	#$10000,d7
.f:	clr.w	d7
	swap	d7
	mulu.w	g_k16,d6		; the count x K's whole part
	add.l	d6,d7
	add.l	g_guest,d7		; t
	move.l	d7,d6
	clr.w	d6
	swap	d6
	lsr.w	#1,d6			; t >> 17
	andi.l	#$1ffff,d7
	add.l	d6,d7
	cmpi.l	#131071,d7
	bcs.s	.m
	subi.l	#131071,d7		; the index, t mod 131,071
.m:	move.l	d7,d6
	lsr.l	#3,d6
	lea	rt_poly17,a0
	adda.l	d6,a0
	move.b	1(a0),d6
	lsl.w	#8,d6
	move.b	(a0),d6
	andi.w	#7,d7
	lsr.w	d7,d6
	move.b	d6,d7
	move.l	a1,d6
	addq.l	#1,g_pace+72		; randoms
	move.w	#$c000,rt_intena
	rts
.c:	move.w	#$c000,rt_intena
	bra.w	pokey_r_random_c

; pace_alley (translator/hle.py): the delay loop's VCOUNT read, d7 a turn's counted cycles, d1
; the turns left counting this one. The turns that would not read $41 run here, up to the last;
; their cycles go into a5 and X counts them down, as the translated turns would. d7 is the
; VCOUNT of the turn it stops at, which the translated CMP #$41 then tests. With the VBI masked
; (its fold moves a5 and the frame): with the alley's turn, and a frame (rt_alley_frame,
; clock.cpp) whose window is the read's next, without C: a read in the
; window is the turn at $41; else the last turn's count reaches the window, at the first turn
; that does, ceil(distance / 12); else the last turn's VCOUNT, from its phase: 2x + (r0 + x *
; K's fraction) >> 16, x its count past c0, less a frame past one. Otherwise rt_clock_alley,
; which fills the frame. d0, d2-d5 and a2-a6 are kept; a0 and a1 are scratch, as across C.
rt_hle_pace_alley:
	move.w	#$4000,rt_intena
	cmpi.b	#12,d7
	bne.w	.slow
	lea	rt_alley_frame,a0	; lo, hi, from, c0, r0
	moveq	#0,d7
	move.w	d6,d7
	movea.l	a5,a1
	suba.l	d7,a1			; the read's count, a5 - d6
	cmpa.l	4(a0),a1
	bge.w	.slow12			; at or past the window's end, or no frame
	cmpa.l	(a0),a1
	bge.w	.now			; in the window
	cmpa.l	8(a0),a1
	blt.w	.slow12			; before the window is the next
	moveq	#0,d6
	move.b	d1,d6
	subq.b	#1,d6			; the last turn, 0-255 (X 0: 256 turns)
	move.w	d6,d7
	add.w	d7,d7
	add.w	d6,d7
	add.w	d7,d7
	add.w	d7,d7			; its count past the read's, 12 a turn
	adda.w	d7,a1
	cmpa.l	(a0),a1
	bge.s	.hit
	adda.w	d7,a5			; the last turn's: the turns before it run
	move.l	a1,d7
	sub.l	12(a0),d7
	move.w	d7,d6			; x
	mulu.w	#27124,d7		; K's fraction (clock.cpp, kAlleyFraction)
	add.l	16(a0),d7
	swap	d7
	add.w	d6,d7
	add.w	d6,d7			; the phase
	cmpi.w	#29868,d7
	bcs.s	.in
	subi.w	#29868,d7		; in the next frame
.in:	mulu.w	#36793,d7
	swap	d7
	lsr.w	#7,d7			; VCOUNT: the phase / 228 (kVcountReciprocal)
	move.b	#1,d1
	addq.l	#1,rt_passes		; the alley's pass
	move.w	#$c000,rt_intena
	rts
.hit:	suba.w	d7,a1
	move.l	(a0),d7
	sub.l	a1,d7			; the distance to the window, 1-3060
	addi.w	#11,d7
	mulu.w	#5462,d7
	swap	d7			; the turns before it: ceil(distance / 12) (kTwelfthReciprocal)
	sub.b	d7,d1
	cmp.b	d7,d6
	bne.s	.run
	addq.l	#1,rt_passes		; it is the last
.run:	mulu.w	#12,d7
	adda.l	d7,a5
	bra.s	.at41
.now:	cmpi.b	#1,d1
	bne.s	.at41
	addq.l	#1,rt_passes		; the read is the last turn's
.at41:	moveq	#$41,d7
	addq.l	#1,g_pace+64		; calls66ba
	move.w	#$c000,rt_intena
	rts
.slow12:
	moveq	#12,d7
.slow:	movem.l	d0-d1,-(a7)
	andi.l	#$ff,d7
	move.l	d7,-(a7)		; a turn's cycles
	moveq	#0,d0
	move.b	d1,d0
	move.l	d0,-(a7)		; X
	moveq	#0,d0
	move.w	d6,d0
	move.l	d0,-(a7)
	move.l	a5,-(a7)
	jsr	rt_clock_alley
	lea	16(a7),a7
	move.l	d0,d6
	lsr.l	#8,d6			; the turns run
	mulu.w	d6,d7			; their cycles
	adda.l	d7,a5
	move.w	#$c000,rt_intena
	move.b	d0,d7			; VCOUNT
	movem.l	(a7)+,d0-d1
	sub.b	d6,d1
	rts

; pace_room (translator/hle.py): TAX / DEX / BPL from A, d6 TAX's cycles, d7 a turn's. X <= $80
; runs X + 1 turns and leaves $FF; above it, one turn. N and Z as the last DEX leaves them; C
; (in X) is kept: nothing here writes the X bit (dbf, not subq; the pass is counted through a0,
; scratch, whose addq and move leave X alone).
rt_hle_pace_room:
	movea.l	rt_passes+4,a0		; a room's pass (T16 point 7)
	addq.l	#1,a0
	move.l	a0,rt_passes+4
	moveq	#0,d1
	move.b	d0,d1
	adda.w	d6,a5
	cmpi.b	#$80,d1
	bhi.s	.one
	move.w	d1,d6
	addq.w	#1,d6
	mulu.w	d6,d7
	adda.l	d7,a5
	move.b	#$ff,d1
	bra.s	.nz
.one:	adda.w	d7,a5
	dbf	d1,.nz		; X - 1, the CCR kept (d1.w is $81-$FF)
.nz:	move.b	d1,d3			; N
	move.b	d1,d4			; Z: d4 = 0 when X is
	rts

; pace_fishbowl (translator/hle.py): DEX / BNE from X, d7 a turn's counted cycles. X turns (256
; for 0), and X 0: Z set, N clear. C (in X) is kept: nothing here writes the X bit (move, mulu,
; adda and clr leave it; the pass is counted through a0, scratch, as the room's).
rt_hle_pace_fishbowl:
	movea.l	rt_passes+12,a0		; a fishbowl pass (T16 point 7)
	addq.l	#1,a0
	move.l	a0,rt_passes+12
	moveq	#0,d6
	move.b	d1,d6
	bne.s	.x
	move.w	#256,d6
.x:	mulu.w	d6,d7
	adda.l	d7,a5
	clr.b	d1
	move.b	d1,d3			; N
	move.b	d1,d4			; Z: d4 = 0 when X is
	rts

; pace_title's skip (translator/hle.py, O10): at the title's pass head, before the wait check, a0
; the row's parameters (words: the counter's, the trigger's, the last trigger's, the stick's and
; the attract store's d16(a6) offsets; the stick's idle value; the console keys' mask; a pass's
; counted cycles with the trigger up and held; CONSOL's latch value; then the return address's
; two bytes, and A after a pass). When the coming pass is idle (the counter 1-$7F, the stick at
; its idle value, no console key, and no trigger edge: up, or held with the last one held), k
; passes at once: at most the counter, and at most the passes whose counted cycles fit in a3 -
; a5 (guest time real time had reached at the last wait), so never ahead of real time. The
; stores and the registers as k passes leave them, with the VBI masked: X the last trigger
; before the last pass. No 6502 flag is live here (hle.py checks), so the CCR is free; d0-d5 are
; kept.
rt_hle_skip_title:
	move.l	a3,d7
	sub.l	a5,d7
	bgt.s	.go
	rts
.go:	movem.l	d0-d2,-(a7)
	move.w	(a0),d6
	moveq	#0,d0
	move.b	(a6,d6.w),d0		; the counter
	beq.w	.out
	bmi.w	.out			; 1-$7F: no pass of the k steps
	move.w	6(a0),d6
	move.b	(a6,d6.w),d1
	cmp.b	11(a0),d1		; the stick
	bne.w	.out
	move.b	rt_in_consol,d1
	and.b	13(a0),d1
	cmp.b	13(a0),d1		; no console key
	bne.w	.out
	move.w	2(a0),d6
	move.b	(a6,d6.w),d1		; the trigger
	move.w	14(a0),d2		; up
	tst.b	d1
	bne.s	.n
	move.w	4(a0),d6
	tst.b	(a6,d6.w)
	bne.w	.out			; pressed now, up before: an edge
	move.w	16(a0),d2		; held
.n:	cmpi.l	#$10000,d7
	bcs.s	.k
	move.l	#$ffff,d7
.k:	divu.w	d2,d7			; the passes real time has reached
	cmp.w	d0,d7
	bls.s	.m
	move.w	d0,d7
.m:	tst.w	d7
	beq.w	.out
	move.w	#$4000,rt_intena
	move.w	4(a0),d6
	move.b	(a6,d6.w),7(a7)		; X: the last trigger, for one pass
	cmpi.w	#1,d7
	beq.s	.x
	move.b	d1,7(a7)		; more: the trigger, which the first stored
.x:	move.b	d1,(a6,d6.w)		; the last trigger
	move.w	(a0),d6
	sub.b	d7,(a6,d6.w)		; the counter
	move.w	8(a0),d6
	move.b	11(a0),(a6,d6.w)	; the stick's value into the attract store
	move.b	19(a0),rt_latch_consol
	move.b	20(a0),-1(a4)		; the return address the pass's last JSR pushed
	move.b	21(a0),-2(a4)
	move.b	23(a0),3(a7)		; A
	mulu.w	d2,d7
	adda.l	d7,a5
	move.w	#$c000,rt_intena
.out:	movem.l	(a7)+,d0-d2
	rts

; The waits (T16 point 3), called when a5 reaches the limit in a3: a5's count into guest time with
; the row's K, a3 the next limit, then the spin while guest time is ahead of real time
; (rt_clock_spin). The spin calls C with the VBI masked and enables it between the calls, with
; the guest's registers: a5 0, so that a VBI folds nothing twice, a3 the limit, A and X in d0
; and d1, and C in X. C (in X) is kept through the call.
WAIT	macro		; \1 entry, \2 the row (clock.cpp)
\1:	movem.l	d0-d1,-(a7)
	moveq	#0,d6
	roxl.b	#1,d6			; X into d6
	move.w	#$4000,rt_intena
	move.l	a5,d7
	suba.l	a5,a5
	pea	\2.w
	move.l	d7,-(a7)
	jsr	rt_clock_wait
	addq.l	#8,a7
	movea.l	d0,a3
.s\@:	jsr	rt_clock_spin		; with the VBI masked
	move.l	d0,d7
	movem.l	(a7),d0-d1		; A and X
	move.l	d6,-(a7)
	lsr.b	#1,d6			; C into X
	move.l	(a7)+,d6		; (move keeps X)
	move.w	#$c000,rt_intena	; a VBI here sees the guest's registers
	tst.l	d7
	beq.s	.d\@
	move.w	#$4000,rt_intena
	bra.s	.s\@
.d\@:	movem.l	(a7)+,d0-d1
	lsr.b	#1,d6			; X back
	rts
	endm
	WAIT	rt_hle_wait_alley,0
	WAIT	rt_hle_wait_room,1
	WAIT	rt_hle_wait_title,2
	WAIT	rt_hle_wait_fishbowl,3

	UNBUILT	antic_r_nmist
	UNBUILT	antic_r_penh
	UNBUILT	antic_r_penv
	UNBUILT	gtia_r_m0pf
	UNBUILT	gtia_r_m1pf
	UNBUILT	gtia_r_m2pf
	UNBUILT	gtia_r_m3pf
	UNBUILT	gtia_r_p0pf
	UNBUILT	gtia_r_p1pf
	UNBUILT	gtia_r_p2pf
	UNBUILT	gtia_r_p3pf
	UNBUILT	gtia_r_pal
	UNBUILT	gtia_r_trig0
	UNBUILT	gtia_r_trig1
	UNBUILT	gtia_r_trig2
	UNBUILT	gtia_r_trig3
	UNBUILT	gtia_w_grafm
	UNBUILT	gtia_w_grafp0
	UNBUILT	gtia_w_grafp1
	UNBUILT	gtia_w_grafp2
	UNBUILT	gtia_w_grafp3
	UNBUILT	gtia_w_vdelay
	UNBUILT	pia_r_pactl
	UNBUILT	pia_r_pbctl
	UNBUILT	pia_r_porta
	UNBUILT	pia_r_portb
	UNBUILT	pia_w_pactl
	UNBUILT	pia_w_pbctl
	UNBUILT	pia_w_porta
	UNBUILT	pia_w_portb
	UNBUILT	pokey_r_irqst
	UNBUILT	pokey_r_kbcode
	UNBUILT	pokey_r_pot0
	UNBUILT	pokey_r_pot1
	UNBUILT	pokey_r_pot2
	UNBUILT	pokey_r_pot3
	UNBUILT	pokey_r_pot4
	UNBUILT	pokey_r_pot5
	UNBUILT	pokey_r_pot6
	UNBUILT	pokey_r_pot7
	UNBUILT	pokey_r_serin
	UNBUILT	pokey_r_skstat
	UNBUILT	pokey_w_serout
	UNBUILT	pokey_w_skrest
	UNBUILT	pokey_w_stimer

	section	.data,data
	even
; the page descriptors $D0-$D7: register mask, pad, entry table (0: no chip)
chip_w_pages:
	dc.w	$1f,0
	dc.l	chip_w_gtia
	dc.w	0,0
	dc.l	0
	dc.w	$0f,0
	dc.l	chip_w_pokey
	dc.w	$03,0
	dc.l	chip_w_pia
	dc.w	$0f,0
	dc.l	chip_w_antic
	dc.w	0,0
	dc.l	0
	dc.w	0,0
	dc.l	0
	dc.w	0,0
	dc.l	0
chip_r_pages:
	dc.w	$1f,0
	dc.l	chip_r_gtia
	dc.w	0,0
	dc.l	0
	dc.w	$0f,0
	dc.l	chip_r_pokey
	dc.w	$03,0
	dc.l	chip_r_pia
	dc.w	$0f,0
	dc.l	chip_r_antic
	dc.w	0,0
	dc.l	0
	dc.w	0,0
	dc.l	0
	dc.w	0,0
	dc.l	0
; each chip's entries by register index, in translator/chips.py's order
chip_w_gtia:
	dc.l	gtia_w_hposp0,gtia_w_hposp1,gtia_w_hposp2,gtia_w_hposp3
	dc.l	gtia_w_hposm0,gtia_w_hposm1,gtia_w_hposm2,gtia_w_hposm3
	dc.l	gtia_w_sizep0,gtia_w_sizep1,gtia_w_sizep2,gtia_w_sizep3
	dc.l	gtia_w_sizem,gtia_w_grafp0,gtia_w_grafp1,gtia_w_grafp2
	dc.l	gtia_w_grafp3,gtia_w_grafm,gtia_w_colpm0,gtia_w_colpm1
	dc.l	gtia_w_colpm2,gtia_w_colpm3,gtia_w_colpf0,gtia_w_colpf1
	dc.l	gtia_w_colpf2,gtia_w_colpf3,gtia_w_colbk,gtia_w_prior
	dc.l	gtia_w_vdelay,gtia_w_gractl,gtia_w_hitclr,gtia_w_consol
chip_w_pokey:
	dc.l	pokey_w_audf1,pokey_w_audc1,pokey_w_audf2,pokey_w_audc2
	dc.l	pokey_w_audf3,pokey_w_audc3,pokey_w_audf4,pokey_w_audc4
	dc.l	pokey_w_audctl,pokey_w_stimer,pokey_w_skrest,pokey_w_potgo
	dc.l	chip_none_w,pokey_w_serout,pokey_w_irqen,pokey_w_skctl
chip_w_pia:
	dc.l	pia_w_porta,pia_w_portb,pia_w_pactl,pia_w_pbctl
chip_w_antic:
	dc.l	antic_w_dmactl,antic_w_chactl,antic_w_dlistl,antic_w_dlisth
	dc.l	antic_w_hscrol,antic_w_vscrol,chip_none_w,antic_w_pmbase
	dc.l	chip_none_w,antic_w_chbase,antic_w_wsync,chip_none_w
	dc.l	chip_none_w,chip_none_w,antic_w_nmien,antic_w_nmires
chip_r_gtia:
	dc.l	gtia_r_m0pf,gtia_r_m1pf,gtia_r_m2pf,gtia_r_m3pf
	dc.l	gtia_r_p0pf,gtia_r_p1pf,gtia_r_p2pf,gtia_r_p3pf
	dc.l	gtia_r_m0pl,gtia_r_m1pl,gtia_r_m2pl,gtia_r_m3pl
	dc.l	gtia_r_p0pl,gtia_r_p1pl,gtia_r_p2pl,gtia_r_p3pl
	dc.l	gtia_r_trig0,gtia_r_trig1,gtia_r_trig2,gtia_r_trig3
	dc.l	gtia_r_pal,chip_none_r,chip_none_r,chip_none_r
	dc.l	chip_none_r,chip_none_r,chip_none_r,chip_none_r
	dc.l	chip_none_r,chip_none_r,chip_none_r,gtia_r_consol
chip_r_pokey:
	dc.l	pokey_r_pot0,pokey_r_pot1,pokey_r_pot2,pokey_r_pot3
	dc.l	pokey_r_pot4,pokey_r_pot5,pokey_r_pot6,pokey_r_pot7
	dc.l	pokey_r_allpot,pokey_r_kbcode,pokey_r_random,chip_none_r
	dc.l	chip_none_r,pokey_r_serin,pokey_r_irqst,pokey_r_skstat
chip_r_pia:
	dc.l	pia_r_porta,pia_r_portb,pia_r_pactl,pia_r_pbctl
chip_r_antic:
	dc.l	chip_none_r,chip_none_r,chip_none_r,chip_none_r
	dc.l	chip_none_r,chip_none_r,chip_none_r,chip_none_r
	dc.l	chip_none_r,chip_none_r,chip_none_r,antic_r_vcount
	dc.l	antic_r_penh,antic_r_penv,chip_none_r,antic_r_nmist

	section	.bss,bss
	even
rt_guest:	ds.l	1		; the 64 KB guest memory
rt_exit_sp:	ds.l	1		; a7 in rt_run, for the stops
rt_native_top:	ds.l	1		; a7 for guest code after the handoff (T10)
rt_stop:	ds.b	12+15*4		; runtime.h StopRecord
rt_cpu:		ds.b	6		; runtime.h GuestCpu (a, x, y, s, p)
rt_os_regs:	ds.b	4		; runtime.h OsRegs, for os_setvbv
rt_vbi_sp:	ds.l	1		; a7 in the deferred VBI
	even
g_inVbi:	ds.b	1		; the deferred VBI runs (clock.cpp)
g_inDli:	ds.b	1		; a DLI handler runs (clock.cpp); with g_inVbi a word (rt_keep)
rt_vbi_on:	ds.b	1		; guest code runs: the VBI may run guest code
rt_vbi_pend:	ds.b	1		; a stop from the VBI waits for user mode
rt_in_irq:	ds.b	1		; a handler runs inside the level-3 interrupt: a stop unwinds it
rt_vbi_busy:	ds.b	1		; the deferred VBI or the presenter runs, at IPL 2
rt_vbi_native:	ds.b	1		; the presenter runs: no guest register is live
rt_vbi_nested:	ds.b	1		; a VBI in the presenter's conversions runs
	even
rt_dli_a5:	ds.l	1		; a5 at the DLI handler's start
rt_main_a4:	ds.l	1		; the guest's S (a4) at the last entry that may evaluate DLIs (T17)
rt_dli_irq:	ds.b	1		; rt_in_irq and g_inVbi as the DLI found them
rt_dli_vbi:	ds.b	1
	even
rt_irq_frame:	ds.l	1		; a7 at the interrupt's entry: its exception frame
rt_os_level1:	ds.l	1		; exec's level-1 and level-2 autovectors (Takeover.cpp)
rt_os_level2:	ds.l	1
rt_cpu_frames:	ds.b	1		; 1 on a 68010 or later: exception frames have a format word
	even
rt_irq_owed:	ds.w	1		; INTENA's VERTB and COPER, owed to guest code (rt_level12)
rt_vbi_regs:	ds.l	1		; a7 after the VBI's delivery saved the registers
g_vbiLate:	ds.l	1		; VBIs in the presenter's conversions: their frames dropped
; the last value written to each register, by its page offset: GTIA $00-$1F, POKEY $20-$2F,
; PIA $30-$33, ANTIC $40-$4F; even, for present.cpp's word and long compares
	even
rt_chip_latch:	ds.b	$50
; the latch bytes the generated program stores into itself (translator/chips.py INLINE, T8):
; the same bytes as their LATCH entries
rt_latch_consol	equ	rt_chip_latch+$1f
