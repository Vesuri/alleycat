# Donor changes

Every file copied from a donor ([donors](donors.md)), at the commit pinned in
`manifest/donors.tsv`, and what Alley Cat changed. No code has been copied yet.

| Alley Cat | Donor | Source | Changes |
|---|---|---|---|
| `AGENTS.md` "Translator rules", "Validation scope" | Secret Weapons of the Luftwaffe | `AGENTS.md` "Standing rules", "Validation scope" | the x86 oracles become the host 6502 core and atari800; the audio-only scope names POKEY on Paula instead of FM; the chip-model scope is new; rules already in "Rules" are not repeated |
| `docs/phases.md` | Secret Weapons of the Luftwaffe | `docs/phases.md` | rewritten for the 6502, atari800 and the A500; phase 4 requires plain 68000 output and a core that faults on odd-address access |
| `docs/translation-lessons.md` | Secret Weapons of the Luftwaffe | `docs/translation-lessons.md` | G1–G8 name the Atari runtime surfaces, atari800 traces and the first slice; lessons 9–11, 14, 17, 22, 31–32, 35, 38, 40, 42, 47–49 rewritten for the 6502, the k-file image and atari800; lesson 25 turned from "replace device-bound routines" into pricing per-register entries first, since an Atari game writes its chips directly; lesson 31 replaces "never run game code inside an Amiga interrupt" with asynchronous delivery under a footprint proof, as SWOTL's `docs/irq-plan.md` and the playbook now require; lessons 50–58 added from X-Wing's `docs/port-plan.md` ("What SWOTL's history says to do differently"), without the EMS and sound-effect rows |
| `docs/translator-design.md` | Secret Weapons of the Luftwaffe | `docs/translator-design.md` | structure only (contracts, components, annotations, tests). Its x86 contract is replaced by T1–T15 for the 6502 and the 68000, each decided or open; SWOTL's D-decisions are mapped onto them |
