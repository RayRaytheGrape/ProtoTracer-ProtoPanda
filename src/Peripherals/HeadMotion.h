// MPU6050 head motion (Proto Panda).
//
// The MPU6050 shares the OLED's I2C bus (SDA GPIO8, SCL GPIO9, address 0x68, or 0x69 with AD0 high).
// It is read with the same LovyanGFX I2C driver (port 0) the OLED uses, from the main loop, so the
// two never talk over each other.
//
// What it gives:
//   - Head reactions on the face: nod -> Happy, shake -> Doubt, long shake or a spin -> Dizzy,
//     tilt (hold the head sideways) -> Confused. Each one is a face you pick in Settings ("Off" turns it off).
//     The face goes back to what it was once the move is over.
//   - Heading (0..360, clockwise, relative to where you last pressed Recenter) plus pitch and roll,
//     sent to the Pi as  #PP {"type":"imu","hdg":..,"pitch":..,"roll":..}  about 10 times a second.
//     The Pi's planes radar turns with it.
//
// The sensor can be mounted any way round. "Set up head motion" (Settings) learns it:
// hold still 2 s (gravity = up, gyro bias), then nod a few times starting downward (nod axis).
// Until then the sensor axis that lies most level is used as the nod axis.
// An MPU6050 has no compass, so the heading is from the gyro only; it creeps a few degrees a minute.
// Recenter (Settings, or {"cmd":"imu","recenter":true} from the Pi) levels and zeroes it.
#pragma once

#include <Arduino.h>
#include <Preferences.h>
#include <math.h>
#include <algorithm>
#include <lgfx/v1/platforms/common.hpp>
#include "../BoardPins.h"

#ifndef IMU_I2C_PORT
#define IMU_I2C_PORT 0          // same LovyanGFX port as the M5UnitGLASS2/OLED driver
#endif
#ifndef IMU_I2C_FREQ
#define IMU_I2C_FREQ 400000
#endif

namespace HeadMotion
{
    // ── public state ──
    inline bool found = false;
    inline uint8_t addr = 0;
    inline uint8_t whoAmI = 0;
    inline bool enabled = true;           // face reactions (heading is always sent while the sensor is there)
    inline float heading = 0.0f;          // degrees, clockwise, 0..360
    inline float pitch = 0.0f;            // degrees, + = looking down
    inline float roll = 0.0f;             // degrees
    inline float tempC = 0.0f;
    inline bool learned = false;          // mounting learned with "Set up head motion"

    enum class React : uint8_t { Nod, Shake, Tilt, Dizzy, Count };
    inline uint8_t reactFace[4] = {255, 255, 255, 255};  // face index per reaction, 254 = off, 255 = default by name
    constexpr uint8_t kOff = 254;
    inline const char *ReactLabel(React r)
    {
        static const char *const n[] = {"Nod face", "Shake face", "Tilt face", "Dizzy face"};
        return n[int(r)];
    }

    // Set by the caller (main.cpp / OledMenu) so this file stays free of the menu headers.
    inline int (*findFace)(const char *) = nullptr;
    inline uint8_t (*getFace)() = nullptr;
    inline void (*setFace)(uint8_t) = nullptr;
    inline bool (*busy)() = nullptr;      // media, games or boop own the face right now
    inline void (*sendLine)(const char *) = nullptr;  // "#PP ..." to the Pi
    inline void (*onNod)() = nullptr;     // any clear nod, even while busy (slot machine lever)

    // ── internals ──
    inline float g[3] = {0, 0, 1};        // filtered gravity ("up" as the accelerometer sees it), sensor frame, unit
    inline float up0[3] = {0, 0, 1};      // up when level (reference pose)
    inline float nodAx[3] = {1, 0, 0};    // nod axis (+ rotation = looking down)
    inline float bias[3] = {0, 0, 0};     // gyro bias, deg/s
    inline float w[3] = {0, 0, 0};        // bias-corrected gyro, deg/s
    inline float a[3] = {0, 0, 1};        // accel, g
    inline float yaw = 0.0f;              // integrated, CCW positive
    inline uint32_t lastUs = 0, lastReadMs = 0, lastSendMs = 0, stillSinceMs = 0;
    inline float lastSentHdg = -999.0f, lastSentPitch = -999.0f;
    inline uint8_t failCount = 0;
    inline uint32_t nextProbeMs = 0;
    inline bool begun = false;

