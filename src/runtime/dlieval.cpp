// The DLIs on the copper (docs/translator-design.md T17, docs/runtime.md "The DLIs"): a DLI
// handler the translator lists in dli_eval_table runs as its band generator, outside any
// interrupt, when the frame needs its steps: before a collision access at or after its scanline
// (collide.cpp's g_collideBefore), before main code turns the DLIs on or off (NMIEN), and at the
// vertical blank for the rest. The copper list then requests no copper interrupt for it
// (g_presentDliIrq). The DLIs are those of the copper list the copper runs in the frame, as the
// copper interrupts were; each runs if NMIEN enables DLIs when it is evaluated, with VDSLST's
// handler then. A handler not in the table keeps the copper interrupt's delivery
// (VbiDelivery.cpp, rt_dli_service).
//
// The table handlers (T17 point 1, O14): a handler the translator proves a table
// (dli_table_index) is not run. Each counter value's record holds its writes as compact steps,
// filled from guest memory as of the DLI's start; a main-code store into the read set marks the
// counter values whose writes read the byte (dliTableStore), and only a marked record is filled
// again; entries.s's rt_dli_table appends the due DLIs from their records. Built with
// DLI_TABLE_CHECK, each batch is checked against the handler's runs (g_dliTableChecked,
// g_dliTableBad).
//
// The cache (T17 point 5): a cacheable handler's code logs the bytes it reads and stores. Each
// DLI of the frame, by its index, keeps its last run's log and steps; a DLI whose handler is the
// same and whose logged reads find the same bytes replays them instead of running. Built with
// DLI_CACHE_CHECK, every replay is checked against the handler's run (g_dliChecked,
// g_dliCheckBad).

#include <stddef.h>

#include "dlicode.h"
#include "runtime.h"

extern "C" uint8_t rt_chip_latch[0x50];
extern "C" uint32_t rt_main_a4;
// returns the log's end in d0, as a long (a pointer would come back in a0)
extern "C" uint32_t rt_dli_eval_call(const void* label, uint32_t s, void* log);
// a cached DLI (a CacheEntry) replayed when its reads find their bytes and its steps fit
// (entries.s): 1, else 0
extern "C" int rt_dli_replay(const void* e, PresentInput* c);
// the frame's next DLIs while each replays (entries.s): dliEvalTo's loop for them
extern "C" void rt_dli_run(int line, int cycle);
// an entry's code before it is written: its reads compared, then rt_dli_encode (entries.s)
extern "C" void rt_dli_code();
// RANDOM as a DLI's handler reads it now (clock.cpp)
extern "C" uint8_t rt_dli_random();
// The runtime wrote 68000 code at [p, p + n): on a 68020 or later, which cache instructions, the
// data cache is pushed and the instruction cache cleared over it before it runs; nothing on a
// 68000 (Takeover.cpp).
void codeWritten(void* p, uint32_t n);
const int kDliCodeLater = 14;           // dliCodeLater's bytes (dlicode.h)
// each handler: its guest address and its log bound (0: not cacheable), translator/emit.py
struct DliEvalRow {
    uint16_t handler, bound;
};
extern "C" const DliEvalRow dli_eval_table[];
extern "C" const uint16_t dli_eval_count;
extern "C" const void* const dli_poke_table[];     // parallel to dli_eval_table
extern "C" const uint8_t dli_poke_notes[];

uint32_t g_dliEvaluated = 0;
uint32_t g_dliReplayed = 0;
uint32_t g_dliPoked = 0;
uint32_t g_dliChecked = 0;
uint32_t g_dliCheckBad = 0;
uint32_t g_dliTabled = 0;
uint32_t g_dliRefilled = 0;
uint32_t g_dliTableChecked = 0;
uint32_t g_dliTableBad = 0;

// translator/emit.py's dli_table_index, parallel to dli_eval_table: a table handler's table, else 0
struct DliTableRow {
    uint16_t first;                     // its first write's index
    uint8_t n, pad;
};
struct DliTableWrite {
    uint16_t end;                       // the write's end in the handler's counted cycles
    uint8_t reg;                        // the latch index
    uint8_t isConst;
    uint16_t src;                       // the constant, or the byte's guest address
};
struct DliTableReader {
    uint16_t addr, pad;
    uint32_t counters;                  // a bit a counter value
};
struct DliTable {
    uint16_t counter, nreaders;
    const DliTableRow* rows;            // one a counter value
    const DliTableWrite* writes;
    const DliTableReader* readers;      // by address
};
static_assert(sizeof(DliTableRow) == 4 && sizeof(DliTableWrite) == 6 &&
                  sizeof(DliTableReader) == 8 && sizeof(DliTable) == 16,
              "translator/emit.py's dli_table_index");
extern "C" const DliTable* const dli_table_index[];

