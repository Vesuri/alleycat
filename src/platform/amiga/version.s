| The AmigaDOS version string (docs/release.md), after Revs's src/platform/amiga/version.s.
| AmigaDOS Version, Installer's getversion and the release audit find it by scanning the file for
| "$VER: ", so nothing references it, and the section carries SHF_GNU_RETAIN ("R") to stay through
| --gc-sections. The version and its date are also in whdload/AlleyCatSlave.s, release/Install
| and release/ReadMe; tools/check_release.py checks that they agree with VERSION.
	.section .rodata.version,"aR"
	.balign 2
	.asciz "$VER: AlleyCat 0.3 (08.12.2026)"
	.balign 2
