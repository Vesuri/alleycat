; WHDLoad/Kickstart 3.1 launcher for the Amiga port of Alley Cat (docs/release.md).
; Cross-assembled with vasm. After Secret Weapons of the Luftwaffe's whdload/SwotlSlave.s at
; e664ec2 (docs/donor-changes.md), without its Custom options, its _load and its DontCache:
; a kickemu boots Kickstart 3.1 in WHDLoad's memory and runs the same AlleyCat executable as a
; Shell would, through RunCommand, from data/, where AlleyCat.atr is beside it. Kickstart 1.3
; does not do: the runtime flushes the code it writes with CacheClearE (exec V37) on a 68020 or
; better.
;
; The one patch: the game reads the VBR (the framework's getVBR, a movec vbr,d0 in Supervisor) to
; replace the level-1 to level-3 autovectors. Under WHDLoad the VBR is WHDLoad's own, its table
; write-protected when WHDLoad runs the MMU, and WHDLoad forwards those interrupts to the base
; memory's vectors, where Kickstart's are. So the patch list turns the movec into moveq #0,d0
; (as kick31.s's commented SAD patch). Its offset comes from the build (patches.i, written by
; tools/whdload_patches.py from amiga/out/AlleyCat), so a slave patches only the executable it
; was built with.
;
; Variants (whdload/Makefile): QUITAFTER passes QUITAFTER=1500 to the game, which quits at its
; 1500th vertical blank, and sends the game's output to data/report (tools/test_whdload.py); MEMFREE also saves kick31.s's free-memory low-water
; marks to data/memfree after the game returns, for sizing CHIPMEMSIZE and FASTMEMSIZE.

        INCLUDE whdload.i
        INCLUDE whdmacros.i
        INCLUDE patches.i

; The game's own memory is about 200 KB of code, 64 KB of guest memory, the 33 KB disk image
; and the Chip RAM of the display and the sound; the margins: docs/release.md, Memory.
CHIPMEMSIZE = $80000
FASTMEMSIZE = $100000
NUMDRIVES = 0
WPDRIVES = 0
BLACKSCREEN
BOOTDOS
CACHE                           ; _bootdos falls back to CACHECHIP without MMU
HDINIT
SEGTRACKER
NO68020                         ; portable kickemu patches
; Do not use kick31.s STACKSIZE: its A600 patch at $2305c overwrites the MOVE.L opcode (the
; immediate starts at $2305e). RunCommand swaps in the game's stack.

slv_Version = 17
slv_Flags = WHDLF_NoError
slv_keyexit = $59                 ; F10: the game's key table has no F10 (Input.cpp)
        INCLUDE whdload/kick31.s

slv_CurrentDir dc.b "data",0
slv_name dc.b "Alley Cat",0
slv_copy dc.b "1983 Synapse Software",0
slv_info dc.b "Amiga port by Vesuri",10
        dc.b "Version 0.1 (06.12.2026)",10
        dc.b "Pre-alpha",10
        dc.b "The left mouse button or F10 quits",0
slv_config dc.b 0                 ; no Custom options
        dc.b "$VER: AlleyCat.slave 0.1 (06.12.2026)",0
_program dc.b "AlleyCat",0
        IFD QUITAFTER
_args   dc.b "QUITAFTER=1500",10,0
        ELSE
_args   dc.b 10,0
        ENDC
        EVEN

_bootdos
        move.l (_resload,pc),a2
        ; CACHE marks BaseMem noncacheable, which needs WHDLoad's MMU (68040/060, 68030 with
        ; the MMU option); without it WHDLoad switches every cache off (CACR 0). Then keep
        ; CACHECHIP's instruction cache. A 68000/010 has no CACR.
        clr.l -(sp)               ; TAG_DONE
        clr.l -(sp)
        pea WHDLTAG_ATTNFLAGS_GET
        move.l sp,a0
        jsr (resload_Control,a2)
        move.w (6,sp),d0
        lea (12,sp),sp
        btst #AFB_68020,d0
        beq .cached
        move.l 4.w,a6
        lea (_getcacr,pc),a5
        jsr (_LVOSupervisor,a6)
        and.w #$8001,d0           ; IC (68040/060) or EI (68020/030)
        bne .cached
        move.l #WCPUF_Base_WT|WCPUF_Exp_CB|WCPUF_Slave_CB|WCPUF_IC|WCPUF_BC|WCPUF_SS|WCPUF_SB,d0
        move.l #WCPUF_All,d1
        jsr (resload_SetCPU,a2)
