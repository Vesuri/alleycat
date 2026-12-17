// A cached DLI's replay as 68000 code (dlicode.h).

#include "dlicode.h"

namespace {

// Words and longs into the code, big-endian: stored whole on the 68000 (even addresses), byte by
// byte on a little-endian host.
#if defined(__BYTE_ORDER__) && __BYTE_ORDER__ == __ORDER_BIG_ENDIAN__
typedef uint16_t __attribute__((may_alias)) Word;
typedef uint32_t __attribute__((may_alias)) Long;
inline uint8_t* w(uint8_t* p, uint16_t v)
{
    *(Word*)p = v;
    return p + 2;
}
inline uint8_t* l(uint8_t* p, uint32_t v)
{
    *(Long*)p = v;
    return p + 4;
}
#else
inline uint8_t* w(uint8_t* p, uint16_t v)
{
    p[0] = (uint8_t)(v >> 8);
    p[1] = (uint8_t)v;
    return p + 2;
}
inline uint8_t* l(uint8_t* p, uint32_t v)
{
    return w(w(p, (uint16_t)(v >> 16)), (uint16_t)v);
}
#endif

// A branch at p to the miss at the code's start (op $66 bne, $62 bhi): short when it reaches.
inline uint8_t* miss(uint8_t* p, const uint8_t* code, uint16_t op)
{
    int d = (int)(code - (p + 2));
    if (d >= -128)
        return w(p, (uint16_t)(op << 8 | (uint8_t)d));
    return w(w(p, (uint16_t)(op << 8)), (uint16_t)d);
}

}  // namespace

void dliCodeLater(uint8_t* out, int off, uint32_t target)
{
    uint8_t* p = l(out, 0x70004E75);    // the miss: moveq #0,d0; rts
    p = l(p, 0x45FA0000 | (uint16_t)-(off + 6));                // lea entry(pc),a2
    p = w(p, 0x4EF9);                   // jmp target
    l(p, target);
}

int dliCode(uint8_t* out, int max, const uint32_t* rp, const uint8_t* rv, int nr,
            const uint32_t* step, int ns, const uint8_t* write, int nw, uint16_t at,
            const uint32_t* sp, const uint8_t* sv, const uint8_t* sk, int nst, uint32_t random,
            const uint8_t* noted, int nn)
{
    int nrs = 0;
    for (int i = 0; i < nst; i++)
        if (sk[i])
            nrs++;
    if (dliCodeBytes(nr, nst - nrs, nrs, ns, nw, nn) > max)
        return 0;
    uint8_t* p = l(out, 0x70004E75);    // the miss: moveq #0,d0; rts
    for (int i = 0; i < nr; i++) {
        p = l(p, 0x0C390000 | rv[i]);   // cmpi.b #v,addr.l
        p = l(p, rp[i]);
        p = miss(p, out, 0x66);         // bne
    }
    if (ns) {
        p = l(p, 0xB47C0000 | (uint16_t)(kDliCodeSteps - ns));  // cmp.w #room,d2
        p = miss(p, out, 0x62);         // bhi
        p = l(p, 0x06690000 | (uint16_t)ns);                    // addi.w #ns,nsteps(a1)
        p = w(p, kDliCodeNsteps);
        p = l(p, 0x4A016600);           // tst.b d1; bne.w steps already in place
        uint8_t* keep = p;
        p = w(p, 0);
        p = l(p, 0x3002D040);           // move.w d2,d0; add.w d0,d0
        p = l(p, 0xD04045E9);           // add.w d0,d0; lea step(a1),a2
        p = l(p, (uint32_t)kDliCodeStep << 16 | 0xD4C0);       // adda.w d0,a2
        for (int k = 0; k < ns; k++) {
            p = w(p, 0x24FC);           // move.l #step,(a2)+
            p = l(p, step[k]);
        }
        w(keep, (uint16_t)(p - keep));
    }
    for (int j = 0; j < nw; j++) {
        uint8_t r = write[2 * j], v = write[2 * j + 1];
        p = w(p, (uint16_t)(0x7000 | v));       // moveq #v,d0
        p = l(p, 0x11400000 | r);              // move.b d0,r(a0): the latch
        p = l(p, 0x13400000 | (uint16_t)(kDliCodeRegs + r)); // move.b d0,regs+r(a1)
    }
#ifdef DLI_CACHE_PLANT
    at++;                               // the check build's plant: the cycles one late
#endif
    p = l(p, 0x337C0000 | at);          // move.w #at,at(a1)
    p = w(p, kDliCodeAt);
    for (int i = 0; i < nst; i++) {
        if (!sk[i]) {
            p = l(p, 0x13FC0000 | sv[i]);   // move.b #v,addr.l
            p = l(p, sp[i]);
            continue;
        }
        p = l(p, 0x48E740C0);           // movem.l d1/a0-a1,-(a7)
        p = w(p, 0x4EB9);               // jsr random
        p = l(p, random);
        p = l(p, 0x4CDF0302);           // movem.l (a7)+,d1/a0-a1
        if (sk[i] != kDliRandomAlone) { // andi.b, ori.b or eori.b #v,d0
            uint16_t op = sk[i] == kDliRandomAnd ? 0x0200 : sk[i] == kDliRandomOr ? 0x0000 : 0x0A00;
            p = l(p, (uint32_t)op << 16 | sv[i]);
        }
        p = w(p, 0x13C0);               // move.b d0,addr.l
        p = l(p, sp[i]);
    }
    if (!nn)
        return (int)(l(p, 0x70FF4E75) - out); // moveq #-1,d0; rts

    p = w(p, 0x7000);                   // moveq #0,d0
    p = l(p, 0x10290000 | kDliCodeNnoted); // move.b nnoted(a1),d0
    p = l(p, 0xB07C0000 | (kDliCodeNotedMax - nn)); // cmp.w #room,d0
    p = w(p, 0x6200);                   // bhi.w overflow
    uint8_t* overflow = p;
    p = w(p, 0);
    p = l(p, 0x06290000 | (uint16_t)nn); // addi.b #nn,nnoted(a1)
    p = w(p, kDliCodeNnoted);
    p = l(p, 0x4A016600);               // tst.b d1; bne.w indexes already in place
    uint8_t* keep = p;
    p = w(p, 0);
    p = l(p, 0x45E90000 | kDliCodeNoted); // lea noted(a1),a2
    p = l(p, 0xD040D4C0);               // add.w d0,d0; adda.w d0,a2
    p = w(p, 0x3002);                   // move.w d2,d0 (the first appended step)
    int prior = 0;
    for (int k = 0; k < nn; k++) {
        int delta = noted[k] - prior;
        if (delta > 8)
            p = l(p, 0x06400000 | (uint16_t)delta); // addi.w #delta,d0
        else if (delta != 0)
            p = w(p, (uint16_t)(0x5040 | ((delta & 7) << 9))); // addq.w #delta,d0
        p = w(p, 0x34C0);               // move.w d0,(a2)+
        prior = noted[k];
    }
    w(keep, (uint16_t)(p - keep));
    p = l(p, 0x70FF4E75);               // moveq #-1,d0; rts
    w(overflow, (uint16_t)(p - overflow));
    p = l(p, 0x70014E75);               // moveq #1,d0; rts: caller handles overflow
    return (int)(p - out);
}
