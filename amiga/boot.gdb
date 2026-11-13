# The boot probe (tools/amiga_boot.sh, docs/runtime.md): the translated boot from the boot
# record's entry to the game's, and the game on from there. At the first instruction of $0706
# (the state boot-loader) and of $932D (game-entry) it records the guest registers, D and I, the
# vertical blanks and RTCLOK (ALLEYCAT_STATE) and dumps the 64 KB of guest memory (a6 - $8000) to
# $dumpdir/<state>.bin, a path relative to amiga/. Then it runs to the first return from the
# game's frame wait ($7343, the RTS after RTCLOK+2 changed) and records the vertical blanks and
# RTCLOK (ALLEYCAT_RUN), and on to the next stop (ALLEYCAT_END). A stop before game-entry records
# ALLEYCAT_STOP; reaching neither state records ALLEYCAT_NOT_<STATE>.
if $_isvoid($dumpdir)
  set $dumpdir = ".run"
end

define alleycat_state
  set $g = $a6 - 0x8000
  printf "ALLEYCAT_STATE %s a=%02x x=%02x y=%02x s=%02x d=%d i=%d vblanks=%u rtclok=%02x%02x%02x\n", $arg0, $d0 & 0xff, $d1 & 0xffff, $d2 & 0xffff, ($a4 - $g - 0x101) & 0xffff, *(unsigned char *)&G_D != 0, *(unsigned char *)&G_I != 0, *(unsigned int *)&g_vbiCount, *(unsigned char *)($g + 0x12), *(unsigned char *)($g + 0x13), *(unsigned char *)($g + 0x14)
  eval "dump binary memory %s/%s.bin %u %u", $dumpdir, $arg0, $g, $g + 0x10000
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
      delete
      break *stop_exit
      continue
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