namespace {

const uint8_t kNmien = 0x4E;            // NMIEN's latch (chips.cpp)
const uint16_t kVdslst = 0x0200;
const int kDliLogMax = 32;              // translator/emit.py DLI_LOG_MAX
const int kDliCacheSteps = 48;          // the steps an entry keeps; a DLI with more runs

// A logged access, as the handler's code writes it through a2 (translator/lower.py, log and
// log_sound): a read, a store of the byte, or a store of RANDOM's value into POKEY's latch (the
// byte its AND, ORA or EOR takes, 0 for RANDOM alone; dlicode.h's kinds).
struct LogEntry {
    uint8_t* p;
    uint8_t v;
    uint8_t store;                      // 0 a read, $FF a store, else kDliRandom...
};
static_assert(sizeof(LogEntry) == 6, "the log's entries are the 6 bytes lower.py writes");
const int kDliStores = 8;               // the stores an entry keeps; a DLI with more runs

// The code of the most a run can log (reads and stores together at most kDliLogMax, the stores
// at most kDliStores; a store of RANDOM's code the longest, then a read's) and append (each
// write a step)
const int kDliCode = dliCodeBytes(kDliLogMax - kDliStores, 0, kDliStores, kDliCacheSteps,
                                  kDliCacheSteps, kDliCacheSteps);

// A DLI's last run, as its replay needs it: the reads to compare, the stores to make, the steps
// to append, the registers their writes leave and their noted steps; and its replay's code
// (dlicode.h), written at its first replay whose reads find their bytes (rt_dli_encode).
struct CacheEntry {
    const void* label;                  // the handler's code, 0: no entry
    uint8_t nreads, nstores, nsteps, nwrites, nnoted;
    uint16_t at;                        // PresentInput.at after its steps
    uint32_t rp[kDliLogMax];            // the bytes' addresses
    uint8_t rv[kDliLogMax];
    uint32_t sp[kDliStores];
    uint8_t sv[kDliStores];
    uint32_t step[kDliCacheSteps];      // PresentSteps, as longs
    uint8_t write[2 * kDliCacheSteps];  // register, value
    uint8_t noted[kDliCacheSteps];      // indexes from the first step
    uint8_t code[kDliCode];             // even: 68000 code
    uint8_t sk[kDliStores];             // each store's kind (dlicode.h)
    PresentDliIdentity identity;        // timing survives value-only refills
};
static_assert(offsetof(CacheEntry, nreads) == 4 && offsetof(CacheEntry, nnoted) == 8 &&
                  offsetof(CacheEntry, rp) == 12 && offsetof(CacheEntry, rv) == 140 &&
                  offsetof(CacheEntry, noted) == 500 && offsetof(CacheEntry, code) == 548 &&
                  offsetof(CacheEntry, identity) == 2178,
              "rt_dli_replay's offsets (entries.s CE_*)");
static_assert(offsetof(PresentInput, regs) == kDliCodeRegs &&
                  offsetof(PresentInput, step) == kDliCodeStep &&
                  offsetof(PresentInput, nsteps) == kDliCodeNsteps &&
                  offsetof(PresentInput, at) == kDliCodeAt && kPresentDliSteps == kDliCodeSteps &&
                  offsetof(PresentInput, nnoted) == kDliCodeNnoted &&
                  offsetof(PresentInput, noted) == kDliCodeNoted && kPresentNoted == kDliCodeNotedMax,
              "dlicode.h's PresentInput");
LogEntry s_log[kDliLogMax];             // a run's log (a handler not cacheable logs nothing)
const void* s_pokeLabel;
uint32_t s_dliSequence;                 // never reuse a previously issued identity

uint32_t nextIdentity()
{
    return s_dliSequence < 0xFFFFFFFFu ? ++s_dliSequence : 0;
}

const int kDliCounters = 32;            // translator/dlitable.py COUNTERS: a table's rows
const int kTableWrites = 16;            // the writes a record holds
const uint8_t kWsync = 0x4A, kHscrol = 0x44, kDmactl = 0x40;
const int kJumpRoom = 18;               // the jumps presentDliBegin may add (present.cpp kJumpRegs)

const DliTable* s_table;                // the table of the handler evaluated last, 0: none
uint32_t s_dirtyNext = ~0u;             // the counter values filled again at the next frame's
uint8_t s_seen[0x50], s_seenGen;        // a record's registers set (refill)

}  // namespace

// A table handler's counter value's record (T17 point 1), rt_dli_table's TR_* (entries.s): its
// writes as compact steps, values as of its DLI's last fill, the steps the collision model reads
// among them, the last write's end, and its identities (a record's changes with any value, its
// timing's with the steps' ends and registers and the values of HSCROL and DMACTL, which the
// timing model reads).
struct TableRecord {
    uint8_t valid, n, nnoted, pad0;
    uint16_t at, pad1;
    PresentDliIdentity identity;
    PresentStep step[kTableWrites];
    uint8_t noted[kTableWrites];        // indexes from the first step
};
static_assert(offsetof(TableRecord, at) == 4 && offsetof(TableRecord, identity) == 8 &&
                  offsetof(TableRecord, step) == 16 && offsetof(TableRecord, noted) == 80 &&
                  sizeof(TableRecord) == 96 && offsetof(PresentStep, value) == 2 &&
                  sizeof(PresentStep) == 4,
              "rt_dli_table's TR_* (entries.s)");
