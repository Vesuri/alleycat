#!/bin/bash
# Build the patched libatari800 and refrun into build/atari800/ (docs/reference-loop.md).
# The source tarball is pinned in manifest/tools.tsv; patches apply in tools/atari800/patches/ORDER.
set -eu

root="$(cd "$(dirname "$0")/../.." && pwd)"
out="$root/build/atari800"
name="atari800-7.2.1-src.tgz"

row="$(grep "^$name	" "$root/manifest/tools.tsv")" || { echo "build.sh: $name not in manifest/tools.tsv" >&2; exit 1; }
url="$(printf '%s\n' "$row" | cut -f2)"
sha="$(printf '%s\n' "$row" | cut -f3)"

mkdir -p "$out/dl"
tgz="$out/dl/$name"
if [ ! -f "$tgz" ]; then
	curl -fsSL -o "$tgz.part" "$url"
	mv "$tgz.part" "$tgz"
fi
got="$(shasum -a 256 "$tgz" | cut -d' ' -f1)"
if [ "$got" != "$sha" ]; then
	echo "build.sh: $tgz has SHA-256 $got, manifest says $sha" >&2
	exit 1
fi

tree="$out/atari800-7.2.1"
rm -rf "$tree"
tar -xzf "$tgz" -C "$out"
while read -r p; do
	case "$p" in ''|'#'*) continue ;; esac
	patch -s -d "$tree" -p1 < "$root/tools/atari800/patches/$p"
done < "$root/tools/atari800/patches/ORDER"

# libatari800 with the standard emulator's cycle-exact ANTIC, no R: device, no NetSIO. The
# configure script appends -Werror, which newer clang trips over (a ULONG macro redefinition
# in libatari800.h), so CFLAGS is set without it.
cflags="-g -O2 -DALLEYCAT_HOOKS"
(cd "$tree" && ./configure --target=libatari800 --disable-riodevice --disable-netsio \
	--enable-newcycleexact > "$out/configure.log" 2>&1) || { echo "build.sh: configure failed, see $out/configure.log" >&2; exit 1; }
(cd "$tree/src" && make -j8 CFLAGS="$cflags" CFLAGS_NOANSI="$cflags" libatari800.a > "$out/make.log" 2>&1) \
	|| { echo "build.sh: make failed, see $out/make.log" >&2; exit 1; }
libs="$(sed -n 's/^LIBS = //p' "$tree/src/Makefile")"

cc $cflags -DHAVE_CONFIG_H -I"$tree/src" -o "$out/refrun" "$root/tools/atari800/refrun.c" \
	"$root/tools/atari800/survey.c" "$root/tools/atari800/budget.c" "$tree/src/libatari800.a" $libs -lz
# The first line of an atari800 config file is its header. Without a config file atari800 would
# read the user's own, so refrun requires this one.
printf 'Atari 800 Emulator, Version 7.2.1 (Alley Cat refrun)\nSCREEN_SHOW_IO_ACTIVITY=0\n' > "$out/refrun.cfg"
echo "build.sh: built $out/refrun"
