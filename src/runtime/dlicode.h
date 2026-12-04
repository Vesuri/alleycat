// A cached DLI's replay as 68000 code (docs/runtime.md, "The cache"): dlieval.cpp writes it into
// the entry at the entry's first replay whose reads find their bytes, entries.s's REPLAY calls
// it. Built for the host too, for the tests that run the code on the host 68000 core
// (tests/dli_replay_diff.py, tests/dli_run_diff.py).
#pragma once
// uint8_t and the rest: from the framework's SASCCompat.h on the Amiga (runtime.h), from
// stdint.h for the host (-include)

// The code, called at its byte 4 (its miss before it) with a0 rt_chip_latch, a1 the
// PresentInput and d2 its steps (nsteps):
//  - each read compared with its byte (cmpi.b #v,addr), then the steps' room (the input's steps
//    and the entry's at most kDliCodeSteps); a miss returns d0 0 and Z set, nothing changed;
//  - else the steps appended after the input's (move.l #step,(a2)+) and its nsteps set, each
//    register and value into the latch and the input's registers, its `at` set, the stores
//    made in order; d0 -1, Z clear. A store of kind 0 stores its byte; one of a RANDOM kind
//    (kDliRandom...) stores RANDOM as `random` returns it now, alone or combined with its byte
//    by AND, ORA or EOR.
// d0 and a2 changed, every other register kept. (The noted steps are the caller's.)
const int kDliCodeSteps = 1536;         // runtime.h kPresentDliSteps
const int kDliCodeRegs = 0x50;          // PresentInput's offsets (dlieval.cpp checks them)
const int kDliCodeStep = 0x160;
const int kDliCodeNsteps = 0x1960;
const int kDliCodeAt = 0x1962;
// a store's kind, as the handler's code logs it (translator/emit.py RANDOM_KIND): its byte, or
// RANDOM alone, AND, ORA or EOR its byte
const uint8_t kDliRandomAlone = 1, kDliRandomAnd = 2, kDliRandomOr = 3, kDliRandomEor = 4;

// The code's bytes for nr reads, nst stores of a byte, nrs of RANDOM, ns steps and nw writes,
// at most.
constexpr int dliCodeBytes(int nr, int nst, int nrs, int ns, int nw)
{
    return 4 + 12 * nr + (ns ? 26 + 6 * ns : 0) + 12 * nw + 6 + 8 * nst + 24 * nrs + 4;
}

// The code of an entry not yet written (dlieval.cpp's fill), 14 bytes: the miss, then at its
// byte 4 `lea entry(pc),a2` (the entry `off` bytes before the code) and `jmp target`
// (entries.s's rt_dli_code, which compares the reads and has the code written at a hit).
extern "C" void dliCodeLater(uint8_t* out, int off, uint32_t target);

// The code into out (at most max bytes, big-endian 68000 words): its size, 0 if it does not fit.
// rp and sp are the bytes' 68000 addresses; step holds each step's 4 bytes as a big-endian long;
// write is register, value pairs; sk each store's kind; random the address of the C function
// that reads RANDOM (clock.cpp's rt_dli_random: d0 its byte, d1, a0 and a1 not kept).
extern "C" int dliCode(uint8_t* out, int max, const uint32_t* rp, const uint8_t* rv, int nr,
                       const uint32_t* step, int ns, const uint8_t* write, int nw,
                       uint16_t at, const uint32_t* sp, const uint8_t* sv, const uint8_t* sk,
                       int nst, uint32_t random);
