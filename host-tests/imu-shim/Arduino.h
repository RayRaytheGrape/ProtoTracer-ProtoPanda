// Minimal Arduino shim for host tests of src/Peripherals/HeadMotion.h (time is driven by the test).
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cstdarg>
#include <cmath>
#include <algorithm>
inline uint64_t gFakeUs = 0;
inline uint32_t millis() { return uint32_t(gFakeUs / 1000); }
inline uint32_t micros() { return uint32_t(gFakeUs); }
inline void delay(uint32_t ms) { gFakeUs += uint64_t(ms) * 1000; }
template <class T> inline T constrain(T v, T lo, T hi) { return v < lo ? lo : v > hi ? hi : v; }
struct FakeSerial
{
    bool quiet = false;
    int printf(const char *f, ...) { if (quiet) return 0; va_list a; va_start(a, f); int n = vprintf(f, a); va_end(a); return n; }
    void println(const char *s) { if (!quiet) puts(s); }
};
inline FakeSerial Serial;
