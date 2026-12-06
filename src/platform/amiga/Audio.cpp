// The sound's Amiga half (docs/runtime.md, "The sound"): its chip memory, Paula's four channels
// and the LED filter. sound.cpp makes the voices; the VBI delivery hands each frame's to
// audioFlush (VbiDelivery.cpp).
//
// From Rescue on Fractalus's PlatformAmiga.cpp (docs/donor-changes.md): audioInit and
// audioShutdown (the channels down before they are programmed, CIA-A PRA bit 1 saved, the filter
// off, and the reverse), wait_rasterlines and flush_paula (a voice whose waveform changed is
// restarted, every such channel behind one DMA-off window sized from the slowest long outgoing
// loop; a voice with the same waveform takes its period and volume live). Changed: the voices
// come whole from sound.cpp, not from a want table filled by the donor's engines; the chip memory
// is one AllocMem block before the takeover, not a chip BSS hunk; the window's raster lines are
// counted into g_soundStats; a stream that follows a stream (O16) is queued live: Paula takes
// AUDxLC and AUDxLEN at its loop's end, so the frame's samples follow the last frame's whole.

#include <proto/exec.h>
#include <exec/memory.h>
#include <hardware/dmabits.h>

#include "framework/AmigaHardware.h"
#include "runtime.h"
#include "Takeover.h"

namespace {

// Paula's channels: AUD0 at $DFF0A0 ... AUD3 at $DFF0D0; LC +0, LEN +4, PER +6, VOL +8.
inline volatile uint32_t& audLc(int c) { return *(volatile uint32_t*)(0xDFF0A0 + 16 * c); }
inline volatile uint16_t& audLen(int c) { return *(volatile uint16_t*)(0xDFF0A4 + 16 * c); }
inline volatile uint16_t& audPer(int c) { return *(volatile uint16_t*)(0xDFF0A6 + 16 * c); }
inline volatile uint16_t& audVol(int c) { return *(volatile uint16_t*)(0xDFF0A8 + 16 * c); }

// Paula's shortest period, loaded into a restarting channel for its DMA-off window (the donor's).
const uint16_t kPaulaMinPer = 124;

const uint32_t kBuffersSize = kSoundChannels * 2 * kSoundLoop;
const uint32_t kChipSize = kBuffersSize + kSoundNoise + 31 * kSoundGated;
uint8_t* s_chip = 0;

uint32_t s_lc[kSoundChannels];
uint16_t s_len[kSoundChannels];
uint16_t s_per[kSoundChannels];
uint8_t s_shape[kSoundChannels];        // the shape each channel was given last
uint8_t s_savedPra = 0x02;
bool s_started = false;

// `lines` raster line transitions of VHPOSR's vertical byte; a cap so it never hangs (the
// donor's).
void waitRasterLines(uint16_t lines)
{
    uint8_t prev = (uint8_t)(*vhposrPointer >> 8);
    uint32_t guard = 0;
    while (lines) {
        uint8_t now = (uint8_t)(*vhposrPointer >> 8);
        if (now != prev) {
            prev = now;
            lines--;
        }
        if (++guard > 200000u)
            break;
    }
}

}  // namespace

bool audioAlloc()
{
    s_chip = (uint8_t*)AllocMem(kChipSize, MEMF_CHIP | MEMF_CLEAR);
    if (!s_chip)
        return false;
    for (int c = 0; c < kSoundChannels; c++)
        for (int b = 0; b < 2; b++) {
            g_sound.buffer[c][b] = (int8_t*)(s_chip + (2 * c + b) * kSoundLoop);
            g_sound.bufferChip[c][b] = (uint32_t)g_sound.buffer[c][b];
        }
    g_sound.noise = (int8_t*)(s_chip + kBuffersSize);
    g_sound.noiseChip = (uint32_t)g_sound.noise;
    g_sound.gated = (int8_t*)(s_chip + kBuffersSize + kSoundNoise);
    g_sound.gatedChip = (uint32_t)g_sound.gated;
    return true;
}

