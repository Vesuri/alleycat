# 6502 oracle

The host 6502 core that every semantics test runs against: atari800's own `cpu.c`, the code
the reference runs, built as a host library. `make oracle` builds it, and `make test-oracle`
runs its one-time cross-check against perfect6502 and Klaus Dormann's tests as a gate, with
controls.

## The core

`tools/oracle/build.sh` compiles `cpu.c` from the reference's tree. That tree is what
`tools/atari800/build.sh` leaves: the pinned 7.2.1 source, the ALLEYCAT patches and the
configure run. The flags are the reference's, so the oracle runs the same code as refrun.
`tools/oracle/a8cpu.c` supplies what `cpu.c` links against:
- a flat 64 KB of RAM;
- ANTIC's cycle counter, which `cpu.c` counts cycles in;
- loud stops for the hardware, escape and state-save calls, which an instruction test never
  reaches.

The products, in `build/oracle/`:
- `liba8cpu.a` and `liba8cpu.dylib`, the latter for ctypes (item 9);
- `cross`, the differential;
- `klaus`, the test runner.

The interface (`tools/oracle/a8cpu.h`):

| Call | What |
|---|---|
| `a8_mem()` | the 64 KB of guest memory, all RAM |
| `a8_step(regs, &cycles)` | one instruction from the given registers; the registers are updated, and the result is the instruction's cycles (the core's own count, page-crossing and branch penalties included) |
| `a8_hardware(addr, on)` | marks an address so that any access to it stops the step (`A8_HARDWARE`); `a8_last_hardware` gives the address and the value written (−1 for a read) |
| `a8_sabotage(kind)` | the controls: one wrong flag in the result |

BRK runs as the 6502's BRK (`libatari800_continue_on_brk`). A crashing opcode returns
`A8_CIM`.

**Not covered:** the step is the CPU alone. The machine around it is out of scope:
- interrupt entry (`CPU_NMI`, the IRQ check);
- ANTIC's cycle stealing and WSYNC;
- the extra write a read-modify-write instruction makes to a chip register, which
  `cpu.c` makes only for hardware addresses.

The whole-game lockstep (item 14) checks those against atari800 itself.

## The inputs

The cross-check uses what Revs carries ([donors](donors.md)), fetched file by file from the
upstreams at the commits Revs's b2 clone holds. `manifest/oracle.tsv` pins each file by URL
(the commit is in it) and SHA-256, and `tools/oracle/build.sh` checks each one before use.

| Input | From | What |
|---|---|---|
| perfect6502 | `tom-seddon/perfect6502`, at the commit b2 pins as its submodule | the NMOS 6502 netlist from visual6502 (`netlist_6502.h`) and its switch-level simulator (`netlist_sim.c`) |
| `6502.bin` | `tom-seddon/b2`, `etc/6502_65C02_functional_tests/`, at the commit Revs's clone holds | Klaus Dormann's functional test, b2's build: every documented opcode and addressing mode; it stores 0 at `$FF00` on success |
| `d0.bin` | the same | Klaus Dormann's decimal test for the NMOS 6502: every ADC and SBC in decimal mode, over all 256 × 256 operands and both carries, invalid digits included; A, N, V, Z and C are checked against the NMOS behaviour, and the result is stored at `$FF00` |

`tools/oracle/p6502.c` drives the netlist one instruction at a time. Its bus and register
reads are copied from perfect6502's `perfect6502.c` ([donor changes](donor-changes.md)).

## The cross-check

`make test-oracle` (`tools/oracle/check.sh`, reports in `tmp/oracle/`):

| Step | What | Passes when |
|---|---|---|
| 1 | the Klaus functional test on the core | it stores 0 at `$FF00` (no trap: a jump to itself) |
| 2 | the Klaus decimal test on the core | it stores 0 at `$FF00` |
| 3 | the differential against perfect6502 over the decoder's 153 opcodes | every case agrees, or is the modelled deviation below |
| 4–7 | the controls | each sabotage fails the differential and its Klaus test |

