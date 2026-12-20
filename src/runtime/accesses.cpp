// The access log (docs/translator-design.md T17 point 4, docs/runtime.md "The access log"):
// main code's stores that the frame's keeps follow append to one log instead of calling C.
//
// entries.s's rt_keep (a byte whose bit rt_keep_map has) and rt_pm_store (a byte of
// $A300-$A7FF) append, with the VBI masked, the store's a5, its guest address, the byte it
// replaces and its kind, before the store lands. The log is resolved before anything that
// reads what the stores' calls would have left or that moves a5's counts: the guest clock's
// folds (the VBI, a pacing wait, WSYNC), the collision reads and HITCLR, main code's HPOS, SIZE
// and colour writes, NMIEN, SIOV, and a full log. The resolution makes each store's call in
// order, as the store made it before (keepLogged, collideLogged: rt_keep_store's and
// rt_collide_store's at the position clockLine finds from a5), with guest memory as it
// was before that store: the log is undone back to its first entry, the latest first, and each
// store made again after its call. A call that evaluates DLIs (a full keep list) reads memory
// as of its store.

#include "runtime.h"

extern "C" {
AccessEntry rt_alog[kAccessMax];
AccessEntry* rt_alog_end = rt_alog;
AccessEntry* rt_alog_limit = rt_alog + kAccessMax;    // entries.s compares the end with it
}

AccessStats g_alogStats = {};

void accessResolve()
{
    int n = (int)(rt_alog_end - rt_alog);
    if (n <= 0)
        return;
    // each entry's byte after its store: memory's for the latest store of each byte, and the
    // byte the next store of it replaced for the others
    static uint8_t after[kAccessMax];
    for (int i = n - 1; i >= 0; i--) {
        const AccessEntry& e = rt_alog[i];
        after[i] = rt_guest[e.addr];
        rt_guest[e.addr] = e.before;
    }
    // each store's position, from a5 and the guest clock before any fold
    static AccessLine at[kAccessMax];
    accessLines(rt_alog, n, at);
    // a call that stops leaves memory as of its store, which a stop's report shows as it is
    rt_alog_end = rt_alog;
    for (int i = 0; i < n; i++) {
        const AccessEntry& e = rt_alog[i];
        if (e.kind == kAccessKeep)
            keepLogged(e.addr, at[i].full(), at[i].cycle);
        else
            collideLogged(e.addr, at[i].full());
        rt_guest[e.addr] = after[i];
    }
    g_alogStats.resolved += (uint32_t)n;
    g_alogStats.resolutions++;
}

// entries.s, when an append fills the log: with the VBI masked, in main code
extern "C" void rt_access_full() { accessResolve(); }
