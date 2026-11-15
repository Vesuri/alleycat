# Host 68000 core

The core that the 68000 differentials (`make test-m68k`, `make test-blocks`) and the whole
program on the host (`make test-host`) run generated code on ([translator
design](translator-design.md), T1 and "Tests"). It is Unicorn's M68000 model, with the checks
a 68000 makes and that model leaves out. `make test-m68k-core` proves it.

## The core

`tests/m68k_core.py`:

- **`assemble(src, out)`** is the only path code takes onto the core.
  - It runs vasm with `-m68000`, which fails the build on any 68020 form.
  - A lint first rejects any directive that would switch vasm's CPU back (`machine`,
    `mc680x0`, `cpu32`, `opt p=`, `opt cpu=`).
- **`Core`** is Unicorn's M68000 model (`UC_CPU_M68K_M68000`) through the ctypes binding
  `tests/uc.py`. Each of the following checks stops the run and names its reason in
  `Core.fault`:
  - **Odd addresses:** a memory hook catches any word or long read or write at an odd address.
    A block hook catches an odd PC. A real 68000 takes an address error (vector 3) on both.
  - **68000 instructions only:** each instruction is decoded by Capstone in 68000 mode once
    per address, before it runs. Any instruction Capstone rejects fails.
  - **68020 extension words:** Capstone's 68000 mode still decodes them as a 68020 does, and
    its address-mode names cannot tell them apart. So an indexed operand passes only if its
    68000 brief extension word (scale and bit 8 clear) is one of the instruction's extension
    words. Memory indirect always fails.
  - **Exceptions:** any exception the core raises (illegal instruction, divide by zero,
    trap) fails, with its vector number.
- **`verify_tools()`** checks vasm, the Unicorn library and Capstone's library against their
  SHA-256 pins in `manifest/m68k-core.tsv`, and Capstone's Python package against 5.0.7.

- **Program mode** (`Core(program=True)`, `make test-host`): the same checks without a hook
  on every instruction, which the whole program cannot afford.
  - The first time a translated block runs, the block hook checks every instruction in it,
    as the per-instruction check does. `blocks` counts each block's runs.
  - A stub is a hook on its own address (`add_stub`).
  - `code` makes any write into the program a fault, so the blocks checked are the code that
    runs.
  - `budget` makes a run that outruns its block count a fault.

The A500 runs plain 68000 code (O2), so every check models a fault the target makes.
Unicorn's model is used only for the instruction semantics.

## The model's gaps

All MEASURED, on Unicorn 2.1.4. The first two points are `make test-m68k-core`'s bare-model
controls; the third is the probe described in the commit that added this doc.

- The M68000 model runs an odd-address `move.w` read, `move.w` write and `move.l` read
  without an exception.
- It runs 68020 instructions: every plant written as `dc.w` below except `rtd`, which returns
  through the stack and so never reaches the end of a run. `divu.l` by zero even takes the
  divide-by-zero exception, so the model decodes it.
- The CPU model is set: reading it back returns the value written, and the ColdFire models
  (M5206, M5208, CFV4E) take exception 4 on `bfins`. The M68020 model behaves exactly as
  the M68000 model on the same probes, and a `jmp` to an odd address doesn't fault on
  either.
- Capstone's 68000 mode, by contrast, rejects 68020 opcodes, but not 68020 extension words. It
  reads `move.l (a0,d0.w*4),d1` and `move.l ([a0]),d0` as written, which a 68000 does not.
  For a brief extension word with a zero displacement, it reports a base-displacement mode
  with scale 0.
- vasm `-m68000` rejects all 15 68020 forms in the plants below.

The host run (`make test-host`) works around these; each was found with a probe there:

- N, Z, V and C are computed lazily, and a hook doesn't sync them. Neither does the end of a
  run. SR read in a hook after a `cmpi` that set Z reads `$2700`. X is exact.