// After the takeover and soundInit: the four channels down, then each silent on its first buffer
// (soundInit's silent voice), the filter off (POKEY has none), the DMA on.
void audioStart()
{
    AmigaHardware::setDMAChannels(DMAF_AUDIO, false);
    for (int c = 0; c < kSoundChannels; c++) {
        audVol(c) = 0;
        audLc(c) = s_lc[c] = g_sound.bufferChip[c][0];
        audLen(c) = s_len[c] = 1;
        audPer(c) = s_per[c] = 256;
        s_shape[c] = kShapeSilent;
    }
    s_savedPra = (uint8_t)(*ciaapraPointer & 0x02);
    *ciaapraPointer |= 0x02;
    AmigaHardware::setDMAChannels(DMAF_AUDIO, true);
    s_started = true;
}

// The voices whose bits are in `changed`, from the VBI: a new waveform behind one DMA-off window,
// a new period or volume live, and a stream after a stream queued live. A stream's loop is one
// NTSC frame at most, shorter than the PAL frame: the buffer the next stream is built into has
// started playing its successor by then.
void audioFlush(const SoundVoice v[kSoundChannels], uint8_t changed)
{
    uint8_t restart = 0;
    for (int c = 0; c < kSoundChannels; c++) {
        if (!(changed & (1 << c)))
            continue;
        bool stream = v[c].shape == kShapeStream && s_shape[c] == kShapeStream;
        s_shape[c] = v[c].shape;
        if (stream) {
            audLc(c) = s_lc[c] = v[c].chip;
            audLen(c) = s_len[c] = v[c].words;
            audPer(c) = s_per[c] = v[c].period;
            audVol(c) = v[c].volume;
        } else if (v[c].chip != s_lc[c] || v[c].words != s_len[c]) {
            restart |= (uint8_t)(1 << c);
        } else {
            audPer(c) = s_per[c] = v[c].period;
            audVol(c) = v[c].volume;
        }
    }
    if (!restart)
        return;
    // Off for longer than the countdown in flight plus a sample at the period loaded (HRM
    // 5-2-7): the period still loaded only for a long outgoing loop, whose wrap is far; a short
    // one wraps to the new waveform by itself first (the donor's measure).
    uint16_t maxPer = 0;
    for (int c = 0; c < kSoundChannels; c++) {
        if (!(restart & (1 << c)))
            continue;
        if (s_len[c] > 31 && s_per[c] > maxPer)
            maxPer = s_per[c];
        audPer(c) = s_per[c] = kPaulaMinPer;
    }
    uint16_t lines = (uint16_t)(maxPer / 227 + 3);
    if (lines < 7)
        lines = 7;
    if (lines > 160)
        lines = 160;
    *dmaconPointer = restart;
    waitRasterLines(lines);
    for (int c = 0; c < kSoundChannels; c++) {
        if (!(restart & (1 << c)))
            continue;
        audLc(c) = s_lc[c] = v[c].chip;
        audLen(c) = s_len[c] = v[c].words;
        audPer(c) = s_per[c] = v[c].period;
        audVol(c) = v[c].volume;
    }
    *dmaconPointer = (uint16_t)(DMAF_SETCLR | restart);
    g_soundStats.restarts++;
    g_soundStats.waited += lines;
}

// The exact reverse: volumes, then the DMA, then the filter as it was found.
void audioStop()
{
    if (!s_started)
        return;
    for (int c = 0; c < kSoundChannels; c++)
        audVol(c) = 0;
    AmigaHardware::setDMAChannels(DMAF_AUDIO, false);
    *ciaapraPointer = (uint8_t)((*ciaapraPointer & (uint8_t)~0x02) | s_savedPra);
    s_started = false;
}

void audioFree()
{
    if (s_chip)
        FreeMem(s_chip, kChipSize);
    s_chip = 0;
}
