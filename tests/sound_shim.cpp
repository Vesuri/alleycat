// The sound model built for the host (make test-sound, tests/sound_diff.py): src/runtime/sound.cpp
// with host buffers at stand-in chip addresses, and its voices for ctypes.

#include <stdint.h>
#include <string.h>

#include "runtime.h"

alignas(4) static int8_t s_buffers[kSoundChannels][2][kSoundLoop];
alignas(4) static int8_t s_noise[kSoundNoise];
alignas(4) static int8_t s_gated[31 * kSoundGated];
static SoundVoice s_voices[kSoundChannels];

extern "C" {
const uint32_t sound_buffer_chip = 0x40000;     // channel c's buffer b at + (2c + b) x $1000
const uint32_t sound_noise_chip = 0x50000;
const uint32_t sound_gated_chip = 0x60000;

void sound_init()
{
    for (int c = 0; c < kSoundChannels; c++)
        for (int b = 0; b < 2; b++) {
            g_sound.buffer[c][b] = s_buffers[c][b];
            g_sound.bufferChip[c][b] = sound_buffer_chip + (uint32_t)(2 * c + b) * 0x1000;
        }
    g_sound.noise = s_noise;
    g_sound.noiseChip = sound_noise_chip;
    g_sound.gated = s_gated;
    g_sound.gatedChip = sound_gated_chip;
    soundInit();
}

// AUDF1, AUDC1 ... AUDF4, AUDC4, AUDCTL: 0, or the model's stop; `changed` the channels' bits
const char* sound_update(const uint8_t* regs, uint8_t* changed)
{
    return soundUpdate(regs, s_voices, *changed);
}

// a voice: shape, m, window, start, words, period, volume, chip, ticks
void sound_voice(int c, uint32_t* out)
{
    const SoundVoice& v = s_voices[c];
    out[0] = v.shape;
    out[1] = v.m;
    out[2] = v.window;
    out[3] = v.start;
    out[4] = v.words;
    out[5] = v.period;
    out[6] = v.volume;
    out[7] = v.chip;
    out[8] = v.ticks;
}

// its samples, 2 x words
void sound_samples(int c, int8_t* out)
{
    memcpy(out, s_voices[c].samples, 2u * s_voices[c].words);
}

uint32_t sound_divider(const uint8_t* regs, int c)
{
    bool fast;
    return soundDivider(regs, c, fast);
}

uint16_t sound_period(uint32_t ticks) { return soundPeriod(ticks); }

void sound_stats(uint32_t* out)
{
    out[0] = g_soundStats.updates;
    out[1] = g_soundStats.rendered;
}
}