    inline float Dot(const float *x, const float *y) { return x[0] * y[0] + x[1] * y[1] + x[2] * y[2]; }
    inline void Cross(const float *x, const float *y, float *o)
    {
        const float r0 = x[1] * y[2] - x[2] * y[1], r1 = x[2] * y[0] - x[0] * y[2], r2 = x[0] * y[1] - x[1] * y[0];
        o[0] = r0; o[1] = r1; o[2] = r2;
    }
    inline bool Norm(float *v)
    {
        const float n = sqrtf(Dot(v, v));
        if (n < 1e-6f) return false;
        v[0] /= n; v[1] /= n; v[2] /= n;
        return true;
    }
    // Make nodAx perpendicular to up0.
    inline void Orthogonalize()
    {
        const float d = Dot(nodAx, up0);
        for (int i = 0; i < 3; ++i) nodAx[i] -= d * up0[i];
        if (!Norm(nodAx))
        {
            // pick the sensor axis most perpendicular to up
            int best = 0;
            for (int i = 1; i < 3; ++i) if (fabsf(up0[i]) < fabsf(up0[best])) best = i;
            nodAx[0] = nodAx[1] = nodAx[2] = 0; nodAx[best] = 1;
            const float d2 = Dot(nodAx, up0);
            for (int i = 0; i < 3; ++i) nodAx[i] -= d2 * up0[i];
            Norm(nodAx);
        }
    }

    // ── I2C ──
    inline bool WriteReg(uint8_t reg, uint8_t v)
    {
        const uint8_t b[2] = {reg, v};
        return lgfx::i2c::transactionWrite(IMU_I2C_PORT, addr, b, 2, IMU_I2C_FREQ).has_value();
    }
    inline bool ReadRegs(uint8_t reg, uint8_t *dst, size_t n)
    {
        return lgfx::i2c::transactionWriteRead(IMU_I2C_PORT, addr, &reg, 1, dst, n, IMU_I2C_FREQ).has_value();
    }

    inline bool Probe()
    {
        for (uint8_t cand : {uint8_t(0x68), uint8_t(0x69)})
        {
            addr = cand;
            uint8_t who = 0;
            if (!ReadRegs(0x75, &who, 1) || who == 0x00 || who == 0xFF) continue;
            whoAmI = who;   // 0x68 genuine MPU6050; clones answer 0x70/0x72/0x98 etc. and work the same
            if (!WriteReg(0x6B, 0x80)) continue;   // reset
            delay(60);
            bool ok = WriteReg(0x6B, 0x01)         // wake, clock from gyro X PLL
                   && WriteReg(0x1A, 0x03)         // DLPF ~44 Hz
                   && WriteReg(0x19, 0x04)         // 200 Hz sample rate
                   && WriteReg(0x1B, 0x08)         // gyro +-500 deg/s
                   && WriteReg(0x1C, 0x08);        // accel +-4 g
            if (ok) return true;
        }
        addr = 0;
        return false;
    }

    // Raw read: accel in g, gyro in deg/s (bias NOT removed).
    inline bool ReadRaw(float *acc, float *gyr)
    {
        uint8_t b[14];
        if (!ReadRegs(0x3B, b, sizeof(b))) return false;
        auto s16 = [&](int i) { return int16_t(uint16_t(b[i]) << 8 | b[i + 1]); };
        for (int i = 0; i < 3; ++i)
        {
            acc[i] = s16(i * 2) / 8192.0f;
            gyr[i] = s16(8 + i * 2) / 65.5f;
        }
        tempC = s16(6) / 340.0f + 36.53f;
        return true;
    }

