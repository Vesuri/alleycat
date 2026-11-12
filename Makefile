# Alley Cat: Atari 8-bit 6502 -> Amiga 500 68000 static translation.
ATR_NAME := Alley_Cat_1983_Synapse_Software_US_k_file.atr
ATR      := ref/$(ATR_NAME)
ATR_URL  := https://archive.org/download/a8b_Alley_Cat_1983_Synapse_Software_US_k_file/$(ATR_NAME)

.PHONY: all fetch inspect

all: inspect

# Download the original once into ignored ref/; inspect verifies the pinned hash.
fetch: $(ATR)
$(ATR):
	mkdir -p ref
	curl -fsSL -o "$@.part" "$(ATR_URL)"
	mv "$@.part" "$@"

inspect: $(ATR)
	python3 tools/inspect_atr.py "$(ATR)"
