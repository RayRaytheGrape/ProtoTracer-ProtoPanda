// MPU6050 / MPU9250 head motion and compass (Proto Panda).
//
// The chip is told apart by WHO_AM_I. An MPU9250/9255 also has an AK8963 magnetometer: the
// MPU is put in I2C bypass mode (INT_PIN_CFG 0x37 = 0x02) and the AK8963 then answers at 0x0C
// on the same bus. With a calibrated compass the heading is absolute (0 = magnetic north) and no
// longer drifts: the gyro gives the smooth, fast part and the compass slowly pulls it to north
// (tilt-compensated, so looking up/down/sideways doesn't move it). When the field looks wrong
// (strength or dip angle off, e.g. near a speaker, steel or a power wire) it falls back to the
// gyro alone until the field looks right again. An MPU6050 (or an MPU6500 without a compass)
// works exactly as before.
//
// Compass calibration ("Calibrate compass" in Settings, or {"cmd":"imu","magcal":"start"} from
// the Pi page/app): turn the head slowly through every direction for 20-60 s. It fits the
// readings to an ellipsoid: hard iron (the magnet in the head, a fixed offset) and soft iron
// (a 3x3 matrix), see CompassFit.h, and keeps the result in NVS ("ppmag").
//
// The MPU shares the OLED's I2C bus (SDA GPIO8, SCL GPIO9, address 0x68, or 0x69 with AD0 high).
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
#include "CompassFit.h"
#include <esp_heap_caps.h>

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
    inline const char *chip = "MPU6050";

    // ── compass (AK8963 inside an MPU9250) ──
    namespace Mag
    {
        constexpr uint8_t kAddr = 0x0C;
        inline bool found = false;
        inline float asa[3] = {1, 1, 1};      // factory sensitivity adjustment
        inline float raw[3] = {0, 0, 0};      // uT, accel frame, before calibration
        inline float cal[3] = {0, 0, 0};      // uT, accel frame, calibrated
        inline bool fresh = false;            // a new reading arrived this tick
        inline CompassFit::Result calib;      // calib.ok = calibrated
        inline float magHeading = 0, dip = 0, dipRef = 0, fieldNow = 0;
        inline bool dipRefSet = false;
        inline uint32_t lastGoodMs = 0, lastReadMs = 0;
        inline bool everGood = false;
        inline float corr = 0;                // added to the gyro heading
        inline uint8_t failCount = 0;
        // "none" no magnetometer, "uncal" not calibrated, "ok" compass is steering the heading,
        // "bad" field looks wrong right now: gyro only
        inline const char *State()
        {
            if (!found) return "none";
            if (!calib.ok) return "uncal";
            return everGood && millis() - lastGoodMs < 1500 ? "ok" : "bad";
        }

        // calibration session
        enum class Cal : uint8_t { Off, Run, Done, Failed };
        inline Cal cal_ = Cal::Off;
        constexpr int kMax = 800;
        inline float (*buf)[3] = nullptr;
        inline int n = 0;
        inline float mn[3], mx[3];
        inline uint32_t calStartMs = 0, calSendMs = 0, calEndMs = 0;
        inline float coverage = 0;
        inline const char *calWhy = "";
        inline CompassFit::Result lastFit;
    }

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
    inline bool WriteRegAt(uint8_t dev, uint8_t reg, uint8_t v)
    {
        const uint8_t b[2] = {reg, v};
        return lgfx::i2c::transactionWrite(IMU_I2C_PORT, dev, b, 2, IMU_I2C_FREQ).has_value();
    }
    inline bool ReadRegsAt(uint8_t dev, uint8_t reg, uint8_t *dst, size_t n)
    {
        return lgfx::i2c::transactionWriteRead(IMU_I2C_PORT, dev, &reg, 1, dst, n, IMU_I2C_FREQ).has_value();
    }
    inline bool WriteReg(uint8_t reg, uint8_t v) { return WriteRegAt(addr, reg, v); }
    inline bool ReadRegs(uint8_t reg, uint8_t *dst, size_t n) { return ReadRegsAt(addr, reg, dst, n); }

    inline bool Is6500Family() { return whoAmI == 0x70 || whoAmI == 0x71 || whoAmI == 0x73 || whoAmI == 0x74 || whoAmI == 0x75; }

    // AK8963 behind the MPU's bypass switch. Returns true if it answers.
    inline bool MagBegin()
    {
        Mag::found = false;
        WriteReg(0x6A, 0x00);                      // USER_CTRL: I2C master off (so bypass can work)
        if (!WriteReg(0x37, 0x02)) return false;   // INT_PIN_CFG: BYPASS_EN
        delay(10);
        uint8_t wia = 0;
        if (!ReadRegsAt(Mag::kAddr, 0x00, &wia, 1) || wia != 0x48) return false;
        uint8_t asa[3] = {128, 128, 128};
        WriteRegAt(Mag::kAddr, 0x0A, 0x00); delay(10);   // power down
        WriteRegAt(Mag::kAddr, 0x0A, 0x0F); delay(10);   // fuse ROM access
        ReadRegsAt(Mag::kAddr, 0x10, asa, 3);
        WriteRegAt(Mag::kAddr, 0x0A, 0x00); delay(10);
        if (!WriteRegAt(Mag::kAddr, 0x0A, 0x16)) return false;  // 16-bit, continuous 100 Hz
        delay(10);
        for (int i = 0; i < 3; ++i) Mag::asa[i] = (asa[i] - 128) * 0.5f / 128.0f + 1.0f;
        Mag::found = true;
        return true;
    }

    // New reading -> Mag::raw (uT, turned into the accelerometer's axes). False if none/overflow.
    inline bool MagRead()
    {
        uint8_t b[8];   // ST1, HXL..HZH, ST2 (reading ST2 releases the data registers)
        if (!ReadRegsAt(Mag::kAddr, 0x02, b, sizeof(b)))
        {
            if (++Mag::failCount > 50) { Mag::found = false; Serial.println("[IMU] lost the compass"); }
            return false;
        }
        Mag::failCount = 0;
        if (!(b[0] & 0x01) || (b[7] & 0x08)) return false;   // no new data / magnetic overflow
        auto s16 = [&](int i) { return int16_t(uint16_t(b[i + 1]) << 8 | b[i]); };
        constexpr float kUT = 4912.0f / 32760.0f;   // 0.15 uT per LSB in 16-bit mode
        const float mx = s16(1) * kUT * Mag::asa[0], my = s16(3) * kUT * Mag::asa[1], mz = s16(5) * kUT * Mag::asa[2];
        // AK8963 axes vs the accel/gyro: X_acc = Y_mag, Y_acc = X_mag, Z_acc = -Z_mag
        Mag::raw[0] = my; Mag::raw[1] = mx; Mag::raw[2] = -mz;
        return true;
    }

    inline bool Probe()
    {
        for (uint8_t cand : {uint8_t(0x68), uint8_t(0x69)})
        {
            addr = cand;
            uint8_t who = 0;
            if (!ReadRegs(0x75, &who, 1) || who == 0x00 || who == 0xFF) continue;
            whoAmI = who;   // 0x68 genuine MPU6050 (clones 0x72/0x98), 0x70 MPU6500, 0x71 MPU9250, 0x73 MPU9255
            if (!WriteReg(0x6B, 0x80)) continue;   // reset
            delay(60);
            bool ok = WriteReg(0x6B, 0x01)         // wake, clock from gyro X PLL
                   && WriteReg(0x1A, 0x03)         // DLPF ~44 Hz
                   && WriteReg(0x19, 0x04)         // 200 Hz sample rate
                   && WriteReg(0x1B, 0x08)         // gyro +-500 deg/s
                   && WriteReg(0x1C, 0x08);        // accel +-4 g
            if (ok && Is6500Family()) WriteReg(0x1D, 0x03);   // MPU6500/9250 accel DLPF ~44 Hz
            if (ok)
            {
                // Any chip: try the compass (an MPU6050 just has nothing at 0x0C).
                MagBegin();
                chip = Mag::found ? (who == 0x73 ? "MPU9255" : "MPU9250") : who == 0x70 ? "MPU6500" : who == 0x71 ? "MPU9250" : "MPU6050";
                return true;
            }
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
        tempC = Is6500Family() ? s16(6) / 333.87f + 21.0f : s16(6) / 340.0f + 36.53f;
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
    inline void SaveMag()
    {
        Preferences p;
        if (!p.begin("ppmag", false)) return;
        if (!Mag::calib.ok) { p.clear(); p.end(); return; }
        p.putBytes("off", Mag::calib.offset, sizeof(Mag::calib.offset));
        p.putBytes("S", Mag::calib.S, sizeof(Mag::calib.S));
        p.putFloat("field", Mag::calib.fieldUT);
        p.putFloat("rms", Mag::calib.rms);
        p.putBool("full", Mag::calib.full);
        p.end();
    }
    inline void LoadMag()
    {
        Preferences p;
        Mag::calib = CompassFit::Result();
        if (!p.begin("ppmag", true)) return;
        if (p.isKey("off") && p.isKey("S"))
        {
            p.getBytes("off", Mag::calib.offset, sizeof(Mag::calib.offset));
            p.getBytes("S", Mag::calib.S, sizeof(Mag::calib.S));
            Mag::calib.fieldUT = p.getFloat("field", 0);
            Mag::calib.rms = p.getFloat("rms", 0);
            Mag::calib.full = p.getBool("full", false);
            Mag::calib.ok = Mag::calib.fieldUT > 10.0f;
        }
        p.end();
    }
    inline void Load()
    {
        LoadMag();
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
        if (Mag::calib.ok) Mag::corr = heading;   // compass: heading stays absolute, only level here
        else Mag::corr = 0.0f;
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
                if (Mag::calib.ok) Mag::corr = heading; else Mag::corr = 0.0f;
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

    // ── compass calibration ──
    inline void EndReaction();
    inline bool MagCalRunning() { return Mag::cal_ == Mag::Cal::Run; }

    inline void MagCalReport(bool force)
    {
        if (!sendLine) return;
        const uint32_t now = millis();
        if (!force && now - Mag::calSendMs < 250) return;
        Mag::calSendMs = now;
        char line[240];
        if (Mag::cal_ == Mag::Cal::Run)
            snprintf(line, sizeof(line), "#PP {\"type\":\"magcal\",\"state\":\"run\",\"cov\":%.2f,\"n\":%d,\"t\":%lu}\n",
                     Mag::coverage, Mag::n, static_cast<unsigned long>((now - Mag::calStartMs) / 1000));
        else if (Mag::cal_ == Mag::Cal::Done)
            snprintf(line, sizeof(line), "#PP {\"type\":\"magcal\",\"state\":\"done\",\"ok\":true,\"field\":%.1f,\"rms\":%.3f,\"cov\":%.2f,\"soft\":%s,\"off\":[%.0f,%.0f,%.0f]}\n",
                     Mag::calib.fieldUT, Mag::calib.rms, Mag::calib.coverage, Mag::calib.full ? "true" : "false",
                     Mag::calib.offset[0], Mag::calib.offset[1], Mag::calib.offset[2]);
        else if (Mag::cal_ == Mag::Cal::Failed)
            snprintf(line, sizeof(line), "#PP {\"type\":\"magcal\",\"state\":\"failed\",\"why\":\"%s\",\"cov\":%.2f,\"n\":%d}\n",
                     Mag::calWhy, Mag::coverage, Mag::n);
        else
            snprintf(line, sizeof(line), "#PP {\"type\":\"magcal\",\"state\":\"off\",\"cal\":%s}\n", Mag::calib.ok ? "true" : "false");
        sendLine(line);
    }

    inline void MagCalFree()
    {
        if (Mag::buf) { heap_caps_free(Mag::buf); Mag::buf = nullptr; }
    }

    // Returns false (with a reason) when there is no compass.
    inline bool MagCalStart(const char **why = nullptr)
    {
        if (!found || !Mag::found) { if (why) *why = "no compass (needs an MPU9250)"; return false; }
        if (!Mag::buf)
            Mag::buf = static_cast<float (*)[3]>(heap_caps_malloc(sizeof(float[3]) * Mag::kMax, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
        if (!Mag::buf) Mag::buf = static_cast<float (*)[3]>(heap_caps_malloc(sizeof(float[3]) * Mag::kMax, MALLOC_CAP_8BIT));
        if (!Mag::buf) { if (why) *why = "out of memory"; return false; }
        EndReaction();
        Mag::n = 0;
        Mag::coverage = 0;
        for (int i = 0; i < 3; ++i) { Mag::mn[i] = 1e9f; Mag::mx[i] = -1e9f; }
        Mag::cal_ = Mag::Cal::Run;
        Mag::calStartMs = millis();
        Mag::calWhy = "";
        Serial.println("[IMU] compass calibration started");
        MagCalReport(true);
        return true;
    }

    inline void MagCalCancel()
    {
        if (Mag::cal_ == Mag::Cal::Off) return;
        Mag::cal_ = Mag::Cal::Off;
        MagCalFree();
        MagCalReport(true);
    }

    inline void MagCalClear()
    {
        MagCalCancel();
        Mag::calib = CompassFit::Result();
        Mag::dipRefSet = false;
        Mag::everGood = false;
        SaveMag();
        MagCalReport(true);
    }

    inline void MagCalFinish()
    {
        if (Mag::cal_ != Mag::Cal::Run) return;
        const CompassFit::Result r = CompassFit::Fit(Mag::buf, Mag::n);
        Mag::lastFit = r;
        Mag::calEndMs = millis();
        if (r.ok)
        {
            const float before = heading;
            Mag::calib = r;
            Mag::dipRefSet = false;
            Mag::everGood = false;
            Mag::corr = before + yaw;   // keep the shown heading until the compass takes over
            SaveMag();
            Mag::cal_ = Mag::Cal::Done;
            Serial.printf("[IMU] compass calibrated: field %.1f uT, error %.1f%%, %s, offset %.0f %.0f %.0f uT\n", r.fieldUT, r.rms * 100,
                          r.full ? "hard+soft iron" : "hard iron", r.offset[0], r.offset[1], r.offset[2]);
        }
        else
        {
            Mag::cal_ = Mag::Cal::Failed;
            Mag::calWhy = r.why;
            Serial.printf("[IMU] compass calibration failed: %s (%d samples, %.0f%% of directions, spread %.2f)\n", r.why, Mag::n, r.coverage * 100, r.spread);
        }
        MagCalFree();
        MagCalReport(true);
    }

    inline void MagCalSample(uint32_t now)
    {
        if (Mag::cal_ == Mag::Cal::Done || Mag::cal_ == Mag::Cal::Failed)
        {
            if (now - Mag::calEndMs > 4000) Mag::cal_ = Mag::Cal::Off;   // result stays on screen a few seconds
            return;
        }
        if (Mag::cal_ != Mag::Cal::Run) return;
        if (Mag::fresh && Mag::n < Mag::kMax)
        {
            // keep a sample only once it has moved a little from the last one, so holding still
            // doesn't fill the buffer with one direction
            bool keep = Mag::n == 0;
            if (!keep)
            {
                const float *l = Mag::buf[Mag::n - 1];
                const float d0 = Mag::raw[0] - l[0], d1 = Mag::raw[1] - l[1], d2 = Mag::raw[2] - l[2];
                keep = d0 * d0 + d1 * d1 + d2 * d2 > 2.5f * 2.5f;
            }
            if (keep)
            {
                for (int i = 0; i < 3; ++i)
                {
                    Mag::buf[Mag::n][i] = Mag::raw[i];
                    Mag::mn[i] = std::min(Mag::mn[i], Mag::raw[i]);
                    Mag::mx[i] = std::max(Mag::mx[i], Mag::raw[i]);
                }
                ++Mag::n;
                if (Mag::n % 10 == 0)
                {
                    const float c[3] = {(Mag::mn[0] + Mag::mx[0]) / 2, (Mag::mn[1] + Mag::mx[1]) / 2, (Mag::mn[2] + Mag::mx[2]) / 2};
                    Mag::coverage = CompassFit::Coverage(Mag::buf, Mag::n, c);
                }
            }
        }
        const uint32_t t = now - Mag::calStartMs;
        // From 15 s on, try the fit every 2 s and stop early once it is clearly good (soft iron
        // fitted from well spread readings), or once any good fit exists after 45 s. Otherwise it
        // stops at 60 s with whatever it has.
        static uint32_t lastTry = 0;
        bool finish = t > 60000 || Mag::n >= Mag::kMax;
        if (!finish && t > 15000 && Mag::n >= 150 && now - lastTry > 2000)
        {
            lastTry = now;
            const CompassFit::Result trial = CompassFit::Fit(Mag::buf, Mag::n);
            finish = trial.ok && ((trial.full && trial.spread >= 0.22f) || t > 45000);
        }
        if (finish) MagCalFinish();
        else MagCalReport(false);
    }

    // Tilt-compensated compass, fused with the gyro heading.
    inline void MagUpdate(uint32_t now, float dt)
    {
        if (!Mag::found || !Mag::calib.ok) return;
        if (!Mag::fresh) return;
        static uint32_t lastMs = 0;
        dt = std::min(0.2f, (now - lastMs) * 0.001f);   // time since the last compass reading
        lastMs = now;
        CompassFit::Apply(Mag::calib, Mag::raw, Mag::cal);
        Mag::fieldNow = sqrtf(Dot(Mag::cal, Mag::cal));
        float fwd[3];
        Cross(nodAx, up0, fwd);   // the way the face points (nodAx x up)
        float h, dip;
        if (!CompassFit::Heading(Mag::cal, g, fwd, h, dip)) return;
        Mag::magHeading = h;
        Mag::dip = dip;
        const float rel = Mag::fieldNow / Mag::calib.fieldUT;
        const float an = sqrtf(Dot(a, a));
        bool good = rel > 0.82f && rel < 1.18f && an > 0.8f && an < 1.2f;   // field strength right, not jerking around
        if (good)
        {
            if (!Mag::dipRefSet) { Mag::dipRef = dip; Mag::dipRefSet = true; }
            if (fabsf(dip - Mag::dipRef) > 12.0f) good = false;                       // field bent: something magnetic nearby
            else Mag::dipRef += (dip - Mag::dipRef) * 0.002f;
        }
        if (!good) return;
        float cur = fmodf(-yaw + Mag::corr, 360.0f);
        if (cur < 0) cur += 360.0f;
        float err = fmodf(h - cur + 540.0f, 360.0f) - 180.0f;
        if (!Mag::everGood || now - Mag::lastGoodMs > 10000) Mag::corr += err;          // first fix, or back after a while: jump
        else
        {
            // Ease in: ~1 s while moving (the gyro is good short-term), faster while the head is
            // still (the gyro adds nothing then; the compass readings just get averaged).
            // dt here is the time since the last compass reading.
            const float tau = stillSinceMs ? 0.4f : 1.0f;
            Mag::corr += err * (1.0f - expf(-dt / tau));
        }
        Mag::corr = fmodf(Mag::corr, 360.0f);
        Mag::everGood = true;
        Mag::lastGoodMs = now;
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
            Serial.printf("[IMU] %s at 0x%02X (WHO_AM_I 0x%02X), %s, compass %s\n", chip, addr, whoAmI, learned ? "mounting learned" : "not set up yet",
                          !Mag::found ? "none" : Mag::calib.ok ? "calibrated" : "not calibrated");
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
            Serial.println("[IMU] no MPU6050/MPU9250 on SDA8/SCL9 (0x68/0x69)");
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
        char line[160];
        // cmp: none / uncal (hdg relative to the last recenter) or ok / bad (hdg from magnetic north)
        if (Mag::found)
            snprintf(line, sizeof(line), "#PP {\"type\":\"imu\",\"hdg\":%.1f,\"pitch\":%.1f,\"roll\":%.1f,\"cmp\":\"%s\",\"fld\":%.0f}\n",
                     heading, pitch, roll, Mag::State(), Mag::calib.ok ? Mag::fieldNow : sqrtf(Dot(Mag::raw, Mag::raw)));
        else
            snprintf(line, sizeof(line), "#PP {\"type\":\"imu\",\"hdg\":%.1f,\"pitch\":%.1f,\"roll\":%.1f,\"cmp\":\"none\"}\n", heading, pitch, roll);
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
                if (Probe()) { found = true; failCount = 0; Serial.printf("[IMU] %s found at 0x%02X\n", chip, addr); lastUs = micros(); }
            }
            return;
        }
        if (now - lastReadMs < 8) return;   // ~100 Hz is plenty
        lastReadMs = now;
        float acc[3], gyr[3];
        if (!ReadRaw(acc, gyr))
        {
            if (++failCount > 20) { found = false; nextProbeMs = now + 2000; Serial.println("[IMU] lost the IMU"); EndReaction(); MagCalCancel(); }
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
        // Compass: about 50 readings a second (the AK8963 makes 100).
        Mag::fresh = false;
        if (Mag::found && now - Mag::lastReadMs >= 18) { Mag::lastReadMs = now; Mag::fresh = MagRead(); }
        MagCalSample(now);
        MagUpdate(now, dt);

        float h = fmodf(-yaw + Mag::corr, 360.0f);
        if (h < 0) h += 360.0f;
        heading = h;

        // Pitch / roll relative to the level pose.
        float fwd[3];
        Cross(up0, nodAx, fwd);
        // looking down by +t turns g by -t around nodAx: its component along (up0 x nodAx) grows as +sin(t)
        pitch = atan2f(Dot(g, fwd), Dot(g, up0)) * 57.29578f;
        roll = atan2f(Dot(g, nodAx), Dot(g, up0)) * 57.29578f;

        if (setup != Setup::None) SetupSample(now, acc, gyr);
        else if (!MagCalRunning()) Gestures(now, dt);   // no Dizzy while turning the head round to calibrate

        SendState(now);
    }
}