    // ── settings ──
    inline void Save()
    {
        Preferences p;
        if (!p.begin("ppimu", false)) return;
        p.putBool("on", enabled);
        p.putBool("learned", learned);
        p.putBytes("up0", up0, sizeof(up0));
        p.putBytes("nod", nodAx, sizeof(nodAx));
        p.putBytes("bias", bias, sizeof(bias));
        p.putBytes("faces", reactFace, sizeof(reactFace));
        p.end();
    }
    inline void Load()
    {
        Preferences p;
        if (!p.begin("ppimu", true)) return;
        enabled = p.getBool("on", true);
        learned = p.getBool("learned", false);
        if (p.isKey("up0")) p.getBytes("up0", up0, sizeof(up0));
        if (p.isKey("nod")) p.getBytes("nod", nodAx, sizeof(nodAx));
        if (p.isKey("bias")) p.getBytes("bias", bias, sizeof(bias));
        if (p.isKey("faces")) p.getBytes("faces", reactFace, sizeof(reactFace));
        p.end();
        if (!Norm(up0)) { up0[0] = 0; up0[1] = 0; up0[2] = 1; }
        Orthogonalize();
    }

    inline uint8_t FaceFor(React r)
    {
        uint8_t f = reactFace[int(r)];
        if (f == kOff) return kOff;
        if (f == 255 && findFace)
        {
            static const char *const names[] = {"Happy", "Doubt", "Confused", "Dizzy"};
            const int i = findFace(names[int(r)]);
            return i >= 0 ? uint8_t(i) : kOff;
        }
        return f;
    }

    // ── setup procedure (OLED screen) ──
    enum class Setup : uint8_t { None, Still, Nod, Done, Failed };
    inline Setup setup = Setup::None;
    inline uint32_t setupStartMs = 0;
    inline float accSum[3], gyrSum[3], gyrSq = 0;
    inline int nSamples = 0;
    inline float cov[3][3];
    inline float firstMove[3];
    inline bool haveFirst = false;

    inline void StartSetup()
    {
        setup = Setup::Still;
        setupStartMs = millis();
        nSamples = 0;
        gyrSq = 0;
        for (int i = 0; i < 3; ++i) accSum[i] = gyrSum[i] = 0;
    }
    inline void CancelSetup() { setup = Setup::None; }

    // Recenter: current pose becomes level and heading 0.
    inline void Recenter()
    {
        for (int i = 0; i < 3; ++i) up0[i] = g[i];
        Norm(up0);
        Orthogonalize();
        yaw = 0.0f;
        Save();
    }

    inline void SetupSample(uint32_t now, const float *acc, const float *gyr)
    {
        if (setup == Setup::Still)
        {
            // Restart the 2 s window whenever the head moves.
            const float gm = sqrtf(Dot(w, w));
            if (gm > 12.0f) { setupStartMs = now; nSamples = 0; for (int i = 0; i < 3; ++i) accSum[i] = gyrSum[i] = 0; return; }
            for (int i = 0; i < 3; ++i) { accSum[i] += acc[i]; gyrSum[i] += gyr[i]; }
            ++nSamples;
            if (now - setupStartMs >= 2000 && nSamples > 20)
            {
                for (int i = 0; i < 3; ++i) { up0[i] = accSum[i] / nSamples; bias[i] = gyrSum[i] / nSamples; g[i] = up0[i]; }
                Norm(up0); Norm(g);
                setup = Setup::Nod;
                setupStartMs = now;
                haveFirst = false;
                for (auto &r : cov) for (float &c : r) c = 0;
            }
        }
        else if (setup == Setup::Nod)
        {
            // gyro without the part around "up" (turning), so only nodding/tilting counts
            float v[3];
            const float d = Dot(w, up0);
            for (int i = 0; i < 3; ++i) v[i] = w[i] - d * up0[i];
            const float mag = sqrtf(Dot(v, v));
            if (mag > 40.0f)
            {
                if (!haveFirst) { for (int i = 0; i < 3; ++i) firstMove[i] = v[i]; haveFirst = true; }
                for (int i = 0; i < 3; ++i) for (int j = 0; j < 3; ++j) cov[i][j] += v[i] * v[j];
            }
            if (now - setupStartMs >= 5000)
            {
                // main axis of the movement (power iteration)
                float ax[3] = {firstMove[0], firstMove[1], firstMove[2]};
                if (!haveFirst || !Norm(ax)) { setup = Setup::Failed; setupStartMs = now; return; }
                for (int it = 0; it < 30; ++it)
                {
                    float n[3];
                    for (int i = 0; i < 3; ++i) n[i] = cov[i][0] * ax[0] + cov[i][1] * ax[1] + cov[i][2] * ax[2];
                    if (!Norm(n)) break;
                    for (int i = 0; i < 3; ++i) ax[i] = n[i];
                }
                if (Dot(ax, firstMove) < 0) for (float &c : ax) c = -c;  // first move was downward
                for (int i = 0; i < 3; ++i) nodAx[i] = ax[i];
                Orthogonalize();
                learned = true;
                yaw = 0.0f;
                Save();
                setup = Setup::Done;
                setupStartMs = now;
            }
        }
        else if ((setup == Setup::Done || setup == Setup::Failed) && now - setupStartMs > 2500)
            setup = Setup::None;
    }

