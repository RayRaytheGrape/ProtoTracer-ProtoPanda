// Host test for the MPU9250 compass in src/Peripherals/HeadMotion.h.
//
//   g++ -std=c++17 -O2 -DPROTOPANDA -Ihost-tests/imu-shim host-tests/head_motion_compass.cpp -o /tmp/hmc && /tmp/hmc
//
// Simulates a head wearing a sensor at an odd angle, with a permanent magnet next to it (big hard
// iron), mild soft iron, gyro bias, and noise, and talks to the real HeadMotion code through a
// fake I2C bus (MPU registers + AK8963 behind the bypass switch). Checks:
//   1. chip detection (MPU9250 with compass, MPU6050 without)
//   2. calibration by turning the head round, result kept in NVS
//   3. heading accuracy against the truth while looking around, tilted and nodding
//   4. no drift over 3 minutes with a gyro bias the auto-learning can't remove (head never still)
//   5. a nearby magnet / power wire: falls back to the gyro, heading holds, compass returns
// Runs twice: a crooked mount, and Ray's (board standing up, X up, chip forward, tipped left),
// including "Set up motion" learning the mounting and the nod / shake / tilt reactions.
#include <cstdio>
#include <random>
#include "../src/Peripherals/HeadMotion.h"

// ── maths ──
struct M3 { double a[3][3]; };
static M3 Mul(const M3 &x, const M3 &y) { M3 o{}; for (int i = 0; i < 3; ++i) for (int j = 0; j < 3; ++j) for (int k = 0; k < 3; ++k) o.a[i][j] += x.a[i][k] * y.a[k][j]; return o; }
static M3 T(const M3 &x) { M3 o; for (int i = 0; i < 3; ++i) for (int j = 0; j < 3; ++j) o.a[i][j] = x.a[j][i]; return o; }
static M3 RotZ(double t) { return {{{cos(t), -sin(t), 0}, {sin(t), cos(t), 0}, {0, 0, 1}}}; }
static M3 RotX(double t) { return {{{1, 0, 0}, {0, cos(t), -sin(t)}, {0, sin(t), cos(t)}}}; }
static M3 RotY(double t) { return {{{cos(t), 0, sin(t)}, {0, 1, 0}, {-sin(t), 0, cos(t)}}}; }
static void MulV(const M3 &m, const double *v, double *o) { for (int i = 0; i < 3; ++i) o[i] = m.a[i][0] * v[0] + m.a[i][1] * v[1] + m.a[i][2] * v[2]; }
constexpr double D2R = M_PI / 180;

// ── the simulated world ──
// World frame: x east, y north, z up. Head frame: x right, y forward (face), z up.
// yaw: positive turns the head left (CCW from above), so compass heading = -yaw.
struct Pose { double yaw, pitch, roll; };   // radians; pitch + = looking up, roll + = right ear down
static M3 HeadToWorld(const Pose &p) { return Mul(RotZ(p.yaw), Mul(RotX(p.pitch), RotY(p.roll))); }
static double TrueHeading(const Pose &p)
{
    double f[3], y[3] = {0, 1, 0};
    MulV(HeadToWorld(p), y, f);
    double h = atan2(f[0], f[1]) / D2R;
    return h < 0 ? h + 360 : h;
}

static M3 gMount = Mul(RotX(30 * D2R), RotZ(-70 * D2R));   // sensor -> head: mounted crooked
static Pose gPose{0, 0, 0}, gPrev{0, 0, 0};
static bool gHasMag = true;
static uint8_t gWho = 0x71;
static bool gBypass = false;
static double gEarth[3];
static double gHard[3] = {180, -260, 420};          // uT, the head's magnet + magnetised screws (sensor frame)
static double gSoft[3][3] = {{1.06, 0.04, 0.0}, {0.04, 0.95, -0.03}, {0.0, -0.03, 1.0}};
static double gExtra[3] = {0, 0, 0};                // a disturbance in the world frame (uT)
static double gGyroBias[3] = {0.8, -0.5, 0.6};      // deg/s
static double gDt = 0.01;
static std::mt19937 gRng(7);
static std::normal_distribution<double> gN(0, 1);

static M3 SensorToWorld(const Pose &p) { return Mul(HeadToWorld(p), gMount); }

