// The translated program's labels by guest address: program.s's dispatch table (T11), for the
// boot record's entry, the deferred VBI and the DLIs. The last few found are kept: the VBI's and
// the DLIs' handlers come again every frame, and the table is searched in order.

#include "runtime.h"

// guest address, image, label
struct DispatchRow {
    uint16_t address;
    uint16_t image;
    const void* label;
} __attribute__((packed));
extern "C" const DispatchRow dispatch_table[];
extern "C" const uint16_t dispatch_count;

namespace {
const int kKept = 8;
struct Kept {
    uint16_t address, image;
    const void* label;
};
Kept s_kept[kKept];     // label 0: empty
uint8_t s_next = 0;     // the row the next one found replaces
}  // namespace

const void* guestLabel(uint16_t address, GuestImage image)
{
    for (int k = 0; k < kKept; k++)
        if (s_kept[k].label && s_kept[k].address == address && s_kept[k].image == image)
            return s_kept[k].label;
    for (uint16_t i = 0; i < dispatch_count; i++)
        if (dispatch_table[i].address == address && dispatch_table[i].image == image) {
            Kept& k = s_kept[s_next];
            s_next = (uint8_t)((s_next + 1) % kKept);
            k.address = address;
            k.image = (uint16_t)image;
            k.label = dispatch_table[i].label;
            return k.label;
        }
    return 0;
}