// For each counter value v, the registers the rows up to v write, but WSYNC, each at its last
// write: that step's value byte (its offset in rt_dli_rec), the register and the row, the
// latest row first. A batch of the DLIs from counter value v0 to v latches the entries of v's
// down to row v0 (rt_dli_table's TC_*, entries.s).
const int kCover = 15;
struct TableCover {
    uint16_t n, pad;
    struct {
        uint16_t off;
        uint8_t reg, row;
    } e[kCover];
};
static_assert(sizeof(TableCover) == 64, "rt_dli_table's TC_* (entries.s)");
extern "C" {
TableRecord rt_dli_rec[kDliCounters];
TableCover rt_dli_cover[kDliCounters];
uint32_t rt_dli_dirty = ~0u;            // the counter values filled again at their next DLI
// The table DLIs due before an access at `cycle` of scanline `line`, at most `max` (entries.s):
// 0 at the first it leaves to C, or v + 1 for a counter value v whose record to fill or past
// the rows.
int rt_dli_table(int line, int cycle, int max);
}

// The frame's DLIs as dliEvalTo and entries.s's rt_dli_run step through them (DR_* there)
struct DliState {
    uint8_t next;                       // the next to evaluate
    uint8_t n;                          // their count
    // VDSLST's handler the last DLI found, its label (0: not in dli_eval_table) and its log bound
    uint16_t handler;
    const void* label;
    uint16_t bound;
    uint8_t line[kPresentMaxDli];       // the frame's DLI scanlines
    const DliTable* table;              // the handler's table (T17 point 1), 0: none
};
static_assert(offsetof(DliState, n) == 1 && offsetof(DliState, handler) == 2 &&
                  offsetof(DliState, label) == 4 && offsetof(DliState, bound) == 8 &&
                  offsetof(DliState, line) == 10 && offsetof(DliState, table) == 42,
              "rt_dli_run's offsets (entries.s DR_*)");
static_assert(sizeof(CacheEntry) == 2186, "rt_dli_run's CE_SIZE");
extern "C" {
DliState rt_dli_state = {};
CacheEntry rt_dli_cache[kPresentMaxDli];
}

