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
RUNTIME   := $(REPO)/src/runtime
FRAMEWORK := $(AMIGA_SRC)/framework
# The translated program, as make gen assembled and proved it (translator/gen.py).
PROGRAM   := $(REPO)/build/gen/program.o
# The OS character set (O9), from the pinned atari800 tarball's AltirraOS (tools/atari_font.py).
FONT_SRC  := $(REPO)/build/font/font.cpp
# The pinned ATR's digest: the executable checks the user's disk against it (O8).
ATR_SHA256 := $(shell awk '{print $$1}' $(REPO)/manifest/originals.sha256)

$(shell mkdir -p obj out)

# The runtime first: its _start must be the first byte of the first code hunk.
CXX_SRCS := \
    $(AMIGA_SRC)/GCCRuntime.cpp \
    $(AMIGA_SRC)/main.cpp \
    $(AMIGA_SRC)/Audio.cpp \
    $(AMIGA_SRC)/Input.cpp \
    $(AMIGA_SRC)/Display.cpp \
    $(AMIGA_SRC)/RealTime.cpp \
    $(AMIGA_SRC)/Takeover.cpp \
    $(AMIGA_SRC)/VbiDelivery.cpp \
    $(RUNTIME)/accesses.cpp \
    $(RUNTIME)/atr.cpp \
    $(RUNTIME)/chips.cpp \
    $(RUNTIME)/clock.cpp \
    $(RUNTIME)/collide.cpp \
    $(RUNTIME)/dlicode.cpp \
    $(RUNTIME)/dlieval.cpp \
    $(RUNTIME)/keep.cpp \
    $(RUNTIME)/labels.cpp \
    $(RUNTIME)/os.cpp \
    $(RUNTIME)/present.cpp \
    $(RUNTIME)/sha256.cpp \
    $(RUNTIME)/sound.cpp \
    $(RUNTIME)/vbi.cpp \
    $(FONT_SRC) \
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

RUNTIME_ASM_SRCS := $(RUNTIME)/entries.s
PRESENT_ASM_OBJ := obj/present_text.o
# The version string (GNU as: its section's retain flag).
VERSION_OBJ := obj/version.o

CXX_OBJS           := $(addprefix obj/,$(notdir $(CXX_SRCS:.cpp=.o)))
FRAMEWORK_ASM_OBJS := $(addprefix obj/,$(notdir $(FRAMEWORK_ASM_SRCS:.s=.o)))
RUNTIME_ASM_OBJS   := $(addprefix obj/,$(notdir $(RUNTIME_ASM_SRCS:.s=.o)))
SUPPORT_OBJS       := obj/gcc8_c_support.o obj/gcc8_a_support.o
OBJECTS            := $(CXX_OBJS) $(SUPPORT_OBJS) $(FRAMEWORK_ASM_OBJS) $(RUNTIME_ASM_OBJS) $(PRESENT_ASM_OBJ) $(VERSION_OBJ) \
                      $(PROGRAM)

vpath %.cpp $(AMIGA_SRC) $(RUNTIME) $(FRAMEWORK) $(REPO)/build/font
vpath %.s   $(FRAMEWORK) $(RUNTIME)

OPT      ?= -O2 -fomit-frame-pointer
# -Wno-volatile-register-var: the OS's inline library calls pass their arguments in register
# variables, which GCC 15 warns about at every call.
WARN     := -Wall -Wno-unused-function -Wno-unused-parameter -Wno-volatile-register-var
CCFLAGS  := -g -MP -MMD -m68000 -msoft-float $(OPT) -nostdlib \
            -fno-tree-loop-distribution -ffunction-sections -fdata-sections $(WARN)
# The framework's blitter queue (framework/UPSTREAM.md): the port queues no blit.
BLITTER_QUEUE := -DBLITTER_QUEUE_SIZE=64
CPPFLAGS := $(CCFLAGS) -fno-rtti -fno-exceptions -fno-use-cxa-atexit -std=gnu++17 \
            -fpermissive -Wno-write-strings -Wno-pointer-arith \
            -include $(FRAMEWORK)/SASCCompat.h -I$(FRAMEWORK) -I$(FRAMEWORK)/compat-include \
            -I$(AMIGA_SRC) -I$(RUNTIME) $(BLITTER_QUEUE)
ASFLAGS  := -mcpu=68000 -g --register-prefix-optional -I$(SDKDIR)
# -m68010 only for the framework's getVBR (movec vbr,d0); the link audit still rejects any
# post-68000 instruction that reaches the executable.
VASMFLAGS := -m68010 -Felf -quiet -x -no-opt -nowarn=62
# The runtime's entry points: plain 68000, as written.
RUNTIME_VASMFLAGS := -m68000 -Felf -quiet -no-opt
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

# DLI_CACHE=-DDLI_TABLE_CHECK checks each batch of table DLIs against the handler's runs and each
# frame placeDlis keeps by its tabSeq against sameFrame, and with -DDLI_TABLE_PLANT too, its plant;
# -DDLI_TABLE_OFF runs the table handlers as the others.
# DLI_CACHE=-DDLI_CACHE_CHECK checks every replay of the DLIs' cache against the handler's run,
# and with -DDLI_CACHE_PLANT too, its plant; -DDLI_CACHE_OFF runs every DLI (dlieval.cpp,
# dlicode.cpp, present.cpp, entries.s; remove obj/dlieval.o, obj/dlicode.o, obj/present.o,
# obj/entries.o and obj/main.o after a change).
obj/dlieval.o obj/dlicode.o obj/present.o obj/main.o: CPPFLAGS += $(DLI_CACHE)

obj/atr.o: $(REPO)/manifest/originals.sha256
obj/atr.o: CPPFLAGS += -DALLEYCAT_ATR_SHA256='"$(ATR_SHA256)"'

$(FONT_SRC): $(REPO)/tools/atari_font.py $(REPO)/manifest/tools.tsv
	python3 $(REPO)/tools/atari_font.py $@

$(PROGRAM):
	@echo "$(PROGRAM) is missing: run make gen at the repository root first"; exit 1

# The toolchain's CRT, with its _start renamed: GCCRuntime.cpp's returns main's code.
obj/gcc8_c_support.o: $(SUPPORT)/gcc8_c_support.c
	$(CC) $(CCFLAGS) -D_start=alleyCatUnusedSharedStart -c -o $@ $<

obj/gcc8_a_support.o: $(SUPPORT)/gcc8_a_support.s
	$(AS) $(ASFLAGS) -o $@ $<

$(VERSION_OBJ): $(AMIGA_SRC)/version.s
	$(AS) $(ASFLAGS) -o $@ $<

$(PRESENT_ASM_OBJ): $(RUNTIME)/present_text.s
	$(AS) $(ASFLAGS) -o $@ $<

$(FRAMEWORK_ASM_OBJS): obj/%.o: %.s
	$(VASM) $(VASMFLAGS) -o $@ $<

$(RUNTIME_ASM_OBJS): obj/%.o: %.s
	$(VASM) $(RUNTIME_VASMFLAGS) $(DLI_CACHE) -o $@ $<

clean:
	rm -rf obj out

-include $(CXX_OBJS:.o=.d) obj/gcc8_c_support.d