    // Two short lines for the OLED while setting up.
    inline void SetupText(char *l1, char *l2, size_t cap)
    {
        const uint32_t t = millis() - setupStartMs;
        switch (setup)
        {
        case Setup::Still: snprintf(l1, cap, "Hold still..."); snprintf(l2, cap, "%u.%u s", unsigned((2000 - std::min<uint32_t>(t, 2000)) / 1000), unsigned((2000 - std::min<uint32_t>(t, 2000)) / 100 % 10)); break;
        case Setup::Nod: snprintf(l1, cap, "Nod yes, down first"); snprintf(l2, cap, "%u s left", unsigned((5000 - std::min<uint32_t>(t, 5000)) / 1000 + 1)); break;
        case Setup::Done: snprintf(l1, cap, "Learned!"); snprintf(l2, cap, "Heading zeroed"); break;
        case Setup::Failed: snprintf(l1, cap, "No nod seen"); snprintf(l2, cap, "Try again"); break;
        default: l1[0] = l2[0] = 0; break;
        }
    }

    // ── gesture detection ──
    struct Swing
    {
        int8_t sign = 0;
        uint8_t count = 0;
        uint32_t lastMs = 0;
        float peak = 0;
        void Feed(float rate, uint32_t now)
        {
            constexpr float kRate = 70.0f;      // deg/s to count as a swing
            const float ar = fabsf(rate);
            if (ar > peak) peak = ar;
            if (ar > kRate)
            {
                const int8_t s = rate > 0 ? 1 : -1;
                if (s != sign) { sign = s; ++count; }
                lastMs = now;
            }
        }
        void Reset() { sign = 0; count = 0; peak = 0; }
    };
    inline Swing nodSw, shakeSw;
    inline float spinAcc = 0.0f;
    inline uint32_t spinLastMs = 0;
    inline uint32_t tiltSinceMs = 0, levelSinceMs = 0;

    // ── reactions ──
    inline bool reacting = false;
    inline React reaction = React::Nod;
    inline uint8_t savedFace = 0, shownFace = 0;
    inline uint32_t reactUntilMs = 0, cooldownUntilMs = 0;

    // Face to save in settings: the real one, not a reaction.
    inline uint8_t BaseFace(uint8_t current) { return reacting && current == shownFace ? savedFace : current; }

    inline void EndReaction()
    {
        if (!reacting) return;
        reacting = false;
        if (getFace && setFace && getFace() == shownFace) setFace(savedFace);
        cooldownUntilMs = millis() + 800;
    }

    inline void StartReaction(React r, uint32_t now, uint32_t ms)
    {
        if (!enabled || !getFace || !setFace) return;
        if (busy && busy()) return;
        if (!reacting && int32_t(now - cooldownUntilMs) < 0) return;
        const uint8_t f = FaceFor(r);
        if (f == kOff) return;
        if (!reacting) savedFace = getFace();
        else if (getFace() != shownFace) savedFace = getFace();  // face changed by hand meanwhile
        reacting = true;
        reaction = r;
        shownFace = f;
        reactUntilMs = now + ms;
        setFace(f);
        Serial.printf("[IMU] %s\n", r == React::Nod ? "nod" : r == React::Shake ? "shake" : r == React::Tilt ? "tilt" : "dizzy");
    }

