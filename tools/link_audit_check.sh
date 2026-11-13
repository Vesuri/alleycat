#!/bin/bash
# The link audit's controls (make test-amiga): a clean object passes tools/link_audit.sh, and each
# plant, which differs from it by one thing the audit forbids, fails it.
# usage: link_audit_check.sh [OUTDIR]   (default tmp/link-audit)
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/tmp/link-audit}"
. "$root/amiga/env.sh"
rm -rf "$out"
mkdir -p "$out"
cd "$out" || exit 3

start='int _start(void) { return 0; }'
printf '%s\nint add(int a, int b) { return a + b; }\n' "$start" > clean.c
printf '%s\nlong mul(long a, long b) { return a * b; }\n' "$start" > mulsi3.c
printf '%s\nlong long div(long long a, long long b) { return a / b; }\n' "$start" > di3.c
printf '%s\nfloat fmul(float a, float b) { return a * b; }\n' "$start" > softfloat.c
printf 'int first(void) { return 1; }\n%s\n' "$start" > start-not-0.c
printf '%s\nlong mul(long a, long b) { return a * b; }\n' "$start" > mull-020.c
printf '%s\nint at(int *p, int i) { return p[i]; }\n' "$start" > scaled-020.c

fail=0
for c in clean mulsi3 di3 softfloat start-not-0 mull-020 scaled-020; do
	cpu=-m68000
	case "$c" in *-020) cpu=-m68020 ;; esac
	if ! m68k-amiga-elf-gcc $cpu -msoft-float -O2 -fno-inline -c -o "$c.o" "$c.c"; then
		echo "link-audit-check: FAIL compiling $c"
		fail=1
		continue
	fi
	m68k-amiga-elf-objdump --disassemble --no-show-raw-ins "$c.o" > "$c.s"
	bash "$root/tools/link_audit.sh" "$c.o" "$c.s" > "$c.log" 2>&1
	rc=$?
	if [ "$c" = clean ]; then
		[ $rc -eq 0 ] && echo "link-audit-check: ok   clean passes" ||
			{ echo "link-audit-check: FAIL clean: $(cat "$c.log")"; fail=1; }
	elif [ $rc -ne 0 ]; then
		echo "link-audit-check: ok   $c caught: $(grep FAIL "$c.log" | head -1 | sed 's/^link-audit: FAIL //')"
	else
		echo "link-audit-check: FAIL $c MISSED"
		fail=1
	fi
done
exit $fail