namespace {

DliState& st = rt_dli_state;
CacheEntry* const s_cache = rt_dli_cache;

const DliEvalRow* row(uint16_t handler)
{
    for (uint16_t i = 0; i < dli_eval_count; i++)
        if (dli_eval_table[i].handler == handler)
            return &dli_eval_table[i];
    return 0;
}

bool due(int start, int line, int cycle)
{
    return start < line || (start == line && cycle >= kPresentDliX0);
}

bool pokeRoom(uint8_t dlis, uint16_t nsteps)
{
    return dlis < kPresentMaxDli && nsteps <= kPresentDliSteps - kPresentPokeLimit;
}

// The first DLI is open, with any register jumps recorded. Until main code or a different
// handler runs, only these generated stores touch the display latch. Keep the jump registers
// from the final latch and give each handler its own read instant and range of steps.
__attribute__((noinline)) void runPokes(PresentInput& in, int line, int cycle)
{
    const void* label = s_pokeLabel;
    for (;;) {
        PresentStep* first = in.step + in.nsteps;
        uint32_t end = rt_dli_eval_call(label, rt_main_a4 - 3, first);
        uint32_t bytes = end - (uint32_t)first;
        if (bytes > kPresentPokeLimit * sizeof(PresentStep) || (bytes & 3))
            rt_stop_service("the DLIs: a Copper generator passed its store bound");
        uint16_t nsteps = (uint16_t)(in.nsteps + bytes / sizeof(PresentStep));
        PresentDli& d = in.dli[in.dlis++];
        d.n = (uint16_t)(nsteps - d.first);
        g_dliPoked++;
        g_dliEvaluated++;
        if (st.next >= st.n || !due(st.line[st.next], line, cycle) ||
            !pokeRoom(in.dlis, nsteps) || !(rt_chip_latch[kNmien] & 0x80) ||
            guestRead16(kVdslst) != st.handler) {
            presentDliPokes((PresentStep*)end, false);
            return;
        }
        in.nsteps = nsteps;
        PresentDli& next = in.dli[in.dlis];
        next.first = nsteps;
        next.x0 = kPresentDliX0;
        next.notedFirst = in.nnoted;
        in.dliIdentity[in.dlis] = {};
        keepSwapTo(st.line[st.next++]);
    }
}

// Entry e from a run's log (n entries) and the steps from `first`: false if it does not fit.
bool fill(CacheEntry& e, int n, uint16_t first)
{
    const PresentInput& c = presentCollecting();
    int ns = c.nsteps - first;
    if (c.stepOver || ns > kDliCacheSteps)
        return false;
    uint8_t nr = 0, nst = 0;
    for (int i = 0; i < n; i++) {
        const LogEntry& l = s_log[i];
        if (!l.store) {
            e.rp[nr] = (uint32_t)l.p;
            e.rv[nr++] = l.v;
        } else {
            if (nst == kDliStores)
                return false;
            e.sp[nst] = (uint32_t)l.p;
            e.sk[nst] = l.store == 0xFF ? 0 : l.store;
            e.sv[nst++] = l.v;
        }
    }
    // the registers the writes leave: each register once, at its last value
    uint8_t nw = 0, nn = 0;
    const PresentStep* st = &c.step[first];
    bool sameRecord = e.label && e.identity.record && e.nsteps == ns;
    bool sameTiming = sameRecord;
    for (int k = 0; k < ns; k++) {
        uint32_t word = ((const uint32_t*)st)[k];
        uint32_t diff = e.step[k] ^ word;
        if (diff) {
            sameRecord = false;
            if (sameTiming && presentTimingChanged(diff, st[k]))
                sameTiming = false;
        }
        e.step[k] = word;
        if (presentNoted(st[k]))
            e.noted[nn++] = (uint8_t)k;
        if (st[k].kind != kStepWrite)
            continue;
        int j = 0;
        while (j < nw && e.write[2 * j] != st[k].reg)
            j++;
        e.write[2 * j] = st[k].reg;
        e.write[2 * j + 1] = st[k].value;
        if (j == nw)
            nw++;
    }
    // the code later, at the first replay whose reads find their bytes
    dliCodeLater(e.code, offsetof(CacheEntry, code), (uint32_t)&rt_dli_code);
    codeWritten(e.code, kDliCodeLater);
    e.nreads = nr;
    e.nstores = nst;
    e.nsteps = (uint8_t)ns;
    e.nwrites = nw;
    e.nnoted = nn;
    e.at = c.at;
    if (!sameRecord) {
        uint32_t record = s_dliSequence < 0xFFFFFFFFu ? ++s_dliSequence : 0;
        e.identity = {sameTiming && record ? e.identity.timing : record, record};
    }
    return true;
}

// The handler's run, into entry e when it is cacheable (else 0) and its run fits. A cacheable
// handler's reads, which its code logs, must be in the read set the keeps cover (T17 point 4:
// the translator bounds its indexed tables by the most DLIs a frame has).
void run(const void* label, CacheEntry* e)
{
    uint16_t first = presentCollecting().nsteps;
    LogEntry* end = (LogEntry*)rt_dli_eval_call(label, rt_main_a4 - 3, s_log);
    if (!st.bound)
        return;
    // the entries counted by their 6 bytes (no division: the link audit)
    uint32_t bytes = (uint32_t)((uint8_t*)end - (uint8_t*)s_log);
    int n = 0;
    for (uint32_t b = 0; b < bytes; b += sizeof(LogEntry))
        n++;
    if ((uint8_t*)end < (uint8_t*)s_log || n > st.bound || n * (int)sizeof(LogEntry) != (int)bytes)
        rt_stop_service("the DLIs: a handler's log passed its bound");
    for (int i = 0; i < n; i++) {
        if (s_log[i].store != 0 && s_log[i].store != 0xFF && s_log[i].store > kDliRandomEor)
            rt_stop_service("the DLIs: a log entry of no kind");
        if (!s_log[i].store && !keepReads((uint16_t)(s_log[i].p - rt_guest)))
            rt_stop_service("the DLIs: a handler read a byte outside its read set (the keeps)");
    }
    if (e)
        e->label = fill(*e, n, first) ? label : 0;
}

#ifdef DLI_CACHE_CHECK
// The state a DLI's steps change, before and after.
struct Snap {
    uint16_t nsteps, at;
    uint8_t nnoted, notedOver, stepOver;
    uint8_t regs[0x50], latch[0x50];
};
void take(Snap& s)
{
    const PresentInput& c = presentCollecting();
    s.nsteps = c.nsteps;
    s.at = c.at;
    s.nnoted = c.nnoted;
    s.notedOver = c.notedOver;
    s.stepOver = c.stepOver;
    for (int i = 0; i < 0x50; i++) {
        s.regs[i] = c.regs[i];
        s.latch[i] = rt_chip_latch[i];
    }
}
bool same(const Snap& a, const Snap& b)
{
    if (a.nsteps != b.nsteps || a.at != b.at || a.nnoted != b.nnoted ||
        a.notedOver != b.notedOver || a.stepOver != b.stepOver)
        return false;
    for (int i = 0; i < 0x50; i++)
        if (a.regs[i] != b.regs[i] || a.latch[i] != b.latch[i])
            return false;
    return true;
}

// A replay of e against the handler's run from the same state: the steps, the noted steps, the
// cycles, the latch, the input's registers and the stores the same. The run's state stays.
// (static: the evaluation may run on the interrupt's stack)
Snap s_before, s_replayed, s_ran;
CacheEntry s_kept;
PresentStep s_steps[kDliCacheSteps];
uint16_t s_noted[kPresentNoted];
uint8_t s_old[kDliStores], s_stored[kDliStores];

bool check(const void* label, CacheEntry& e)
{
    PresentInput& c = presentCollecting();
    take(s_before);
    for (int i = 0; i < e.nstores; i++)
        s_old[i] = *(uint8_t*)e.sp[i];
    if (!rt_dli_replay(&e, &c))
        return false;
    take(s_replayed);
    for (int k = 0; k < e.nsteps; k++)
        s_steps[k] = c.step[s_before.nsteps + k];
    for (int k = s_before.nnoted; k < s_replayed.nnoted; k++)
        s_noted[k] = c.noted[k];
    for (int i = 0; i < e.nstores; i++)
        s_stored[i] = *(uint8_t*)e.sp[i];
    // back to the state before, the stores undone in reverse
    for (int i = e.nstores - 1; i >= 0; i--)
        *(uint8_t*)e.sp[i] = s_old[i];
    c.nsteps = s_before.nsteps;
    c.at = s_before.at;
    c.nnoted = s_before.nnoted;
    c.notedOver = s_before.notedOver;
    c.stepOver = s_before.stepOver;
    for (int i = 0; i < 0x50; i++) {
        c.regs[i] = s_before.regs[i];
        rt_chip_latch[i] = s_before.latch[i];
    }
    s_kept = e;
    run(label, &e);
    take(s_ran);
    // a store of RANDOM's value: the replay's RANDOM and the run's differ (both read it as of
    // their instant); its kind, its address and its byte are compared, not the value stored
    for (int i = 0; i < s_kept.nstores; i++)
        if (s_kept.sk[i]) {
            uint32_t r = s_kept.sp[i] - (uint32_t)rt_chip_latch;
            if (r < 0x50)
                s_replayed.latch[r] = s_ran.latch[r];
        }
    bool ok = same(s_replayed, s_ran) && e.label && e.nstores == s_kept.nstores;
    for (int k = 0; ok && k < s_kept.nsteps; k++) {
        const PresentStep &a = s_steps[k], &b = c.step[s_before.nsteps + k];
        ok = a.kind == b.kind && a.reg == b.reg && a.value == b.value && a.cycles == b.cycles;
    }
    for (int k = s_before.nnoted; ok && k < s_ran.nnoted; k++)
        ok = s_noted[k] == c.noted[k];
    for (int i = 0; ok && i < s_kept.nstores; i++)
        ok = e.sp[i] == s_kept.sp[i] && e.sk[i] == s_kept.sk[i] &&
             (s_kept.sk[i] ? e.sv[i] == s_kept.sv[i] : *(uint8_t*)e.sp[i] == s_stored[i]);
    g_dliChecked++;
    if (!ok)
        g_dliCheckBad++;
    return true;
}
#endif

// A cached DLI replayed (rt_dli_replay), or with DLI_CACHE_CHECK replayed and checked: false
// when it must run.
bool replay(const void* label, CacheEntry& e)
{
#if defined(DLI_CACHE_OFF)
    (void)label;
    (void)e;
    return false;                       // the cache off: every DLI runs (a matched measurement)
#elif defined(DLI_CACHE_CHECK)
    return check(label, e);
#else
    (void)label;
    return rt_dli_replay(&e, &presentCollecting());
#endif
}

void tabSeqNext()
{
    if (!++g_tabSeq)
        g_tabSeq = 1;
}

// The table of VDSLST's handler (eval index r), or 0; a table other than the last one's fills
// every record again.
const DliTable* tableOf(const DliEvalRow* r)
{
    const DliTable* t = dli_table_index[r - dli_eval_table];
    if (t != s_table) {
        s_table = t;
        dliTableMarkAll();
        for (int v = 0; v < kDliCounters; v++)
            rt_dli_rec[v].valid = 0;
        for (PresentInput& in : g_presentIn)
            in.tabHi = in.tabLo = 0;    // no buffer holds the new table's records
        tabSeqNext();
        if (t && (t->counter == kVdslst || t->counter == kVdslst + 1))
            rt_stop_service("the DLIs: a table handler's counter is VDSLST");
        int8_t lastRow[0x50];
        uint8_t lastOff[0x50];
        for (int i = 0; i < 0x50; i++)
            lastRow[i] = -1;
        for (int v = 0; t && v < kDliCounters; v++) {
            const DliTableRow& row = t->rows[v];
            if (row.n > kTableWrites)
                rt_stop_service("the DLIs: a table's row holds more writes than a record");
            // each register's last write in the row, WSYNC's not
            uint8_t gen = ++s_seenGen;
            for (int j = row.n - 1; j >= 0; j--) {
                uint8_t reg = t->writes[row.first + j].reg;
                if (reg >= 0x50 || reg == kNmien)
                    rt_stop_service("the DLIs: a table's write to no latch register, or NMIEN");
                if (reg == kWsync || s_seen[reg] == gen)
                    continue;
                s_seen[reg] = gen;
                lastRow[reg] = (int8_t)v;
                lastOff[reg] = (uint8_t)(offsetof(TableRecord, step) + j * sizeof(PresentStep) +
                                         offsetof(PresentStep, value));
            }
            TableCover& c = rt_dli_cover[v];
            c.n = 0;
            for (int reg = 0; reg < 0x50; reg++) {
                if (lastRow[reg] < 0)
                    continue;
                if (c.n == kCover)
                    rt_stop_service("the DLIs: a table writes more registers than its cover holds");
                int k = c.n++;
                for (; k > 0 && c.e[k - 1].row < lastRow[reg]; k--)
                    c.e[k] = c.e[k - 1];
                c.e[k].off = (uint16_t)(lastRow[reg] * sizeof(TableRecord) + lastOff[reg]);
                c.e[k].reg = (uint8_t)reg;
                c.e[k].row = (uint8_t)lastRow[reg];
            }
        }
    }
    return t;
}

// Counter value v's record filled from guest memory, as of its DLI's start (the caller's kept
// bytes): new identities only for a changed value, the timing's for a changed HSCROL or DMACTL.
void refill(const DliTable* t, uint8_t v)
{
    TableRecord& r = rt_dli_rec[v];
    const DliTableRow& row = t->rows[v];
    bool changed = !r.valid || r.n != row.n, timing = changed;
    uint8_t nn = 0;
    const DliTableWrite* w = t->writes + row.first;
    for (int j = 0; j < row.n; j++, w++) {
        PresentStep x;
        x.kind = (uint8_t)(kStepCompact | w->end >> 8);
        x.reg = (uint8_t)w->end;
        x.value = w->isConst ? (uint8_t)w->src : guestRead(w->src);
        x.cycles = w->reg;
        PresentStep& o = r.step[j];
        if (o.value != x.value || o.kind != x.kind || o.reg != x.reg || o.cycles != x.cycles) {
            changed = true;
            if (o.kind != x.kind || o.reg != x.reg || o.cycles != x.cycles || w->reg == kHscrol ||
                w->reg == kDmactl)
                timing = true;
        }
        o = x;
        if (w->reg != kWsync && presentNoted(PresentStep{kStepWrite, w->reg, 0, 4}))
            r.noted[nn++] = (uint8_t)j;
    }
    r.n = row.n;
    r.nnoted = nn;
    r.at = row.n ? t->writes[row.first + row.n - 1].end : 0;
#ifdef DLI_TABLE_PLANT
    r.at++;                             // one cycle late: every checked DLI must differ
#endif
    r.valid = 1;
    rt_dli_dirty &= ~(1u << v);
    if (changed) {
        uint32_t id = nextIdentity();
        if (!id)                        // rt_dli_table takes 0 for no record
            rt_stop_service("the DLIs: a table record's identities exhausted");
        r.identity.record = id;
        if (timing || !r.identity.timing)
            r.identity.timing = id;
        for (PresentInput& in : g_presentIn)
            in.tabStale |= 1u << v;     // the buffers' table ranges copy it again
        tabSeqNext();
    }
    g_dliRefilled++;
}

#ifdef DLI_TABLE_CHECK
// DLI k's steps as the timing model takes them: a compact write's runs before it, in parts of
// at most 255 cycles (present.cpp's decodePokes, presentDliStep's runs).
int decoded(const PresentInput& c, int k, PresentStep* out, int max)
{
    const PresentDli& d = c.dli[k];
    uint16_t at = 0;
    int n = 0;
    for (uint16_t i = d.first; i < d.first + d.n; i++) {
        PresentStep s = c.step[i];
        if (s.compact()) {
            uint8_t cycles = (s.cycles & 0x80) ? 5 : 4;
            uint16_t end = (uint16_t)((s.kind & 0x7F) << 8 | s.reg);
            while (end > at + cycles && n < max) {
                uint16_t gap = (uint16_t)(end - at - cycles);
                uint8_t run = gap > 255 ? (uint8_t)255 : (uint8_t)gap;
                out[n++] = {kStepRun, 0, 0, run};
                at = (uint16_t)(at + run);
            }
            uint8_t reg = s.writeReg();
            s = {reg == kWsync ? kStepWsync : kStepWrite, reg, s.value, cycles};
        }
        if (n < max)
            out[n++] = s;
        at = (uint16_t)(at + (s.kind == kStepJump ? 0 : s.cycles));
    }
    return n;
}
struct TableSnap {
    uint16_t nsteps, at;
    uint8_t dlis, nnoted, counter;
    uint8_t regs[0x50], latch[0x50];
};
void tableTake(const PresentInput& c, uint16_t counter, TableSnap& s)
{
    s.nsteps = c.nsteps;
    s.at = c.at;
    s.dlis = c.dlis;
    s.nnoted = c.nnoted;
    s.counter = guestRead(counter);
    for (int i = 0; i < 0x50; i++) {
        s.regs[i] = c.regs[i];
        s.latch[i] = rt_chip_latch[i];
    }
}
const int kCheckSteps = kPresentMaxDli * 48;
TableSnap s_tBefore, s_tTable, s_tRun;
PresentStep s_tSteps[2][kCheckSteps];
uint8_t s_tX0[2][kPresentMaxDli];
uint8_t s_tNoted[2][kPresentNoted];

// The DLIs a batch appended (from snapshot s_tBefore) against the handler's runs from the same
// state, one a DLI: each DLI's steps as the timing model takes them and its x0, the steps the
// collision model reads, the last DLI's cycles, the latch, the input's registers and the
// counter. The batch's state stays (the input, its table range included, the latch and the
// counter), so that the next batch finds the range it left.
PresentInput s_tAfter;
int tableSide(const PresentInput& c, int side)
{
    int n = 0;
    for (int k = s_tBefore.dlis; k < c.dlis && k < kPresentMaxDli; k++) {
        n += decoded(c, k, s_tSteps[side] + n, kCheckSteps - n);
        s_tX0[side][k] = c.dli[k].x0;
    }
    return n;
}
int notedSide(const PresentInput& c, int side)
{
    int n = 0;
    for (int k = s_tBefore.nnoted; k < c.nnoted && n < kPresentNoted; k++) {
        const PresentStep& x = c.step[c.noted[k]];
        s_tNoted[side][n++] = (x.compact() ? x.writeReg() : x.reg) ^ x.value;
    }
    return n;
}
void tableCheck(PresentInput& c, uint16_t counter, const void* label)
{
    int dlis = c.dlis - s_tBefore.dlis;
    tableTake(c, counter, s_tTable);
    s_tAfter = c;
    int nt = tableSide(c, 0), nnt = notedSide(c, 0);
    c.nsteps = s_tBefore.nsteps;
    c.at = s_tBefore.at;
    c.dlis = s_tBefore.dlis;
    c.nnoted = s_tBefore.nnoted;
    guestWrite(counter, s_tBefore.counter);
    for (int i = 0; i < 0x50; i++) {
        c.regs[i] = s_tBefore.regs[i];
        rt_chip_latch[i] = s_tBefore.latch[i];
    }
    for (int k = 0; k < dlis; k++) {
        presentDliBegin(kPresentDliX0);
        run(label, 0);
        rt_present_dli();
    }
    tableTake(c, counter, s_tRun);
    int nr = tableSide(c, 1), nnr = notedSide(c, 1);
    bool ok = nt == nr && nnt == nnr && s_tTable.at == s_tRun.at &&
              s_tTable.counter == s_tRun.counter && s_tTable.dlis == s_tRun.dlis;
    for (int i = 0; ok && i < nt; i++) {
        const PresentStep &a = s_tSteps[0][i], &b = s_tSteps[1][i];
        ok = a.kind == b.kind && a.reg == b.reg && a.value == b.value && a.cycles == b.cycles;
    }
    for (int k = s_tBefore.dlis; ok && k < c.dlis && k < kPresentMaxDli; k++)
        ok = s_tX0[0][k] == s_tX0[1][k];
    for (int i = 0; ok && i < nnt; i++)
        ok = s_tNoted[0][i] == s_tNoted[1][i];
    for (int i = 0; ok && i < 0x50; i++)
        ok = s_tTable.regs[i] == s_tRun.regs[i] && s_tTable.latch[i] == s_tRun.latch[i];
    g_dliTableChecked += (uint32_t)dlis;
    if (!ok)
        g_dliTableBad += (uint32_t)dlis;
    c = s_tAfter;
    guestWrite(counter, s_tTable.counter);
    for (int i = 0; i < 0x50; i++)
        rt_chip_latch[i] = s_tTable.latch[i];
}
#endif

// The table handler's DLIs due before an access at `cycle` of scanline `line`, from DLI
// st.next, while VDSLST holds the frame's handler (st.handler, st.table), with memory as of the
// first one's start (the caller's kept bytes): each from its counter value's record, filled
// again where marked (rt_dli_table, entries.s). It returns at the first DLI not due, or one it
// leaves to the handler's run: VDSLST changed, the input's DLIs full, its steps not fitting, or
// the registers presentDliBegin compares changed. A DLI with NMIEN's DLIs off is passed.
void tableBatch(int line, int cycle)
{
    const DliTable* t = st.table;
    rt_present_top();
    for (;;) {
#ifdef DLI_TABLE_CHECK
        PresentInput& c = presentCollecting();
        tableTake(c, t->counter, s_tBefore);
        uint8_t dlis = c.dlis;
#endif
        int r = rt_dli_table(line, cycle, kPresentMaxDli);
#ifdef DLI_TABLE_CHECK
        if (c.dlis != dlis)             // each batch against the handler's runs
            tableCheck(c, t->counter, st.label);
#endif
        if (!r)
            return;
        if (r > kDliCounters)
            rt_stop_service("the DLIs: a table handler's counter past its rows");
        refill(t, (uint8_t)(r - 1));
    }
}

}  // namespace

