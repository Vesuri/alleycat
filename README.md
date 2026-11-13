# Alley Cat for the Amiga

A port of *Alley Cat* (Synapse Software, 1983) from the Atari 8-bit to the Amiga 500, made by
translating the original 6502 code to 68000 assembly. No game data is in this repository; the
port uses your own copy of the original.

Status: phase 6. The translated boot runs on the Amiga from your ATR to the game's entry, and
the game runs on with its VBI, its display-list interrupts and its guest clock. The loading
screen and the title show; players and missiles, sound and input are not there yet.

## The original

| File | SHA-256 |
|---|---|
| `Alley_Cat_1983_Synapse_Software_US_k_file.atr` | `36d0b662bb2b068a18c26d4f903438d549a4635c3251fcbe04d3c1ae427b24a6` |

```sh
make fetch     # download into ref/ (ignored)
make inspect   # verify the hash and print the header and boot record
```

## Requirements

The shared Amiga environment from AmigaXDev (`make setup` and `make brew-extras` there),
which installs atari800 and the Amiga toolchain.
