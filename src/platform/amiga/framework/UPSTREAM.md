# Framework upstream

The dA JoRMaS framework, copied unchanged from AmigaXDev's canonical tree (`$AMIGA_FRAMEWORK`,
installed from `share/framework/`) at AmigaXDev commit `6aba6811a937`. Compare with it and take
fixes from it with `python3 -m amigaxdev.framework diff "Alley Cat"`, run from the directory
above this repository. The copy keeps the neutral `DAJ_`/`daj_` prefixes.

Classes: `AmigaHardware`, `Bitmap`, `CopperList`, `Palette`, `Sprite`, `Util`, with
`AmigaHardwareAssembler.s`, `BitmapAssembler.s`, `CopperListAssembler.s` and `UtilAssembler.s`.
`Palette24Bit` is AGA-only, but `AmigaHardware.cpp` and `CopperList.cpp` include and call it, so
it stays. Support files: `SASCCompat.h`, `compat-include/`, `daj_math.h`.

Left out: the canonical `README.md` (its contents are this file's source), the production
and part classes and the module player, which the canonical tree does not carry either.

Local changes: `AmigaHardware.h` defines `BLITTER_QUEUE_SIZE` only where the build has not.
`amiga/Makefile` sets it to 64 words: the port queues no blit, and the canonical 12,000 words
(24 KB) left the A500 setup's slow memory too little room for the runtime's BSS.