- The PC register isn't synced inside a hook. `at_stub` records the hooked address in
  `Core.at`.
- When a nested `uc_emu_start` ends by `uc_emu_stop`, the outer run's code hooks never fire
  again (its block hooks still do). A nested run that reaches its end address restores them,
  so the host run ends each nested delivery with a run over two `nop`s.
- Adding a hook drops translated blocks. Dropping the running block restarts it at the PC,
  without its lazy condition codes. So every hook is added before the run.
- Two code hooks on one instruction don't keep their order around a nested run inside the
  first. MEASURED: after a delivery inside a hook on every instruction, a label's own hook
  missed its visit, and the next interrupt came a visit late. So the host run has one code hook,
  on every instruction, for the monitor and the stress run (translator design T13), and it
  dispatches the stubs and the labels the events watch itself, instead of `add_stub`'s hooks.
  MEASURED on the keys tape, two runs of each, alternated: 15.6 s and 15.5 s with a hook per
  stub and label and no monitor, 12.6 s and 12.6 s with the one hook and the monitor.
- Writing PC inside a hook makes Unicorn leave the block. `uc_context_save` and
  `uc_context_restore` around a nested run keep the lazy condition codes.

## The proof

`tests/m68k_core_check.py` (`make test-m68k-core`, about 6 s) first checks the tool pins.
Then:

- **Bare-model controls:** Unicorn's M68000 model, with no checks, runs 3 odd-address
  accesses and 14 of the 68020 encodings to the end. This shows the core's own checks are
  the ones that fail them. If Unicorn ever starts faulting by itself, these controls fail, and this doc needs
  re-measuring.
- **Controls:** each must run clean through every check:
  - a 68000 program covering moves, BCD, the stack, `movem`, `dbra`, a subroutine and
    `movep`, which must end with the expected registers;
  - byte accesses at odd addresses, and a long at an address 2 mod 4;
  - a corpus of 113 68000 forms, every addressing mode included. Each must assemble with
    `-m68000` and pass the instruction check.
- **Plants:** each must stop with its named reason.
- **Program mode:** the controls and plants again on a program-mode core, each control's
  blocks counted. Two plants of its own: a write into the code, and a loop that outruns the
  block budget.

| Plant | Caught by |
|---|---|
| odd `move.w` read, odd `move.w` write, odd `move.l` read, odd `addq.w` to memory, an odd indexed word | the memory hook |
| `jmp` to an odd address | the block hook |
| an odd stack pointer under `bsr` | the memory hook (a 4-byte write) |
| `illegal`, `divu.w` by zero | the exception hook |
| `bfins` under `machine 68020`, and under `opt p=68020` | the directive lint |
| `bfins`, `extb.l`, `muls.l`, `divu.l`, `bra.l`, `rtd`, `move ccr`, `tst.l` an, `cas`, `movec`, a scaled index, a scaled PC index, memory indirect, a full-format index with and without a displacement | vasm `-m68000` as source, and the instruction check when written as `dc.w` |

MEASURED result: 62 of 62 checks pass: 17 bare-model controls, 4 controls and 41 plants.
The tool pins are checked first and are not counted.

Each check is load-bearing (MEASURED, by hand when this doc was added):
- With the instruction check off, the `dc.w` plants are not caught.
- With the brief-word test rejecting every index, the 68000 program and 11 forms of the
  corpus fail.
- With the lint off, the two directive plants pass vasm and are only caught at run time.

The bare-model controls stand in for switching the memory and block hooks off.

## Not covered

- An index word whose 68000 reading equals another extension word of the same instruction
  passes the instruction check. vasm still rejects such an instruction's source form.
- Bus errors, cycle timing and the 68000's prefetch are not modelled. Generated code has no
  self-modifying 68000 code (T12 rewrites guest operands, not host instructions).
- `move from SR` is privileged on the 68010 and later, but not on the 68000. The core runs
  supervisor code only, so this difference never comes up.
