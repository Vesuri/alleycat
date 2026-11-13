// The translated program's labels by guest address: program.s's dispatch table (T11), for the
// boot record's entry and the deferred VBI.

#include "runtime.h"

// guest address, image, label
struct DispatchRow {
    uint16_t address;
    uint16_t image;
    const void* label;
} __attribute__((packed));
extern "C" const DispatchRow dispatch_table[];
extern "C" const uint16_t dispatch_count;

const void* guestLabel(uint16_t address, GuestImage image)
{
    for (uint16_t i = 0; i < dispatch_count; i++)
        if (dispatch_table[i].address == address && dispatch_table[i].image == image)
            return dispatch_table[i].label;
    return 0;
}
