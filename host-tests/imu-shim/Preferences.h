#pragma once
#include <map>
#include <string>
#include <vector>
// In-memory NVS: survives "reboots" within one test run (same as the real flash).
inline std::map<std::string, std::map<std::string, std::vector<uint8_t>>> gFakeNvs;
class Preferences
{
    std::string ns;
    std::map<std::string, std::vector<uint8_t>> &M() { return gFakeNvs[ns]; }
    template <class T> void put(const char *k, T v) { std::vector<uint8_t> b(sizeof(T)); memcpy(b.data(), &v, sizeof(T)); M()[k] = b; }
    template <class T> T get(const char *k, T d) { auto it = M().find(k); if (it == M().end() || it->second.size() != sizeof(T)) return d; T v; memcpy(&v, it->second.data(), sizeof(T)); return v; }
public:
    bool begin(const char *n, bool) { ns = n; return true; }
    void end() {}
    void clear() { M().clear(); }
    bool isKey(const char *k) { return M().count(k) > 0; }
    void putBool(const char *k, bool v) { put(k, v); }
    bool getBool(const char *k, bool d) { return get(k, d); }
    void putFloat(const char *k, float v) { put(k, v); }
    float getFloat(const char *k, float d) { return get(k, d); }
    void putUChar(const char *k, uint8_t v) { put(k, v); }
    size_t putBytes(const char *k, const void *p, size_t n) { M()[k] = std::vector<uint8_t>((const uint8_t *)p, (const uint8_t *)p + n); return n; }
    size_t getBytes(const char *k, void *p, size_t n) { auto it = M().find(k); if (it == M().end()) return 0; size_t c = std::min(n, it->second.size()); memcpy(p, it->second.data(), c); return c; }
};
