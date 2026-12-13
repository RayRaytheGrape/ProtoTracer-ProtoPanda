#pragma once
#include <cstdint>
#include <cstddef>
// The test provides FakeI2cWrite / FakeI2cRead (its simulated MPU + AK8963).
bool FakeI2cWrite(uint8_t addr, const uint8_t *b, size_t n);
bool FakeI2cRead(uint8_t addr, uint8_t reg, uint8_t *dst, size_t n);
namespace lgfx { namespace i2c {
    struct Res { bool ok; bool has_value() const { return ok; } };
    inline Res init(int, int, int) { return {true}; }
    inline Res transactionWrite(int, int addr, const uint8_t *b, size_t n, uint32_t) { return {FakeI2cWrite(uint8_t(addr), b, n)}; }
    inline Res transactionWriteRead(int, int addr, const uint8_t *w, size_t, uint8_t *r, size_t rn, uint32_t) { return {FakeI2cRead(uint8_t(addr), w[0], r, rn)}; }
} }
