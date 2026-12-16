# The boot probe (tools/amiga_boot.sh, docs/runtime.md): the translated boot from the boot
# record's entry to the game's, and the game on from there. At the first instruction of $0706
# (the state boot-loader) and of $932D (game-entry) it records the guest registers, D and I, the
# vertical blanks and RTCLOK (ALLEYCAT_STATE) and dumps the 64 KB of guest memory (a6 - $8000) to
# $dumpdir/<state>.bin, a path relative to amiga/. Then it runs to the first return from the
# game's frame wait ($7343, the RTS after RTCLOK+2 changed) and records the vertical blanks and
# RTCLOK (ALLEYCAT_RUN). There it dumps the presenter's copper list on show, its planes and its
# sprite blocks to $dumpdir/present-loading-copper.bin, -planes.bin, -own.bin and -sprites.bin, with their
# chip addresses (ALLEYCAT_PRESENT). From the title's first console poll ($748B) it breaks at each VBI
# (rt_vbi_service) and dumps the guest memory to present-title-ram.bin; the title's copper list
# and planes are dumped at the first VBI, from the sixth on, whose presenter converted nothing
# and was not preempted, with the list on show requesting 4 DLIs, 4 delivered in each of the last
# two frames (by copper interrupt or evaluated, T17), and 4 latched in the input it was built from
# (presentSwap's, the g_presentIn rt_present_cur is not: a swap after a late VBI may freeze fewer): every slot on show then comes from the memory
# dumped at that VBI's start.
# At the next vertical sync the hardware takes COP1LC. Dump that field's list for the video
# comparison, as tools/a500_tape.py does for the alley.
# Then on to the next stop (ALLEYCAT_END). A stop before game-entry records ALLEYCAT_STOP;
# reaching neither state records ALLEYCAT_NOT_<STATE>.
if $_isvoid($dumpdir)
  set $dumpdir = ".run"
end

define alleycat_state
  set $g = $a6 - 0x8000
  printf "ALLEYCAT_STATE %s a=%02x x=%02x y=%02x s=%02x d=%d i=%d vblanks=%u rtclok=%02x%02x%02x\n", $arg0, $d0 & 0xff, $d1 & 0xffff, $d2 & 0xffff, ($a4 - $g - 0x101) & 0xffff, *(unsigned char *)&G_D != 0, *(unsigned char *)&G_I != 0, *(unsigned int *)&g_vbiCount, *(unsigned char *)($g + 0x12), *(unsigned char *)($g + 0x13), *(unsigned char *)($g + 0x14)
  eval "dump binary memory %s/%s.bin %u %u", $dumpdir, $arg0, $g, $g + 0x10000
end

# the presenter (runtime.h, present.cpp asserts the offsets): PresentTarget's listPlanesChip[3]
# at 16 (each list's own planes, 3 x ownLines x 42 bytes), copperChip[3] at 40, spritesChip[3] at
# 64 (8 blocks of 484 words each), planesChip at 76 (the converted planes, 3 x kPresentPlane
# bytes, 30,240, which the lists show on the direct path, O19) and ownLines at 80; PresentStats' frames at 0, converted at 4, dlis at 10 and shown at 18; the list's DLI scanlines to
# present-<name>-dlicount.bin and -dlilines.bin
define alleycat_present
  set $shown = *(unsigned short *)((char *)&g_presentStats + 18)
  set $cop = *(unsigned int *)((char *)&g_present + 40 + 4 * $shown)
  set $planes = *(unsigned int *)((char *)&g_present + 76)
  set $own = *(unsigned int *)((char *)&g_present + 16 + 4 * $shown)
  set $spr = *(unsigned int *)((char *)&g_present + 64 + 4 * $shown)
  set $ownsize = 126 * *(unsigned short *)((char *)&g_present + 80)
  printf "ALLEYCAT_PRESENT %s copper=%u planes=%u own=%u sprites=%u frames=%u converted=%u requests=%u dlis=%u vblanks=%u\n", $arg0, $cop, $planes, $own, $spr, *(unsigned int *)&g_presentStats, *(unsigned int *)((char *)&g_presentStats + 4), *(unsigned short *)((char *)&g_presentStats + 10), *(unsigned int *)&g_dliCount + *(unsigned int *)&g_dliEvaluated, *(unsigned int *)&g_vbiCount
  eval "dump binary memory %s/present-%s-copper.bin %u %u", $dumpdir, $arg0, $cop, $cop + 8192
  eval "dump binary memory %s/present-%s-planes.bin %u %u", $dumpdir, $arg0, $planes, $planes + 30240
  eval "dump binary memory %s/present-%s-own.bin %u %u", $dumpdir, $arg0, $own, $own + $ownsize
  eval "dump binary memory %s/present-%s-sprites.bin %u %u", $dumpdir, $arg0, $spr, $spr + 7744
  # the list's DLI scanlines (present.cpp s_listDlis, s_listDli): its count, then 32 lines
  set $dl = (char *)&'(anonymous namespace)::s_listDli' + 32 * $shown
  set $dn = (char *)&'(anonymous namespace)::s_listDlis' + $shown
  eval "dump binary memory %s/present-%s-dlicount.bin %u %u", $dumpdir, $arg0, $dn, $dn + 1
  eval "dump binary memory %s/present-%s-dlilines.bin %u %u", $dumpdir, $arg0, $dl, $dl + 32
