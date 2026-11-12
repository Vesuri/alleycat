#!/bin/bash
# Build the 6502 oracle into build/oracle/ (docs/cpu-oracle.md): atari800's cpu.c from the
# reference's tree (tools/atari800/build.sh) with the reference's flags, as liba8cpu.a and
# liba8cpu.dylib, plus the cross-check against perfect6502 and the Klaus Dormann runner. The
# perfect6502 sources and the test binaries are fetched by the rows of manifest/oracle.tsv
# and checked against their SHA-256.
set -eu

root="$(cd "$(dirname "$0")/../.." && pwd)"
tree="$root/build/atari800/atari800-7.2.1/src"
out="$root/build/oracle"
src="$root/tools/oracle"

if [ ! -f "$tree/config.h" ]; then
	echo "oracle/build.sh: $tree/config.h missing; run make atari800 first" >&2
	exit 1
fi

mkdir -p "$out/dl"
while IFS='	' read -r name url sha; do
	case "$name" in ''|'#'*) continue ;; esac
	f="$out/dl/$name"
	if [ ! -f "$f" ]; then
		curl -fsSL -o "$f.part" "$url"
		mv "$f.part" "$f"
	fi
	got="$(shasum -a 256 "$f" | cut -d' ' -f1)"
	if [ "$got" != "$sha" ]; then
		echo "oracle/build.sh: $f has SHA-256 $got, manifest says $sha" >&2
		exit 1
	fi
done < "$root/manifest/oracle.tsv"

# The reference's flags (tools/atari800/build.sh)
cflags="-g -O2 -DALLEYCAT_HOOKS"
cc $cflags -DHAVE_CONFIG_H -I"$tree" -c "$tree/cpu.c" -o "$out/cpu.o"
cc $cflags -DHAVE_CONFIG_H -I"$tree" -Wall -c "$src/a8cpu.c" -o "$out/a8cpu.o"
rm -f "$out/liba8cpu.a"
ar rcs "$out/liba8cpu.a" "$out/cpu.o" "$out/a8cpu.o"
cc -dynamiclib -o "$out/liba8cpu.dylib" "$out/cpu.o" "$out/a8cpu.o"

cc -O2 -w -I"$out/dl" -c "$out/dl/netlist_sim.c" -o "$out/netlist_sim.o"
cc -O2 -Wall -Wno-unused-function -I"$out/dl" -I"$src" -c "$src/p6502.c" -o "$out/p6502.o"
cc -O2 -Wall -I"$src" -o "$out/cross" "$src/cross.c" "$out/p6502.o" "$out/netlist_sim.o" "$out/liba8cpu.a"
cc -O2 -Wall -I"$src" -o "$out/klaus" "$src/klaus.c" "$out/liba8cpu.a"
echo "oracle/build.sh: built $out/liba8cpu.a, liba8cpu.dylib, cross, klaus"
