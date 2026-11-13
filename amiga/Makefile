# Alley Cat: the Amiga build (m68k-amiga-elf-gcc, 68000).
#
#   cd amiga && . ./env.sh && make      out/AlleyCat (the executable) and out/AlleyCat.elf
#   make clean                          remove obj/ and out/
#   ./run.sh, ./debug.sh, ./diag_run.sh on the A500 setup (docs/amiga-build.md)
#
# make does not track -D values or OPT: `make clean` after changing them. Paths stay relative
# to this directory, since the repository's own path may contain spaces.

OUT     := out/AlleyCat
VASM    ?= vasmm68k_mot
OBJDUMP ?= m68k-amiga-elf-objdump
ELF2HUNK ?= elf2hunk
# make's built-in CC and AS would shadow ?=.
ifeq ($(origin CC),default)
CC      := m68k-amiga-elf-gcc
endif
ifeq ($(origin AS),default)
AS      := m68k-amiga-elf-as
endif
SUPPORT := $(dir $(shell which $(CC)))../../support
SDKDIR  := $(dir $(shell which $(CC)))../m68k-amiga-elf/sys-include

REPO      := ..
AMIGA_SRC := $(REPO)/src/platform/amiga
FRAMEWORK := $(AMIGA_SRC)/framework

$(shell mkdir -p obj out)

# The runtime first: its _start must be the first byte of the first code hunk.
CXX_SRCS := \
    $(AMIGA_SRC)/GCCRuntime.cpp \
    $(AMIGA_SRC)/main.cpp \
    $(FRAMEWORK)/AmigaHardware.cpp \
    $(FRAMEWORK)/Bitmap.cpp \
    $(FRAMEWORK)/CopperList.cpp \
    $(FRAMEWORK)/Palette.cpp \
    $(FRAMEWORK)/Palette24Bit.cpp \
    $(FRAMEWORK)/Sprite.cpp \
    $(FRAMEWORK)/Util.cpp
FRAMEWORK_ASM_SRCS := \
    $(FRAMEWORK)/AmigaHardwareAssembler.s \
    $(FRAMEWORK)/BitmapAssembler.s \
    $(FRAMEWORK)/CopperListAssembler.s \
    $(FRAMEWORK)/UtilAssembler.s

CXX_OBJS           := $(addprefix obj/,$(notdir $(CXX_SRCS:.cpp=.o)))
FRAMEWORK_ASM_OBJS := $(addprefix obj/,$(notdir $(FRAMEWORK_ASM_SRCS:.s=.o)))
SUPPORT_OBJS       := obj/gcc8_c_support.o obj/gcc8_a_support.o
OBJECTS            := $(CXX_OBJS) $(SUPPORT_OBJS) $(FRAMEWORK_ASM_OBJS)

vpath %.cpp $(AMIGA_SRC) $(FRAMEWORK)
vpath %.s   $(FRAMEWORK)

OPT      ?= -O2 -fomit-frame-pointer
WARN     := -Wall -Wno-unused-function -Wno-unused-parameter
CCFLAGS  := -g -MP -MMD -m68000 -msoft-float $(OPT) -nostdlib \
            -fno-tree-loop-distribution -ffunction-sections -fdata-sections $(WARN)
CPPFLAGS := $(CCFLAGS) -fno-rtti -fno-exceptions -fno-use-cxa-atexit -std=gnu++17 \
            -fpermissive -Wno-write-strings -Wno-pointer-arith \
            -include $(FRAMEWORK)/SASCCompat.h -I$(FRAMEWORK) -I$(FRAMEWORK)/compat-include \
            -I$(AMIGA_SRC)
ASFLAGS  := -mcpu=68000 -g --register-prefix-optional -I$(SDKDIR)
# -m68010 only for the framework's getVBR (movec vbr,d0); the link audit still rejects any
# post-68000 instruction that reaches the executable.
VASMFLAGS := -m68010 -Felf -quiet -x -no-opt -nowarn=62
LDFLAGS  := -Wl,--emit-relocs,--gc-sections,-Ttext=0,-Map=$(OUT).map

.PHONY: all clean pins
.DELETE_ON_ERROR:

all: $(OUT)

# The toolchain against its pins (manifest/amiga.tsv), before anything is built with it.
pins:
	bash $(REPO)/tools/amiga_pins.sh build
$(OBJECTS) $(OUT).elf $(OUT): | pins

# elf2hunk -s drops the HUNK_SYMBOL table: the debuggers read the ELF.
$(OUT): $(OUT).elf $(REPO)/tools/link_audit.sh
	$(ELF2HUNK) $(OUT).elf $@ -s

$(OUT).elf: $(OBJECTS) $(REPO)/tools/link_audit.sh
	$(CC) $(CCFLAGS) $(LDFLAGS) $(OBJECTS) -o $@
	$(OBJDUMP) --disassemble --no-show-raw-ins -S $@ > $(OUT).s
	bash $(REPO)/tools/link_audit.sh $@ $(OUT).s || { rm -f $@; exit 1; }

obj/%.o: %.cpp
	$(CC) $(CPPFLAGS) -c -o $@ $<

# The toolchain's CRT, with its _start renamed: GCCRuntime.cpp's returns main's code.
obj/gcc8_c_support.o: $(SUPPORT)/gcc8_c_support.c
	$(CC) $(CCFLAGS) -D_start=alleyCatUnusedSharedStart -c -o $@ $<

obj/gcc8_a_support.o: $(SUPPORT)/gcc8_a_support.s
	$(AS) $(ASFLAGS) -o $@ $<

$(FRAMEWORK_ASM_OBJS): obj/%.o: %.s
	$(VASM) $(VASMFLAGS) -o $@ $<

clean:
	rm -rf obj out

-include $(CXX_OBJS:.o=.d) obj/gcc8_c_support.d