end

# the guest memory a frame is built from (rt_guest), to present-<name>-ram.bin
define alleycat_present_ram
  set $gm = *(unsigned int *)&rt_guest
  eval "dump binary memory %s/present-%s-ram.bin %u %u", $dumpdir, $arg0, $gm, $gm + 0x10000
end

define alleycat_missed
  if $pc == (long)&stop_exit
    printf "ALLEYCAT_STOP kind=%d address=%04x\n", *(unsigned short *)&rt_stop, *(unsigned short *)((char *)&rt_stop + 2)
  else
    printf "ALLEYCAT_NOT_%s pc=%#x\n", $arg0, $pc
  end
end

break *b_0706
break *g_932D
break *stop_exit
continue
if $pc == (long)&b_0706
  alleycat_state "boot-loader"
  continue
  if $pc == (long)&g_932D
    alleycat_state "game-entry"
    break *g_7343
    continue
    if $pc == (long)&g_7343
      set $g = *(unsigned char **)&rt_guest
      printf "ALLEYCAT_RUN vblanks=%u rtclok=%02x%02x%02x\n", *(unsigned int *)&g_vbiCount, *(unsigned char *)($g + 0x12), *(unsigned char *)($g + 0x13), *(unsigned char *)($g + 0x14)
      alleycat_present "loading"
      delete
      break *g_748B
      break *stop_exit
      continue
      if $pc == (long)&g_748B
        delete
        break rt_vbi_service
        break *stop_exit
        set $k = 0
        set $done = 0
        set $dprev = 0
        while $k < 120 && !$done && $pc != (long)&stop_exit
          alleycat_present_ram "title"
          set $c0 = *(unsigned int *)((char *)&g_presentStats + 4)
          set $l0 = g_vbiLate
          set $dli0 = g_dliCount + g_dliEvaluated
          continue
          if $pc != (long)&stop_exit && $k >= 6 && *(unsigned int *)((char *)&g_presentStats + 4) == $c0 && g_vbiLate == $l0 && *(unsigned short *)((char *)&g_presentStats + 10) == 4 && g_dliCount + g_dliEvaluated - $dli0 == 4 && $dprev == 4 && (rt_present_cur == &g_presentIn[0] ? g_presentIn[1] : g_presentIn[0]).dlis == 4
            set $done = 1
          end
          set $dprev = g_dliCount + g_dliEvaluated - $dli0
          set $k = $k + 1
        end
        if $done
          alleycat_present "title"
          delete
          monitor fields 1
          alleycat_present "title-video"
          eval "monitor profile 1 \"\" \"%s/present-title-field.bin\"", $dumpdir
          break *stop_exit
          continue
        end
      end
    end
    if $pc == (long)&stop_exit
      set $n = *(char **)((char *)&rt_stop + 8)
      printf "ALLEYCAT_END vblanks=%u kind=%d", *(unsigned int *)&g_vbiCount, *(unsigned short *)&rt_stop
      if $n
        printf " name=%s", $n
      end
      printf "\n"
    else
      printf "ALLEYCAT_NOT_END pc=%#x\n", $pc
    end
  else
    alleycat_missed "GAME_ENTRY"
  end
else
  alleycat_missed "BOOT_LOADER"
end
quit
