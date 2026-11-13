// SHA-256 of a buffer (sha256.cpp).
#pragma once

// uint8_t and the rest come from the framework's SASCCompat.h, which the Makefile includes first.

void sha256(const uint8_t* data, uint32_t size, uint8_t out[32]);