void dliTableStore(uint16_t addr)
{
    const DliTable* t = s_table;
    if (!t)
        return;
    const DliTableReader* r = t->readers;
    int lo = 0, hi = t->nreaders;
    while (lo < hi) {
        int mid = (lo + hi) >> 1;
        if (r[mid].addr < addr)
            lo = mid + 1;
        else
            hi = mid;
    }
    if (lo < t->nreaders && r[lo].addr == addr) {
        rt_dli_dirty |= r[lo].counters;
        s_dirtyNext |= r[lo].counters;
    }
}

void dliTableMarkAll()
{
    rt_dli_dirty = s_dirtyNext = ~0u;
}

// An entry's code, written at its first replay whose reads find their bytes (entries.s's
// rt_dli_code, from the code fill left).
extern "C" void rt_dli_encode(void* entry)
{
    CacheEntry& e = *(CacheEntry*)entry;
    int n = dliCode(e.code, kDliCode, e.rp, e.rv, e.nreads, e.step, e.nsteps, e.write, e.nwrites,
                    e.at, e.sp, e.sv, e.sk, e.nstores, (uint32_t)&rt_dli_random, e.noted, e.nnoted);
    if (!n)
        rt_stop_service("the DLIs: an entry's code does not fit");
    codeWritten(e.code, (uint32_t)n);
}