bool FakeI2cWrite(uint8_t addr, const uint8_t *b, size_t n)
{
    if (addr == 0x68) { if (n >= 2 && b[0] == 0x37) gBypass = b[1] & 0x02; return true; }
    if (addr == 0x0C) return gHasMag && gBypass;
    return false;
}

static void Put16BE(uint8_t *d, double v) { const int16_t s = int16_t(std::max(-32768.0, std::min(32767.0, std::round(v)))); d[0] = uint8_t(s >> 8); d[1] = uint8_t(s); }
static void Put16LE(uint8_t *d, double v) { const int16_t s = int16_t(std::max(-32768.0, std::min(32767.0, std::round(v)))); d[0] = uint8_t(s); d[1] = uint8_t(s >> 8); }

bool FakeI2cRead(uint8_t addr, uint8_t reg, uint8_t *dst, size_t n)
{
    const M3 Rs = SensorToWorld(gPose), RsT = T(Rs);
    if (addr == 0x68)
    {
        if (reg == 0x75) { dst[0] = gWho; return true; }
        if (reg == 0x3B && n == 14)
        {
            double up[3], upw[3] = {0, 0, 1};
            MulV(RsT, upw, up);   // the accelerometer feels "up" at 1 g when still
            // angular rate from the change of orientation: R_prev^T R_now = I + [w]x dt
            const M3 d = Mul(T(SensorToWorld(gPrev)), Rs);
            const double w[3] = {(d.a[2][1] - d.a[1][2]) / 2 / gDt, (d.a[0][2] - d.a[2][0]) / 2 / gDt, (d.a[1][0] - d.a[0][1]) / 2 / gDt};
            for (int i = 0; i < 3; ++i)
            {
                Put16BE(dst + i * 2, (up[i] + gN(gRng) * 0.01) * 8192);
                Put16BE(dst + 8 + i * 2, (w[i] / D2R + gGyroBias[i] + gN(gRng) * 0.05) * 65.5);
            }
            Put16BE(dst + 6, (30 - 21) * 333.87);
            return true;
        }
        memset(dst, 0, n);
        return true;
    }
    if (addr == 0x0C)
    {
        if (!gHasMag || !gBypass) return false;
        if (reg == 0x00) { dst[0] = 0x48; return true; }
        if (reg == 0x10) { for (size_t i = 0; i < n; ++i) dst[i] = 128; return true; }
        if (reg == 0x02 && n == 8)
        {
            double fw[3] = {gEarth[0] + gExtra[0], gEarth[1] + gExtra[1], gEarth[2] + gExtra[2]}, fs[3], m[3];
            MulV(RsT, fw, fs);
            for (int i = 0; i < 3; ++i) m[i] = gHard[i] + gSoft[i][0] * fs[0] + gSoft[i][1] * fs[1] + gSoft[i][2] * fs[2] + gN(gRng) * 0.4;
            // accel frame -> AK8963 frame: X_mag = Y_acc, Y_mag = X_acc, Z_mag = -Z_acc
            const double mag[3] = {m[1], m[0], -m[2]};
            dst[0] = 0x01;
            for (int i = 0; i < 3; ++i) Put16LE(dst + 1 + i * 2, mag[i] / 0.15);
            dst[7] = 0x10;
            return true;
        }
        memset(dst, 0, n);
        return true;
    }
    return false;
}

// ── driving it ──
static void Step(const Pose &p)
{
    gPrev = gPose;
    gPose = p;
    gFakeUs += uint64_t(gDt * 1e6);
    HeadMotion::Tick();
}
static float Err(float a, float b) { float e = fmodf(a - b + 540.0f, 360.0f) - 180.0f; return fabsf(e); }

static int failures = 0;
#define CHECK(c, ...) do { if (!(c)) { ++failures; printf("FAIL: " __VA_ARGS__); printf("\n"); } else { printf("ok:   " __VA_ARGS__); printf("\n"); } } while (0)

