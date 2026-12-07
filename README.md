# Alley Cat — Amiga

An unofficial Amiga port of *Alley Cat*, Bill Williams' 1983 game for the Atari 8-bit,
published by Synapse Software.

You are an alley cat. Climb the fences, the trash cans and the clotheslines below the
apartment building, and leap in through an open window. Each room is a challenge of its own:
the mice in the giant cheese, the sleeping dogs and their bowls, the birdcage, the fishbowl
with its electric eels, the bookshelf. Win a room and you go on to the hearts screen, where
Felicia waits at the top.

The port runs the original game's own code: its 6502 program is translated to 68000 assembly,
and the Atari's display, sound and input are recreated on the Amiga's custom chips. It is
not an emulator, and no Atari code or data ships with it.

> **Pre-alpha, version 0.2.** The game boots from your disk image and plays from the title
> through the alley and the rooms to game over, with joystick and sound, on a fast Amiga. It is
> still far too slow for an A500.

## Requirements

- A fast Amiga: developed and tested on an emulated **A1200 with a 50 MHz 68030**
  (Kickstart 3.1, 2 MB Chip RAM, 8 MB Fast RAM)
- The target is an **A500 with 1 MB**, which the port does not reach yet
- PAL or NTSC: on an NTSC display the game and its music run at the original's speed; on PAL
  they run at 5/6 of it, as on a PAL Atari
- Your own copy of the original disk image (below)
- For the WHDLoad start: WHDLoad 17 or newer, and a Kickstart 3.1 image with its `.RTB` file
  (`kick40068.A1200`, `kick40068.A4000` or `kick40063.A600`) in `Devs:Kickstarts`

## Installing

Download `AlleyCat-0.2.lha` from the [releases](https://github.com/Vesuri/alleycat/releases),
unpack it, and run the **Install** icon in the `Alley Cat Install` drawer. It shows the
ReadMe, asks where to install, and asks for your disk image: the game itself checks the file,
and the installer copies it into the game's drawer. The installed `Alley Cat` drawer has two
icons:

| Icon | Starts |
|---|---|
| **Alley Cat** | the game directly, from Workbench |
| **Alley Cat (WHDLoad)** | the game under WHDLoad |

From a Shell, `cd` to the drawer's `data` drawer and run `AlleyCat`. Without the installer, put
your disk image beside the `AlleyCat` executable as **`AlleyCat.atr`**. The program checks the
image before it takes over the display. A missing or different image ends it with a message (a
requester from Workbench) and AmigaDOS return code 20.

### The disk image

This project ships **no** original game data. You need the Atari 8-bit disk of *Alley Cat*
(Synapse Software, 1983) as an ATR image. The program verifies it, so only this exact image
works:

| | |
|---|---|
| File | `Alley_Cat_1983_Synapse_Software_US_k_file.atr` |
| SHA-256 | `36d0b662bb2b068a18c26d4f903438d549a4635c3251fcbe04d3c1ae427b24a6` |

```sh
shasum -a 256 AlleyCat.atr   # must print 36d0b662...24a6
```

Obtaining the image is your responsibility and subject to the copyright of the original work.

## Controls

| Control | Action |
|---|---|
| **Joystick** (port 2) | Move and jump, as on the Atari |
| **Fire** | Start the game from the title |
| **F1** / **F2** / **F3** | The Atari's START / SELECT / OPTION |
| **Space** | Pause / resume |
| **Left mouse button** | Quit — ⚠ immediately, with no confirmation, at any point |
| **F10** | Quit, under WHDLoad |

The rest of the keyboard is the Atari's, key for key.

## Building

The build needs the shared Amiga environment from AmigaXDev (`make setup` and
`make brew-extras` there), which installs the Amiga toolchain, FS-UAE and atari800. Then:

```sh
make fetch     # the original disk into ref/ (ignored), checked against its hash
make gen       # translate the game's 6502 code to 68000 assembly
make amiga     # amiga/out/AlleyCat
```

`AMIGA_SETUP=a1200-030 amiga/run.sh` runs the build under FS-UAE, with the disk image from
`ref/` (`NTSC=1` for an NTSC Amiga). `make release` builds the release archive,
`dist/AlleyCat-0.2.lha`, from a clean tree.

## How it was done

The game's 6502 code, loaded from the disk as the Atari does, was mapped instruction by
instruction and translated offline to 68000 assembly by a static translator built on the one
from the Secret Weapons of the Luftwaffe port. No game routine is rewritten by hand: what the
translator cannot prove, it refuses.

The Atari around the code is the hand-written part, much of it from the Rescue on Fractalus!
port. Display lists become copper lists, and the display-list interrupts become copper colour
changes evaluated from the translated handlers. Players and missiles become sprites, ANTIC's
character modes become bitplanes, and POKEY plays on Paula. The Atari OS services the game
calls are reimplemented, checked against the OS ROM.

Everything is checked against the original running under atari800: the translated code
instruction by instruction on host 6502 and 68000 cores, the whole game in lockstep with
recorded play, and the Amiga's frames pixel by pixel against atari800's.

## Credits

*Alley Cat* was designed and programmed by Bill Williams and published by Synapse Software in
1983.

This port is an unofficial, non-commercial fan project, not affiliated with or endorsed by the
original authors or publishers.

Developer documentation lives in [`AGENTS.md`](AGENTS.md) and [`docs/`](docs/); start with
[`docs/open-work.md`](docs/open-work.md).