    inline void Gestures(uint32_t now, float dt)
    {
        // rates around the head's own axes
        const float pitchRate = Dot(w, nodAx);
        const float yawRate = Dot(w, g);
        nodSw.Feed(pitchRate, now);
        shakeSw.Feed(yawRate, now);

        // A swing sequence ends after 450 ms without a new swing; then decide what it was.
        auto finish = [&](Swing &s, Swing &other, React r) {
            if (s.count && now - s.lastMs > 450)
            {
                if (r == React::Nod && onNod && s.count >= 2 && s.peak > 1.4f * other.peak) onNod();
                if (s.count >= 3 && s.peak > 1.4f * other.peak)
                {
                    if (r == React::Shake && s.count >= 7) StartReaction(React::Dizzy, now, 3000);
                    else StartReaction(r, now, 2200);
                }
                s.Reset();
                if (other.count == 0) other.peak = 0;
            }
        };
        finish(nodSw, shakeSw, React::Nod);
        finish(shakeSw, nodSw, React::Shake);
        if (!nodSw.count) nodSw.peak *= 0.9f;
        if (!shakeSw.count) shakeSw.peak *= 0.9f;

        // Spin: one way around, more than 300 degrees without stopping.
        if (fabsf(yawRate) > 60.0f && (spinAcc == 0.0f || (yawRate > 0) == (spinAcc > 0)))
        {
            spinAcc += yawRate * dt;
            spinLastMs = now;
        }
        else if (now - spinLastMs > 300) spinAcc = 0.0f;
        if (fabsf(spinAcc) > 300.0f) { spinAcc = 0.0f; StartReaction(React::Dizzy, now, 3000); }

        // Tilt: head held sideways (>20 deg) for half a second while not nodding/shaking.
        const bool calm = fabsf(pitchRate) < 40.0f && fabsf(yawRate) < 40.0f;
        if (fabsf(roll) > 20.0f && calm)
        {
            if (!tiltSinceMs) tiltSinceMs = now;
            levelSinceMs = 0;
            if (now - tiltSinceMs > 500)
            {
                if (!reacting) StartReaction(React::Tilt, now, 1200);
                else if (reaction == React::Tilt) reactUntilMs = std::max(reactUntilMs, now + 400);  // hold while tilted
            }
        }
        else if (fabsf(roll) < 12.0f)
        {
            tiltSinceMs = 0;
        }

        if (reacting)
        {
            if (getFace && getFace() != shownFace) { reacting = false; return; }  // changed by hand: keep it
            if (busy && busy()) { EndReaction(); return; }
            if (int32_t(now - reactUntilMs) >= 0) EndReaction();
        }
    }

    // ── main entry points ──
    // busReady: the OLED driver already set up I2C port 0 on SDA8/SCL9 (otherwise it is set up here).
    inline void Begin(bool busReady)
    {
        begun = true;
        Load();
        if (!busReady) lgfx::i2c::init(IMU_I2C_PORT, BOARD_I2C_SDA, BOARD_I2C_SCL);
        found = Probe();
        if (found)
        {
            Serial.printf("[IMU] MPU6050 at 0x%02X (WHO_AM_I 0x%02X), %s\n", addr, whoAmI, learned ? "mounting learned" : "not set up yet");
            float acc[3], gyr[3];
            if (ReadRaw(acc, gyr))
            {
                for (int i = 0; i < 3; ++i) g[i] = acc[i];
                Norm(g);
                if (!learned) { for (int i = 0; i < 3; ++i) up0[i] = g[i]; Orthogonalize(); }
            }
            stillSinceMs = millis();
        }
        else
        {
            Serial.println("[IMU] no MPU6050 on SDA8/SCL9 (0x68/0x69)");
        }
        lastUs = micros();
        nextProbeMs = millis() + 10000;
    }

