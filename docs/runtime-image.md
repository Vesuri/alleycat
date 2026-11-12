# Runtime image

The program that runs is not the file on the disk: a k-file loader in the boot sectors reads a
binary-load stream, and its run address moves most of it down by four pages. `make test-image`
(`tools/test_image.sh`, `tools/runtime_image.py`) rebuilds the RAM at the game's entry from the
ATR alone and proves it against the reference. Names are in `disasm/symbols.csv`.

## The boot loader (`$0700–$087F`)

MEASURED (`make test-image`: the model below equals the reference, and its execution counts
equal `coverage.bin` at nine loader sites):

- The OS loads the three boot sectors to `$0700` and enters `$0706`, which jumps to `$0714`.
  The loader never returns to the OS.
- `$0714` writes `$6B` to the first byte of the OS screen (SAVMSC) and requires the stream to
  start with `$FFFF`.
- The first segment's start becomes RUNAD (`$02E0`), as DOS does, and INITAD is cleared.
  After each segment the loader calls INITAD if it is non-zero (`$076F`, a JSR whose operand it
  patches) and clears it; no segment sets it, and `$076F` never runs.
- Headers after the first may start with `$FFFF`. The stream has two: at its start and before
  the second segment.
- **The stream ends at a byte count.** The 24-bit count at `$0709–$070B` (`$007F52`, 32,594
  bytes) is decremented per byte read. At zero the byte reader sets the end flag (`$087A`) and
  returns carry set; the loader then stops at the next header. 32,594 bytes is exactly the end
  of the 155 segments, so the 46 trailing bytes on the disk (a header for `$A5D2–$DD01`) are
  never read.
- Sectors are read one at a time through SIOV (`$E459`) with the DCB at `$0300`: `D1:`, read,
  128 bytes to `$0880`, timeout `$1F`. They run from 4 to 258; 255 reads, no SIO error.
- A stream that ends inside a segment, a missing `$FFFF` or an SIO error status (≥ 2) goes to
  `$070D`, which sets COLOR2 to `$46` and hangs (DERIVED; never runs).
- The exit (`$078A`) clears `$80–$83` and sets DOSVEC and DOSINI to RUNAD, so a RESET re-enters
  `$0400`. It also sets BOOT? to 1 and COLDST to 0, and jumps through RUNAD to `$0400` with A=0,
  X the last stream byte and Y=1.

## The mover (`$0400–$0449`)

MEASURED, as above:

- It copies `$1F00–$A3FF` to `$1B00–$9FFF` byte by byte, ascending (32,497 bytes change).
  `$A000–$A3FF` keep their loaded contents.
- It stores ROWCRS `$54` := `$60`, `$80` in each byte of `$0300–$037F` (over the DCB), SDMCTL
  := `$3E` and VTIMR1's high byte `$0207` := `$E0`.
- It writes PMBASE `$A0`, GRACTL `$03` and SKCTL `$03` to the chips, then jumps to `$932D` with
  A=`$E0`, X=0, Y=0.

## The check

`tools/runtime_image.py ATR REFDIR [--sabotage NAME]` reads the refrun dumps of three states
(`reference/states.txt`):

| State | Reached | NTSC frame | PAL frame |
|---|---|---|---|
| `boot-loader` | the first execution of `$0706` | 36 | 30 |
| `mover` | the first execution of `$0400`, after `boot-loader` | 1281 | 1074 |
| `game-entry` | the first execution of `$932D` | 1302 | 1092 |

- The `boot-loader` RAM is the base: the OS's cold start and the boot sectors, which the tool
  checks against the ATR.
- **Stage 1** applies the loader's semantics: every store it makes, including its JSR return
  addresses, and SIOV's contract for a disk read (the sector into DBUF, DSTATS `$01`). The
  result must equal the `mover` RAM and registers.
- **Stage 2** applies the mover to the stage 1 result; it must equal the `game-entry` RAM and
  registers.
- The tool compares the 48 KB of RAM. A differing byte passes only if it lies in a named OS
  range and the dump's `writer.bin` ([reference loop](reference-loop.md)) shows it was last
  written by OS ROM code or an interrupt entry push. Anything else is a failure.
- A stream the model does not implement (an INITAD, a short stream, an SIO error) is a named
  stop, not a pass.

The named OS ranges, all MEASURED as written by the OS ROM (writer PCs in `$E71D–$EBC4`) or
by an NMI push, on NTSC and PAL:

| Range | Reason |
|---|---|
| `$0013–$0014` | RTCLOK+1, +2: the frame counter the VBI advances |
| `$0031–$0035` | CHKSUM, BUFRLO/HI, BFENLO/HI: SIO's checksum and buffer pointers |
| `$004D` | ATRACT: the attract-mode counter the VBI advances |
| `$0100–$01FB` | the stack at and below S (`$FB` at `$0706`, `$0400` and `$932D`): SIO's calls and the VBI and serial interrupt frames |
| `$0218–$0219` | CDTMV1: SIO's timeout, set by SIO and counted down by the VBI |
| `$023C–$023D` | CAUX1–2: the sector number in SIO's command frame |
| `$0318` | STACKP: the stack pointer SIO saves |

`make test-image` runs the reference to the three states in NTSC and in PAL and checks both.
Then it runs four controls, each of which must fail:

| Sabotage | Model error | Caught by |
|---|---|---|
| `count+1` | one more stream byte | the loader's variables, X and the execution counts |
| `sector-off-by-one` | each read returns the next sector | a stop: no `$FFFF` at the start |
| `no-move` | the mover's copy left out | 32,497 bytes in `$1B00–$9FFF` |
| `no-push` | the loader's return addresses left out | the writer rule: they lie in the stack range but were written by the loader |
