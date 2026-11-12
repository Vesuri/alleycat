# Open work

The only work queue. Remove an item in the commit that completes it.

1. **Copy the translator method (P0).** Copy Secret Weapons of the Luftwaffe's standing
   translator rules, guardrails, `docs/translator-design.md` and `docs/translation-lessons.md`
   from the pinned commit, after checking X-Wing's and Wing Commander 2's adaptations
   ([donors](donors.md)). Rewrite every x86 statement for the 6502 and the 68000; mark what
   is not yet settled. Accept: `AGENTS.md` carries the rules; the design doc states the
   register, memory, flag and interrupt contracts as open or decided; `docs/donor-changes.md`
   lists what was copied.
2. **Atari reference loop (phase 1).** A tool that boots a disposable copy of the ATR under
   atari800 headlessly with fixed input, stops at named states with a distinct reason, and
   writes RAM, registers and a frame (AmigaXDev's `docs/reference/validation-harness.md`; Rescue on Fractalus's
   atari800 practice in [donors](donors.md)). Accept: one command reaches the title and the
   first playable screen reproducibly; the RAM at the game's entry is reproduced by an
   independent load of the binary-load stream (`docs/source-inventory.md`).
3. **Measure the busy share per frame** on the reference (design.md, feasibility risk), and
   whether the game uses decimal mode, undocumented opcodes and OS ROM routines. Accept:
   MEASURED figures in `docs/source-inventory.md`, and owner decisions O6/O7 raised.
4. **Choose and pin the host 6502 oracle** for gate 3. Accept: pinned in `manifest/`, built by
   a make target, and a sabotage shows the differential failing on a wrong flag.
5. **Inventory Rescue on Fractalus's chip models** for copying (O4): which functions are
   generic Atari chip behaviour and which are Rescue on Fractalus scene code. Accept: a table in
   `docs/donor-changes.md` per function, with its tests.
6. **Scaffold the builds** (AmigaXDev new-port playbook §6): framework subset from
   `$AMIGA_FRAMEWORK`, `amiga/Makefile`, `run.sh`, `debug.sh`, `diag_run.sh` on
   `$FSUAE_COMMON`. Accept: an empty host program and an empty Amiga executable that
   `./run.sh` boots and quits cleanly on the A500 setup.
