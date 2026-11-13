// The runtime the -nostdlib GCC build needs: the program's entry, SysBase, the C++ heap over
// AllocMem and FreeMem, and __cxa_pure_virtual. From Rescue on Fractalus's GCCRuntime.cpp
// (docs/donor-changes.md).

#include <proto/exec.h>
#include <exec/execbase.h>
#include <exec/memory.h>

struct ExecBase* SysBase = 0;

// The entry DOS calls: the toolchain's _start (gcc8_c_support.c, renamed there by the Makefile)
// returns nothing, so main's return code would not reach the shell. This one runs the same
// constructors and destructors and returns main's code in d0. It must be the first byte of the
// first code hunk: the section is the one the default link script places first, and the
// Makefile's link audit fails unless _start is at 0.
int main();
extern void (*__preinit_array_start[])() __attribute__((weak));
extern void (*__preinit_array_end[])() __attribute__((weak));
extern void (*__init_array_start[])() __attribute__((weak));
extern void (*__init_array_end[])() __attribute__((weak));
extern void (*__fini_array_start[])() __attribute__((weak));
extern void (*__fini_array_end[])() __attribute__((weak));

extern "C" __attribute__((used, section(".text.unlikely"))) int _start()
{
    SysBase = *(struct ExecBase**)4UL;
    unsigned long count = __preinit_array_end - __preinit_array_start;
    for (unsigned long i = 0; i < count; i++)
        __preinit_array_start[i]();
    count = __init_array_end - __init_array_start;
    for (unsigned long i = 0; i < count; i++)
        __init_array_start[i]();
    int rc = main();
    count = __fini_array_end - __fini_array_start;
    for (unsigned long i = count; i > 0; i--)
        __fini_array_start[i - 1]();
    return rc;
}

void* operator new(unsigned long n)
{
    unsigned long* p = (unsigned long*)AllocMem(n + sizeof(unsigned long), MEMF_ANY | MEMF_CLEAR);
    if (!p)
        return 0;
    *p = n + sizeof(unsigned long);
    return p + 1;
}
void* operator new[](unsigned long n) { return operator new(n); }
void operator delete(void* p)
{
    if (!p)
        return;
    unsigned long* q = (unsigned long*)p - 1;
    FreeMem(q, *q);
}
void operator delete[](void* p) { operator delete(p); }
void operator delete(void* p, unsigned long) { operator delete(p); }
void operator delete[](void* p, unsigned long) { operator delete(p); }

extern "C" void __cxa_pure_virtual()
{
    for (;;)
        ;
}
