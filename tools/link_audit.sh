#!/bin/bash
# The Amiga link audit (docs/amiga-build.md; AmigaXDev's port toolchain, "Link audits"), run by
# amiga/Makefile on every link. Fails on:
#   - _start not at 0 in .text (DOS enters the first byte of the first code hunk);
#   - a 32-bit multiply or divide helper, a 64-bit helper or a soft-float helper, defined or
#     referenced;
#   - a post-68000 instruction or addressing mode in the disassembly.
# usage: link_audit.sh ELF DISASSEMBLY
set -u
elf="$1"
dis="$2"
objdump="${OBJDUMP:-m68k-amiga-elf-objdump}"
fail=0
bad() { echo "link-audit: FAIL $*"; fail=1; }

syms="$("$objdump" -t "$elf")" || { echo "link-audit: cannot read $elf"; exit 1; }
start="$(printf '%s\n' "$syms" | awk '$NF == "_start" { print $1, $(NF-2) }')"
[ "$start" = "00000000 .text" ] || bad "_start is not at 0 in .text (${start:-missing})"

helpers="$(printf '%s\n' "$syms" | awk '{ print $NF }' | grep -E \
	'^__(mul|u?div|u?mod)si3$|^__(ashl|ashr|lshr|mul|u?div|u?mod|neg|cmp|ucmp)di[23]$|^__[a-z]+[sdtx]f[0-9]?$|^__[a-z]+[sdtx]f[sdtx]f[0-9]?$' \
	| sort -u | tr '\n' ' ')"
[ -z "$helpers" ] || bad "runtime helpers linked: $helpers"

# objdump's Motorola syntax. 68010 and later: movec, moves, rtd, bkpt; 68020 and later: the
# bit fields, cas, chk2, cmp2, extb, pack, unpk, callm, rtm, trapcc (not trap #n), the 32-bit
# multiply and divide, 32-bit branch, link and chk forms, scaled indexes (d0.l:4, or *4) and
# memory-indirect operands ([...]).
op=$'^ +[0-9a-f]+:\t'
post="$(grep -n -E \
	-e "${op}(bf(chg|clr|exts|extu|ffo|ins|set|tst)|cas2?|chk2|cmp2|extb|movec|moves|move16|pack|unpk|rtd|bkpt|callm|rtm)(\\.[bwl])?( |\$)" \
	-e "${op}trap(t|f|hi|ls|cc|cs|ne|eq|vc|vs|pl|mi|ge|lt|gt|le)(\\.[wl])?( |\$)" \
	-e "${op}(mul[su]|div[su]l?)\\.l " -e "${op}(bra|bsr|bhi|bls|bcc|bcs|bne|beq|bvc|bvs|bpl|bmi|bge|blt|bgt|ble|link|chk)\\.l " \
	-e "${op}.*([.][wl]:|[*])[248]" -e "${op}.*\\(\\[" \
	"$dis" | head -5)"
[ -z "$post" ] || bad "post-68000 instructions:
$post"

[ $fail -eq 0 ] && echo "link-audit: ok ($elf)"
exit $fail
