# diag_run.sh's default probe: the program reaches main and main returns into _start.
# Records: ALLEYCAT_MAIN (at main's first instruction), ALLEYCAT_RETURNED (at the return
# address main was entered with, with main's return code). Anything else, or neither, fails.
break *main
continue
if $pc == (long)&main
  printf "ALLEYCAT_MAIN pc=%#x\n", $pc
  set $ret = *(long *)$sp
  tbreak *$ret
  continue
  if $pc == $ret
    printf "ALLEYCAT_RETURNED pc=%#x d0=%d\n", $pc, $d0
  else
    printf "ALLEYCAT_NOT_RETURNED pc=%#x\n", $pc
  end
else
  printf "ALLEYCAT_NO_MAIN pc=%#x\n", $pc
end
quit