bool dliEvaluates(uint16_t handler)
{
    return row(handler) != 0;
}

void dliEvalBegin(int list)
{
    const uint8_t* lines;
    int n = presentListDlis(list, lines);
    for (int k = 0; k < n; k++)
        st.line[k] = lines[k];
    st.n = (uint8_t)n;
    st.next = 0;
    keepFrame(st.line, n);
    rt_dli_dirty |= s_dirtyNext;        // the stores after a DLI's start in the last frame
    s_dirtyNext = 0;
}

// The DLIs before an access at cycle `cycle` of scanline `line`: a DLI's handler starts at
// kPresentDliX0 of its scanline.
static void evalTo(int line, int cycle);
void dliEvalTo(int line, int cycle)
{
    uint8_t first = st.next;
    if (first >= st.n || !due(st.line[first], line, cycle))
        return;
    evalTo(line, cycle);
    keepSwapOut();                      // memory as main code left it (keep.cpp)
    if (st.next != first)
        keepEvaluated(st.next);         // no kept byte lies before the next DLI's start since
}

static void evalTo(int line, int cycle)
{
    while (st.next < st.n && due(st.line[st.next], line, cycle)) {
        // a table handler's DLIs (T17 point 1), memory as of the next one's start, up to the
        // access or the first kept store after that start, as rt_dli_run's below; a DLI the
        // batch leaves, the handler's run here
        if (st.table && st.label) {
            int sl, sc;
            uint8_t before = st.next;
            keepSwapTo(st.line[st.next]);
            if (keepAfter(st.line[st.next], sl, sc) && (sl < line || (sl == line && sc <= cycle)))
                tableBatch(sl, sc - 1);
            else
                tableBatch(line, cycle);
            if (st.next >= st.n || !due(st.line[st.next], line, cycle))
                return;
            if (st.next != before)
                continue;
        }
#if !defined(DLI_CACHE_OFF) && !defined(DLI_CACHE_CHECK)
        // the DLIs that replay, in assembly, with memory as of the next one's start, up to the
        // access or the first kept store after that start, whichever comes first (no store
        // between them changes what they read; rt_dli_run's due rule: a line, and a cycle at or
        // past the DLI's start); the rest here
        if (!s_pokeLabel && !st.table) {
            int sl, sc;
            presentTableCut(presentCollecting(), presentCollecting().dlis);
            keepSwapTo(st.line[st.next]);
            if (keepAfter(st.line[st.next], sl, sc) && (sl < line || (sl == line && sc <= cycle)))
                rt_dli_run(sl, sc - 1);     // the DLIs that start before the store
            else
                rt_dli_run(line, cycle);
            if (st.next >= st.n || !due(st.line[st.next], line, cycle))
                return;
        }
#endif
        int L = st.line[st.next];
        uint8_t k = st.next++;
        if (!(rt_chip_latch[kNmien] & 0x80))
            continue;                   // no DLI
        uint16_t v = guestRead16(kVdslst);
        if (v != st.handler || !st.label) {
            st.handler = v;
            st.label = 0;
            st.table = 0;
            s_pokeLabel = 0;
            const DliEvalRow* r = row(v);
            if (!r) {
                s_table = 0;            // a table's records are filled again after it
                continue;               // its copper interrupt runs it
            }
            if (r->bound > kDliLogMax)
                rt_stop_service("the DLIs: a handler's log bound passes the runtime's log");
            st.label = guestLabel(v, kImageGame);
            if (!st.label)
                rt_stop_service("the DLIs: VDSLST is no translated handler");
            st.bound = r->bound;
#ifndef DLI_TABLE_OFF
            st.table = tableOf(r);
#endif
#if !defined(DLI_CACHE_OFF) && !defined(DLI_CACHE_CHECK)
            if (!st.table && g_present.ownLines == kPresentOwnLines) {
                unsigned index = (unsigned)(r - dli_eval_table);
                // The handlers that write collision registers are cheaper in batched
                // replay on the A500. Their records bind to the same Copper slots.
                if (!dli_poke_notes[index])
                    s_pokeLabel = dli_poke_table[index];
            }
#endif
        }
        const void* label = st.label;
        keepSwapTo(L);                  // memory as of the DLI's start, by the kept bytes
        rt_present_top();
        PresentInput& c = presentCollecting();
        presentDliBegin(kPresentDliX0);
        if (s_pokeLabel && pokeRoom(c.dlis, c.nsteps)) {
            runPokes(c, line, cycle);
            continue;
        }
        CacheEntry* e = st.bound && c.dlis < kPresentMaxDli ? &s_cache[k] : 0;
        uint16_t first = c.nsteps;
        if (e && e->label == label && replay(label, *e))
            g_dliReplayed++;
        else
            run(label, e);
        if (e && e->label == label && c.dli[c.dlis].first == first)
            c.dliIdentity[c.dlis] = e->identity;
        rt_present_dli();
        g_dliEvaluated++;
    }
}

// Generated indexed reads outside the keeps fail at the access.
extern "C" void rt_dli_read_stop()
{
    rt_stop_service("the DLIs: a Copper generator read a byte outside its read set (the keeps)");
}

// Main code's NMIEN write that turns the DLIs on or off (entries.s), at a5: the DLIs before it
// with NMIEN as it was.
extern "C" void rt_dli_nmien(uint32_t a5)
{
    accessResolved();
    int line, cycle;
    clockLine(a5, 0, line, cycle);
    dliEvalTo(line, cycle);
}