**Opcodes:** the differential takes its opcodes from the decoder (`python3 -m translator.decode
--table`): the 151 documented ones plus LAX abs and LAX abs,Y. `make static-map-check` holds
every executed and every static instruction of both images to that table, so the
cross-check covers every opcode the game executes.

**Cases:** 400 per opcode by default. Each case has:
- random A, X, Y, S and P;
- a random 64 KB;
- the instruction at a random address.

Every third case is a boundary variant of the instruction's mode:

| Variant | Mode | What |
|---|---|---|
| `page`, `nopage` | `abs,X`, `abs,Y`, `(zp),Y`, branches | the index or the branch crosses a page, or does not |
| `zpwrap` | `zp,X`, `zp,Y` | the index wraps in page zero |
| `ptrwrap` | `(zp,X)`, `(zp),Y` | the pointer is at `$00FF` |
| `indwrap` | `JMP (abs)` | `JMP ($xxFF)` |
| `stackwrap` | stack instructions | S is `$00`, `$01`, `$02`, `$FE` or `$FF` |
| `bcd` | ADC, SBC | D set, with A and the immediate at digit edges, invalid digits included |
| `taken` | branches | the condition holds, forwards or backwards |
| `equal` | CMP, CPX, CPY (immediate, zero page, absolute) | the register equals the operand |

Both cores run each case from the same state. The check compares:
- A, X, Y and S;
- P's N, V, D, I, Z and C;
- the PC and the cycles;
- all 64 KB of memory.

**Driving the netlist:** the netlist has no way to write its registers, so `p6502.c` loads
them by running a setup program that it serves from an overlay at each opcode fetch (the
SYNC pin). It then serves the instruction from the case's memory and counts its cycles up to
the next fetch. It serves that next opcode as NOP, so that the instruction's last register
write completes, and reads the registers at the fetch after it.

## The deviation

MEASURED: atari800's core differs from the netlist in one way.
- **Where:** the high byte of a `(zp,X)` or `(zp),Y` pointer at `$00FF`. `cpu.c` is built
  without `WRAP_ZPAGE`, so it reads that byte from `$0100`; the 6502 wraps to `$0000`.
- **How the check counts it:** the differential treats a mismatch as this deviation only if
  perfect6502, rerun with `$0000` holding `$0100`'s byte, then agrees with atari800 everywhere
  except `$0000`.
- **Positive control:** every one of the 16 indirect opcodes must reproduce it.
- **Anything else** that differs fails the check.

DERIVED, `make static-map-check`: nothing the game runs reaches it. Neither image has a
`(zp,X)`, no `(zp),Y` has its pointer at `$00FF`, no code write lands in a `(zp),Y` operand,
and no traced opcode write makes an indirect instruction. The control `zp-wrap` counts every
`(zp),Y` as a pointer at `$00FF`, and the check must then fail on all 101 of them.

So the translator follows the 6502 (T5), and the reference never shows the difference.
The semantics differential (item 9) applies the same model to its `(zp,X)` and `(zp),Y` cases
at `$00FF`.

## Results

MEASURED (`make test-oracle`, 400 cases per opcode):

| Check | Result |
|---|---|
| Klaus functional test | pass: 30,646,116 instructions, 96,090,057 cycles |
| Klaus decimal test (NMOS) | pass: 17,609,916 instructions, 53,953,829 cycles |
| differential | 153 opcodes, 61,200 cases; 1,172 mismatches, all the zp-pointer-wrap deviation (reproduced on 16 of 16 indirect opcodes), none unexplained |

The cycles agree in every case, page-crossing and branch penalties included. So the core's
cycle counts are the 6502's, and the static 6502 cycle counts the pacing needs (item 16) can
come from the oracle.

| Control | The sabotage | The differential | The Klaus test |
|---|---|---|---|
| `cmp-c` | CMP #imm with A equal to the operand clears C | fails | the functional test fails |
| `bcd-v` | decimal ADC inverts V | fails | the decimal test fails |
