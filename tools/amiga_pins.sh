#!/bin/bash
# Check the Amiga build's or run's inputs against their SHA-256 pins in manifest/amiga.tsv
# (docs/amiga-build.md). Run by amiga/Makefile (build) and amiga/stage.sh (run), after
# amiga/env.sh. A run on another emulator ($FSUAE) or machine (AMIGA_SETUP other than a500)
# uses inputs the manifest does not pin: it says so, and checks the rest.
# usage: amiga_pins.sh build|run
set -u
group="$1"
root="$(cd "$(dirname "$0")/.." && pwd)"
gcc=m68k-amiga-elf-gcc
support="$(dirname "$(command -v "$gcc")")/../../support"
fail=0
while IFS="$(printf '\t')" read -r g name loc version sha; do
	case "$g" in ''|'#'*) continue ;; esac
	[ "$g" = "$group" ] || continue
	case "$loc" in
	path:*) file="$(command -v "${loc#path:}")" ;;
	gcc:*) file="$("$gcc" -print-prog-name="${loc#gcc:}")"
		case "$file" in /*) ;; *) file="$(command -v "$file")" ;; esac ;;
	support:*) file="$support/${loc#support:}" ;;
	share:*) file="${AMIGA_SHARE:-$HOME/.local/share/amiga}/${loc#share:}" ;;
	*) echo "amiga-pins: FAIL $name: unknown location $loc"; fail=1; continue ;;
	esac
	if [ "$name" = fs-uae ] && [ -n "${FSUAE:-}" ]; then
		echo "amiga-pins: unpinned emulator \$FSUAE=$FSUAE"
		continue
	fi
	if [ "$name" = kickstart ] && [ "${AMIGA_SETUP:-a500}" != a500 ]; then
		echo "amiga-pins: unpinned machine AMIGA_SETUP=$AMIGA_SETUP"
		continue
	fi
	if [ -z "$file" ] || [ ! -f "$file" ]; then
		echo "amiga-pins: FAIL $name: not found ($loc)"
		fail=1
		continue
	fi
	got="$(shasum -a 256 "$file" | cut -d' ' -f1)"
	if [ "$got" != "$sha" ]; then
		echo "amiga-pins: FAIL $name ($file): sha256 $got, pinned $sha ($version)"
		fail=1
	fi
done < "$root/manifest/amiga.tsv"
exit $fail