.cached
        lea (_dosname,pc),a1
        move.l 4.w,a6
        jsr (_LVOOldOpenLibrary,a6)
        move.l d0,a6
        tst.l d0
        beq .oserror
        lea (_program,pc),a0
        move.l a0,d1
        jsr (_LVOLoadSeg,a6)
        move.l d0,d7
        beq .readerror
        lea (_patches,pc),a0
        move.l d7,a1
        jsr (resload_PatchSeg,a2) ; flushes the caches
        ; PROGDIR as a Shell sets it: a LoadSeg entry alone leaves pr_HomeDir 0.
        lea (_current,pc),a0
        move.l a0,d1
        moveq #-2,d2              ; ACCESS_READ, the actual current drawer
        jsr (_LVOLock,a6)
        tst.l d0
        beq .readerror
        move.l d0,d1
        jsr (_LVOSetProgramDir,a6)
        lea (_oldhome,pc),a0
        move.l d0,(a0)
        IFD QUITAFTER
        lea (_reportname,pc),a0
        move.l a0,d1
        move.l #MODE_NEWFILE,d2
        jsr (_LVOOpen,a6)
        lea (_report,pc),a0
        move.l d0,(a0)
        beq .readerror
        move.l d0,d1
        jsr (_LVOSelectOutput,a6)
        lea (_oldout,pc),a0
        move.l d0,(a0)
        ENDC
        ; RunCommand allocates and swaps in the stack and sets the argument line, which
        ; GetArgStr returns; -1 when it could not run the program.
        move.l d7,d1
        move.l #16384,d2
        lea (_args,pc),a0
        move.l a0,d3
        moveq #-1,d4
.len    addq.l #1,d4
        tst.b (a0)+
        bne .len
        jsr (_LVORunCommand,a6)
        move.l d0,d6
        IFD QUITAFTER
        move.l (_oldout,pc),d1
        jsr (_LVOSelectOutput,a6)
        move.l (_report,pc),d1
        jsr (_LVOClose,a6)
        ENDC
        move.l (_oldhome,pc),d1
        jsr (_LVOSetProgramDir,a6)
        move.l d0,d1
        jsr (_LVOUnLock,a6)
        move.l d7,d1
        jsr (_LVOUnLoadSeg,a6)
        move.l a6,a1
        move.l 4.w,a6
        jsr (_LVOCloseLibrary,a6)
        IFD MEMFREE
        ; Diagnostic only: kickemu's lowest largest free Chip and Fast chunks.
        lea (_memfreename,pc),a0
        lea MEMFREE,a1
        moveq #8,d0
        move.l (_resload,pc),a2
        jsr (resload_SaveFile,a2)
        ENDC
        ; The game's return code (main.cpp): 0 after a quit, 20 when it could not start,
        ; 10 after any other stop.
        tst.l d6
        beq .ok
        cmp.l #20,d6
        beq .refused
        pea (_stopped,pc)
        pea TDREASON_FAILMSG
        bra .abort
.refused
        pea (_cannot,pc)
        pea TDREASON_FAILMSG
        bra .abort
.ok
        pea TDREASON_OK
        bra .abort
.readerror
        jsr (_LVOIoErr,a6)
        pea (_program,pc)
        move.l d0,-(sp)
        pea TDREASON_DOSREAD
        bra .abort
.oserror
        clr.l -(sp)
        clr.l -(sp)
        pea TDREASON_OSEMUFAIL
.abort
        move.l (_resload,pc),a2
        jmp (resload_Abort,a2)
_getcacr
        movec cacr,d0
        rte
_patches PL_START
        PL_L GETVBR_MOVEC,$70004e71 ; getVBR: movec vbr,d0 to moveq #0,d0; nop
        PL_END
_cannot dc.b "Alley Cat could not start. Check that data/AlleyCat.atr is the Alley Cat disk image named in the ReadMe. The Alley Cat icon shows the reason.",0
_stopped dc.b "Alley Cat stopped: it reached something this version does not support yet. The Alley Cat icon shows the reason; see the ReadMe.",0
        IFD MEMFREE
_memfreename dc.b "memfree",0
        ENDC
        IFD QUITAFTER
_reportname dc.b "report",0
        ENDC
_current dc.b 0
        EVEN
_oldhome dc.l 0
        IFD QUITAFTER
_report dc.l 0
_oldout dc.l 0
        ENDC