    inline void SendState(uint32_t now)
    {
        if (!sendLine) return;
        const bool moved = fabsf(heading - lastSentHdg) > 0.7f || fabsf(pitch - lastSentPitch) > 1.0f;
        if (!(moved && now - lastSendMs >= 100) && now - lastSendMs < 1000) return;
        lastSendMs = now;
        lastSentHdg = heading;
        lastSentPitch = pitch;
        char line[96];
        snprintf(line, sizeof(line), "#PP {\"type\":\"imu\",\"hdg\":%.1f,\"pitch\":%.1f,\"roll\":%.1f}\n", heading, pitch, roll);
        sendLine(line);
    }

    // Call every loop from the main task (same task that draws the OLED).
    inline void Tick()
    {
        if (!begun) return;
        const uint32_t now = millis();
        if (!found)
        {
            // Plugged in later, or a loose wire: look again every 10 s.
            if (int32_t(now - nextProbeMs) >= 0)
            {
                nextProbeMs = now + 10000;
                if (Probe()) { found = true; failCount = 0; Serial.printf("[IMU] MPU6050 found at 0x%02X\n", addr); lastUs = micros(); }
            }
            return;
        }
        if (now - lastReadMs < 8) return;   // ~100 Hz is plenty
        lastReadMs = now;
        float acc[3], gyr[3];
        if (!ReadRaw(acc, gyr))
        {
            if (++failCount > 20) { found = false; nextProbeMs = now + 2000; Serial.println("[IMU] lost the MPU6050"); EndReaction(); }
            return;
        }
        failCount = 0;
        const uint32_t us = micros();
        float dt = (us - lastUs) * 1e-6f;
        lastUs = us;
        if (dt <= 0.0f || dt > 0.2f) dt = 0.01f;

        for (int i = 0; i < 3; ++i) { a[i] = acc[i]; w[i] = gyr[i] - bias[i]; }

        // Gravity follows the gyro, pulled gently toward the accelerometer when it reads about 1 g.
        {
            constexpr float kDeg = 0.017453292f;
            const float wr[3] = {w[0] * kDeg, w[1] * kDeg, w[2] * kDeg};
            float c[3];
            Cross(g, wr, c);              // a world-fixed vector turns the other way in the sensor frame
            for (int i = 0; i < 3; ++i) g[i] += c[i] * dt;
            const float an = sqrtf(Dot(acc, acc));
            if (an > 0.75f && an < 1.25f)
            {
                const float k = 1.0f - expf(-dt / 0.6f);
                for (int i = 0; i < 3; ++i) g[i] += (acc[i] / an - g[i]) * k;
            }
            Norm(g);
        }

        // Still for 2 s: slowly learn the gyro bias so the heading drifts less.
        const float wm = sqrtf(Dot(w, w));
        const float an = sqrtf(Dot(acc, acc));
        if (wm < 3.0f && fabsf(an - 1.0f) < 0.06f)
        {
            if (!stillSinceMs) stillSinceMs = now;
            if (now - stillSinceMs > 2000 && setup == Setup::None)
                for (int i = 0; i < 3; ++i) bias[i] += (gyr[i] - bias[i]) * 0.01f;
        }
        else stillSinceMs = 0;

        // Heading: turn rate around the current up direction. Small rates are ignored while still.
        const float yawRate = Dot(w, g);
        if (!(stillSinceMs && fabsf(yawRate) < 1.0f)) yaw += yawRate * dt;
        float h = fmodf(-yaw, 360.0f);
        if (h < 0) h += 360.0f;
        heading = h;

        // Pitch / roll relative to the level pose.
        float fwd[3];
        Cross(up0, nodAx, fwd);
        // looking down by +t turns g by -t around nodAx: its component along (up0 x nodAx) grows as +sin(t)
        pitch = atan2f(Dot(g, fwd), Dot(g, up0)) * 57.29578f;
        roll = atan2f(Dot(g, nodAx), Dot(g, up0)) * 57.29578f;

        if (setup != Setup::None) SetupSample(now, acc, gyr);
        else Gestures(now, dt);

        SendState(now);
    }
}