static void Boot()
{
    gBypass = false;
    HeadMotion::found = false;
    HeadMotion::Mag::found = false;
    HeadMotion::Mag::everGood = false;
    HeadMotion::Mag::dipRefSet = false;
    HeadMotion::Mag::corr = 0;
    HeadMotion::yaw = 0;
    HeadMotion::Begin(true);
    // Mounting as "Set up motion" would learn it: up and the nod axis in sensor coordinates.
    const M3 hs = T(gMount);   // head -> sensor
    double up[3], z[3] = {0, 0, 1}, nod[3], mx[3] = {-1, 0, 0};
    MulV(hs, z, up); MulV(hs, mx, nod);
    for (int i = 0; i < 3; ++i) { HeadMotion::up0[i] = float(up[i]); HeadMotion::nodAx[i] = float(nod[i]); }
    HeadMotion::learned = true;
    for (int i = 0; i < 300; ++i) Step(gPose);   // settle
}

static int Run()
{
    Serial.quiet = false;
    const double dip = 64 * D2R, B = 49;   // mid-latitude field
    gEarth[0] = 0; gEarth[1] = B * cos(dip); gEarth[2] = -B * sin(dip);
    HeadMotion::sendLine = [](const char *) {};

    // 1. MPU6050: no compass, same behaviour as before
    gWho = 0x68; gHasMag = false;
    Boot();
    CHECK(HeadMotion::found && !HeadMotion::Mag::found && !strcmp(HeadMotion::chip, "MPU6050") && !strcmp(HeadMotion::Mag::State(), "none"),
          "MPU6050 detected without a compass (%s, cmp %s)", HeadMotion::chip, HeadMotion::Mag::State());
    const char *why = "";
    CHECK(!HeadMotion::MagCalStart(&why), "calibration refused on an MPU6050 (%s)", why);

    // 2. MPU9250 found, not calibrated
    gWho = 0x71; gHasMag = true;
    gFakeNvs.clear();
    Boot();
    CHECK(HeadMotion::Mag::found && !strcmp(HeadMotion::chip, "MPU9250") && !strcmp(HeadMotion::Mag::State(), "uncal"),
          "MPU9250 + AK8963 detected via bypass (%s, cmp %s)", HeadMotion::chip, HeadMotion::Mag::State());

    // 2b. "Set up motion" learns the mounting itself: hold still, then nod (down first)
    {
        HeadMotion::learned = false;
        for (float &v : HeadMotion::nodAx) v = 0;
        HeadMotion::nodAx[2] = 1;
        HeadMotion::Orthogonalize();
        HeadMotion::StartSetup();
        double tt = 0;
        while (HeadMotion::setup == HeadMotion::Setup::Still && tt < 5) { tt += gDt; Step(gPose); }
        tt = 0;
        const Pose s0 = gPose;
        while (HeadMotion::setup == HeadMotion::Setup::Nod && tt < 7)
        {
            tt += gDt;
            Step({s0.yaw, s0.pitch - 20 * D2R * sin(2 * M_PI * 1.2 * tt), s0.roll});   // nod: look down first
        }
        const M3 hs = T(gMount);
        double up[3], z[3] = {0, 0, 1}, nod[3], mx[3] = {-1, 0, 0};
        MulV(hs, z, up); MulV(hs, mx, nod);
        double du = 0, dn = 0;
        for (int i = 0; i < 3; ++i) { du += up[i] * HeadMotion::up0[i]; dn += nod[i] * HeadMotion::nodAx[i]; }
        CHECK(HeadMotion::learned && du > cos(3 * D2R) && dn > cos(5 * D2R),
              "Set up motion learned the mounting (up off by %.1f deg, nod axis off by %.1f deg)",
              acos(std::min(1.0, du)) / D2R, acos(std::min(1.0, dn)) / D2R);
        for (int i = 0; i < 300; ++i) Step(gPose);
    }

    // 2c. nod / shake / tilt reactions in this mounting
    {
        static uint8_t face = 0;
        static const char *names[] = {"Neutral", "Happy", "Doubt", "Confused", "Dizzy"};
        HeadMotion::findFace = [](const char *n) { for (int i = 0; i < 5; ++i) if (!strcmp(n, names[i])) return i; return -1; };
        HeadMotion::getFace = [] { return face; };
        HeadMotion::setFace = [](uint8_t f) { face = f; };
        HeadMotion::enabled = true;
        auto gesture = [&](const char *what, int expect, auto pose, double secs) {
            face = 0;
            HeadMotion::EndReaction();
            HeadMotion::cooldownUntilMs = 0;
            for (int i = 0; i < 150; ++i) Step(gPose);
            const Pose s0 = gPose;
            int seen = 0;
            for (double tt = 0; tt < secs; tt += gDt) { Step(pose(s0, tt)); if (face) seen = face; }
            for (int i = 0; i < 80; ++i) { Step(pose(s0, secs)); if (face && !seen) seen = face; }
            CHECK(seen == expect, "%s -> %s (got %s)", what, names[expect], names[seen]);
            for (int i = 0; i < 400; ++i) Step(s0);
        };
        gesture("nod", 1, [](Pose s, double t) { return Pose{s.yaw, s.pitch - 25 * D2R * sin(2 * M_PI * 2 * t), s.roll}; }, 1.6);
        gesture("shake", 2, [](Pose s, double t) { return Pose{s.yaw + 30 * D2R * sin(2 * M_PI * 2 * t), s.pitch, s.roll}; }, 0.75);   // short: a long shake is Dizzy
        gesture("tilt", 3, [](Pose s, double t) { return Pose{s.yaw, s.pitch, s.roll + 30 * D2R * std::min(1.0, t / 0.3)}; }, 1.2);
        HeadMotion::getFace = nullptr; HeadMotion::setFace = nullptr;
    }

    // 3. calibration: turn the head every way like a person would (not a perfect sphere sweep)
    CHECK(HeadMotion::MagCalStart(&why), "calibration starts");
    double t = 0;
    while (HeadMotion::MagCalRunning() && t < 70)
    {
        t += gDt;
        Step({1.1 * t, 55 * D2R * sin(0.9 * t), 50 * D2R * sin(0.37 * t + 1)});
    }
    const auto &c = HeadMotion::Mag::calib;
    printf("      calibrated after %.0f s: field %.1f uT (true %.0f), error %.1f%%, coverage %.0f%%, %s, offset %.0f %.0f %.0f (true %.0f %.0f %.0f)\n",
           t, c.fieldUT, B, c.rms * 100, c.coverage * 100, c.full ? "hard+soft" : "hard only", c.offset[0], c.offset[1], c.offset[2], gHard[0], gHard[1], gHard[2]);
    CHECK(c.ok && fabsf(c.fieldUT - B) < 3 && t < 61, "calibration found the magnet offset and the Earth's field");
    CHECK(fabs(c.offset[0] - gHard[0]) < 4 && fabs(c.offset[1] - gHard[1]) < 4 && fabs(c.offset[2] - gHard[2]) < 4, "hard iron within 4 uT");

    // reboot: calibration comes back from NVS
    Boot();
    CHECK(HeadMotion::Mag::calib.ok && !strcmp(HeadMotion::Mag::State(), "ok"), "calibration kept across a reboot, compass locked (cmp %s)", HeadMotion::Mag::State());

    // 4. accuracy: look around, nod, tilt
    float worst = 0;
    for (int k = 0; k < 24; ++k)
    {
        const double yaw = (k * 47 % 360) * D2R;
        const Pose p{yaw, ((k * 13) % 70 - 35) * D2R, ((k * 29) % 50 - 25) * D2R};
        // turn there over 1 s, then hold 3 s
        Pose s = gPose;
        s.yaw = p.yaw + remainder(s.yaw - p.yaw, 2 * M_PI);   // turn the short way round (the gyro tops out at 500 deg/s)
        for (int i = 1; i <= 100; ++i) { const double f = i / 100.0; Step({s.yaw + (p.yaw - s.yaw) * f, s.pitch + (p.pitch - s.pitch) * f, s.roll + (p.roll - s.roll) * f}); }
        for (int i = 0; i < 300; ++i) Step(p);
        worst = std::max(worst, Err(HeadMotion::heading, float(TrueHeading(p))));
        if (getenv("V")) printf("      pose %2d yaw %3.0f pitch %+3.0f roll %+3.0f: true %5.1f got %5.1f mag %5.1f cmp %s dip %.1f ref %.1f fld %.1f\n", k, yaw / D2R, p.pitch / D2R, p.roll / D2R, TrueHeading(p), HeadMotion::heading, HeadMotion::Mag::magHeading, HeadMotion::Mag::State(), HeadMotion::Mag::dip, HeadMotion::Mag::dipRef, HeadMotion::Mag::fieldNow);
    }
    CHECK(worst < 4.0f, "heading within 4 deg of the truth looking around (worst %.1f deg)", worst);

    // fast turn: the gyro keeps up, no lag waiting for the compass
    {
        const Pose s = gPose;
        float w = 0;
        for (int i = 1; i <= 50; ++i) { const Pose p{s.yaw + 90 * D2R * i / 50.0, s.pitch, s.roll}; Step(p); w = std::max(w, Err(HeadMotion::heading, float(TrueHeading(p)))); }
        CHECK(w < 6.0f, "90 deg turn in half a second tracked (worst %.1f deg)", w);
    }

    // 5. three minutes of constant small head movement: no drift
    {
        float w = 0;
        const Pose s = gPose;
        for (int i = 0; i < 18000; ++i)
        {
            const double tt = i * gDt;
            const Pose p{s.yaw + 40 * D2R * sin(0.2 * tt), 8 * D2R * sin(1.7 * tt), 5 * D2R * sin(1.1 * tt)};
            Step(p);
            if (i > 200) w = std::max(w, Err(HeadMotion::heading, float(TrueHeading(p))));
        }
        CHECK(w < 5.0f, "3 minutes moving with gyro bias: heading stays within 5 deg (worst %.1f deg)", w);
    }

    // 6. disturbance: 60 uT from a speaker / power wire for 6 s -> gyro only, heading holds
    {
        const Pose p = gPose;
        gExtra[0] = 45; gExtra[2] = 40;
        bool sawBad = false;
        float w = 0;
        for (int i = 0; i < 600; ++i) { Step(p); if (i > 250) { sawBad |= !strcmp(HeadMotion::Mag::State(), "bad"); w = std::max(w, Err(HeadMotion::heading, float(TrueHeading(p)))); } }
        CHECK(sawBad, "wrong field noticed (cmp bad)");
        CHECK(w < 5.0f, "heading held on the gyro during the disturbance (worst %.1f deg)", w);
        gExtra[0] = gExtra[2] = 0;
        for (int i = 0; i < 300; ++i) Step(p);
        CHECK(!strcmp(HeadMotion::Mag::State(), "ok"), "compass back once the field is right (cmp %s)", HeadMotion::Mag::State());
    }

    // 7. recenter with a compass keeps north
    {
        const float before = HeadMotion::heading;
        HeadMotion::Recenter();
        for (int i = 0; i < 5; ++i) Step(gPose);
        CHECK(Err(HeadMotion::heading, before) < 1.0f, "recenter doesn't move the compass heading (%.1f -> %.1f)", before, HeadMotion::heading);
    }

    // 8. a lazy calibration (only turning round, never tipping) is refused
    {
        HeadMotion::MagCalStart(&why);
        double tt = 0;
        while (HeadMotion::MagCalRunning() && tt < 70) { tt += gDt; Step({0.8 * tt, 5 * D2R * sin(tt), 0}); }
        CHECK(HeadMotion::Mag::cal_ == HeadMotion::Mag::Cal::Failed && HeadMotion::Mag::calib.ok,
              "spin-only calibration rejected, old calibration kept (%s)", HeadMotion::Mag::calWhy);
    }

    return failures;
}

int main()
{
    // Mount 1: crooked (tipped 30 deg, turned -70 deg).
    printf("== crooked mount ==\n");
    Run();
    // Mount 2: Ray's: board standing up, its X axis pointing up, chip face forward, tipped a bit
    // to the left. Sensor axes in head coordinates: x -> up, y -> right, z -> forward.
    printf("\n== standing up, X up, chip forward, 8 deg left ==\n");
    const M3 upright = {{{0, 1, 0}, {0, 0, 1}, {1, 0, 0}}};
    gMount = Mul(RotY(-8 * D2R), upright);
    gFakeNvs.clear();
    gPose = gPrev = {0, 0, 0};
    Run();
    printf(failures ? "\n%d FAILED\n" : "\nall passed\n", failures);
    return failures ? 1 : 0;
}
