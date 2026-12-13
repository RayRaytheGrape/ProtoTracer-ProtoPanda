// Magnetometer calibration maths (no Arduino dependencies, so host-tests can use it).
//
// Fits the raw samples collected while the head is turned through all orientations to an
// ellipsoid:  |S * (m - offset)| = fieldUT
//   offset  = hard iron (the magnet in the head, and any magnetised steel): a fixed vector that
//             moves with the sensor, so it just shifts every reading.
//   S       = soft iron (iron/steel near the sensor bends the field into an ellipsoid): a symmetric
//             3x3 matrix that turns the ellipsoid back into a sphere.
//   fieldUT = the strength of the Earth's field there (25..65 uT).
// The full 9-parameter fit is tried first; if the samples don't cover enough directions for it
// to be trustworthy, a sphere fit (hard iron only) is used instead.
#pragma once

#include <math.h>
#include <stdint.h>
#include <string.h>

namespace CompassFit
{
    struct Result
    {
        bool ok = false;
        bool full = false;          // soft iron fitted too (false = sphere fit, S = identity)
        float offset[3] = {0, 0, 0};
        float S[3][3] = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}};
        float fieldUT = 0;
        float rms = 0;              // relative RMS error of |calibrated| around fieldUT (0.02 = 2 %)
        float coverage = 0;         // 0..1, share of the 26 sphere directions seen
        float ratio = 1;            // soft-iron axis ratio (1 = round)
        float spread = 0;           // thinnest spread of the samples / field (0 = all in one plane, e.g. only spun round)
        const char *why = "";       // reason when !ok
    };

    // Solve A x = b (n <= 10) by Gaussian elimination with partial pivoting. A, b are destroyed.
    inline bool Solve(double *A, double *b, double *x, int n)
    {
        for (int c = 0; c < n; ++c)
        {
            int p = c;
            for (int r = c + 1; r < n; ++r) if (fabs(A[r * n + c]) > fabs(A[p * n + c])) p = r;
            if (fabs(A[p * n + c]) < 1e-12) return false;
            if (p != c)
            {
                for (int k = 0; k < n; ++k) { const double t = A[c * n + k]; A[c * n + k] = A[p * n + k]; A[p * n + k] = t; }
                const double t = b[c]; b[c] = b[p]; b[p] = t;
            }
            for (int r = c + 1; r < n; ++r)
            {
                const double f = A[r * n + c] / A[c * n + c];
                if (f == 0) continue;
                for (int k = c; k < n; ++k) A[r * n + k] -= f * A[c * n + k];
                b[r] -= f * b[c];
            }
        }
        for (int r = n - 1; r >= 0; --r)
        {
            double s = b[r];
            for (int k = r + 1; k < n; ++k) s -= A[r * n + k] * x[k];
            x[r] = s / A[r * n + r];
        }
        return true;
    }

    // Eigen-decomposition of a symmetric 3x3 matrix (Jacobi). Columns of V are the eigenvectors.
    inline void Eigen3(const double M[3][3], double val[3], double V[3][3])
    {
        double a[3][3];
        memcpy(a, M, sizeof(a));
        for (int i = 0; i < 3; ++i) for (int j = 0; j < 3; ++j) V[i][j] = i == j;
        for (int sweep = 0; sweep < 50; ++sweep)
        {
            const double off = a[0][1] * a[0][1] + a[0][2] * a[0][2] + a[1][2] * a[1][2];
            if (off < 1e-24) break;
            for (int p = 0; p < 2; ++p)
                for (int q = p + 1; q < 3; ++q)
                {
                    if (fabs(a[p][q]) < 1e-30) continue;
                    const double th = (a[q][q] - a[p][p]) / (2 * a[p][q]);
                    const double t = (th >= 0 ? 1 : -1) / (fabs(th) + sqrt(th * th + 1));
                    const double c = 1 / sqrt(t * t + 1), s = t * c;
                    for (int k = 0; k < 3; ++k)
                    {
                        const double akp = a[k][p], akq = a[k][q];
                        a[k][p] = c * akp - s * akq;
                        a[k][q] = s * akp + c * akq;
                    }
                    for (int k = 0; k < 3; ++k)
                    {
                        const double apk = a[p][k], aqk = a[q][k];
                        a[p][k] = c * apk - s * aqk;
                        a[q][k] = s * apk + c * aqk;
                    }
                    for (int k = 0; k < 3; ++k)
                    {
                        const double vkp = V[k][p], vkq = V[k][q];
                        V[k][p] = c * vkp - s * vkq;
                        V[k][q] = s * vkp + c * vkq;
                    }
                }
        }
        for (int i = 0; i < 3; ++i) val[i] = a[i][i];
    }

    // Which of 26 directions (cube faces, edges, corners) a unit-ish vector points to, or -1.
    inline int Bin(float x, float y, float z)
    {
        const float n = sqrtf(x * x + y * y + z * z);
        if (n < 1e-6f) return -1;
        auto q = [&](float v) { v /= n; return v > 0.45f ? 2 : v < -0.45f ? 0 : 1; };
        const int b = q(x) * 9 + q(y) * 3 + q(z);
        return b == 13 ? -1 : (b > 13 ? b - 1 : b);
    }

    inline float Coverage(const float (*m)[3], int n, const float *center)
    {
        uint32_t seen = 0;
        for (int i = 0; i < n; ++i)
        {
            const int b = Bin(m[i][0] - center[0], m[i][1] - center[1], m[i][2] - center[2]);
            if (b >= 0) seen |= 1u << b;
        }
        int c = 0;
        for (int i = 0; i < 26; ++i) c += (seen >> i) & 1;
        return c / 26.0f;
    }

    inline void Apply(const Result &r, const float *raw, float *out)
    {
        const float d[3] = {raw[0] - r.offset[0], raw[1] - r.offset[1], raw[2] - r.offset[2]};
        for (int i = 0; i < 3; ++i) out[i] = r.S[i][0] * d[0] + r.S[i][1] * d[1] + r.S[i][2] * d[2];
    }

    inline void Quality(Result &r, const float (*m)[3], int n)
    {
        double sq = 0;
        for (int i = 0; i < n; ++i)
        {
            float c[3];
            Apply(r, m[i], c);
            const double e = sqrt(double(c[0]) * c[0] + double(c[1]) * c[1] + double(c[2]) * c[2]) / r.fieldUT - 1.0;
            sq += e * e;
        }
        r.rms = float(sqrt(sq / n));
    }

    // Hard iron only: |m - c|^2 = R^2  ->  2 c.m + (R^2 - |c|^2) = |m|^2, linear in (c, k).
    inline bool SphereFit(const float (*m)[3], int n, const double *mean, double scale, Result &r)
    {
        double A[16] = {0}, b[4] = {0}, x[4];
        for (int i = 0; i < n; ++i)
        {
            const double p[3] = {(m[i][0] - mean[0]) / scale, (m[i][1] - mean[1]) / scale, (m[i][2] - mean[2]) / scale};
            const double row[4] = {2 * p[0], 2 * p[1], 2 * p[2], 1};
            const double rhs = p[0] * p[0] + p[1] * p[1] + p[2] * p[2];
            for (int j = 0; j < 4; ++j) { for (int k = 0; k < 4; ++k) A[j * 4 + k] += row[j] * row[k]; b[j] += row[j] * rhs; }
        }
        if (!Solve(A, b, x, 4)) return false;
        const double R2 = x[3] + x[0] * x[0] + x[1] * x[1] + x[2] * x[2];
        if (R2 <= 0) return false;
        for (int i = 0; i < 3; ++i) r.offset[i] = float(mean[i] + x[i] * scale);
        for (int i = 0; i < 3; ++i) for (int j = 0; j < 3; ++j) r.S[i][j] = i == j;
        r.fieldUT = float(sqrt(R2) * scale);
        r.full = false;
        r.ratio = 1;
        return true;
    }

    // General ellipsoid: x'Ax + 2b'x = 1 (9 unknowns), in centred and scaled coordinates.
    inline bool EllipsoidFit(const float (*m)[3], int n, const double *mean, double scale, Result &r)
    {
        double A[81] = {0}, b[9] = {0}, x[9];
        for (int i = 0; i < n; ++i)
        {
            const double p0 = (m[i][0] - mean[0]) / scale, p1 = (m[i][1] - mean[1]) / scale, p2 = (m[i][2] - mean[2]) / scale;
            const double row[9] = {p0 * p0, p1 * p1, p2 * p2, 2 * p0 * p1, 2 * p0 * p2, 2 * p1 * p2, 2 * p0, 2 * p1, 2 * p2};
            for (int j = 0; j < 9; ++j) { for (int k = 0; k < 9; ++k) A[j * 9 + k] += row[j] * row[k]; b[j] += row[j]; }
        }
        if (!Solve(A, b, x, 9)) return false;
        double Q[3][3] = {{x[0], x[3], x[4]}, {x[3], x[1], x[5]}, {x[4], x[5], x[2]}};
        const double bv[3] = {x[6], x[7], x[8]};
        // centre c = -Q^-1 b
        double Qc[9], bc[3] = {-bv[0], -bv[1], -bv[2]}, c[3];
        for (int i = 0; i < 3; ++i) for (int j = 0; j < 3; ++j) Qc[i * 3 + j] = Q[i][j];
        if (!Solve(Qc, bc, c, 3)) return false;
        double cQc = 0;
        for (int i = 0; i < 3; ++i) for (int j = 0; j < 3; ++j) cQc += c[i] * Q[i][j] * c[j];
        const double k = 1 + cQc;
        if (k <= 0) return false;
        for (auto &row : Q) for (double &v : row) v /= k;     // now y'Qy = 1 with y = p - c
        double val[3], V[3][3];
        Eigen3(Q, val, V);
        if (val[0] <= 0 || val[1] <= 0 || val[2] <= 0) return false;
        // W = Q^(1/2) maps the ellipsoid onto the unit sphere. Scale it so it keeps the size: |S y| = R.
        double sq[3], lo = 1e30, hi = 0;
        for (int i = 0; i < 3; ++i) { sq[i] = sqrt(val[i]); lo = sq[i] < lo ? sq[i] : lo; hi = sq[i] > hi ? sq[i] : hi; }
        const double R = 1.0 / cbrt(sq[0] * sq[1] * sq[2]);  // radius of the sphere with the same volume
        for (int i = 0; i < 3; ++i)
            for (int j = 0; j < 3; ++j)
            {
                double s = 0;
                for (int e = 0; e < 3; ++e) s += V[i][e] * sq[e] * V[j][e];
                r.S[i][j] = float(s * R);   // unitless (y and S y both in the same scaled units)
            }
        for (int i = 0; i < 3; ++i) r.offset[i] = float(mean[i] + c[i] * scale);
        r.fieldUT = float(R * scale);
        r.ratio = float(hi / lo);
        r.full = true;
        return true;
    }

    // m: n raw samples in uT. Returns the calibration (r.ok false with r.why if it isn't usable).
    inline Result Fit(const float (*m)[3], int n)
    {
        Result r;
        if (n < 60) { r.why = "too few samples"; return r; }
        double mean[3] = {0, 0, 0};
        for (int i = 0; i < n; ++i) for (int j = 0; j < 3; ++j) mean[j] += m[i][j];
        for (double &v : mean) v /= n;
        double var = 0;
        for (int i = 0; i < n; ++i) for (int j = 0; j < 3; ++j) var += (m[i][j] - mean[j]) * (m[i][j] - mean[j]);
        const double scale = sqrt(var / n);
        if (scale < 3.0) { r.why = "field barely changed: turn the head more"; return r; }
        double cv[3][3] = {{0}}, ev[3], evec[3][3];
        for (int i = 0; i < n; ++i)
            for (int j = 0; j < 3; ++j)
                for (int k = 0; k < 3; ++k) cv[j][k] += (m[i][j] - mean[j]) * (m[i][k] - mean[k]) / n;
        Eigen3(cv, ev, evec);
        const double thin = sqrt(fmax(0.0, fmin(ev[0], fmin(ev[1], ev[2]))));

        Result sphere = r;
        const bool sphereOk = SphereFit(m, n, mean, scale, sphere);
        if (sphereOk) { Quality(sphere, m, n); sphere.coverage = Coverage(m, n, sphere.offset); }

        Result ell = r;
        bool ellOk = EllipsoidFit(m, n, mean, scale, ell);
        if (ellOk) { Quality(ell, m, n); ell.coverage = Coverage(m, n, ell.offset); }
        // Soft iron only from good coverage, a believable shape, and only if it really fits better.
        if (ellOk && (ell.coverage < 0.3f || thin / ell.fieldUT < 0.16 || ell.ratio > 1.6f || (sphereOk && ell.rms > sphere.rms * 0.8f))) ellOk = false;

        if (!ellOk && !sphereOk) { r.why = "fit failed: turn the head through every direction"; return r; }
        r = ellOk ? ell : sphere;
        r.spread = r.fieldUT > 0 ? float(thin / r.fieldUT) : 0;
        if (r.spread < 0.12f || r.coverage < 0.3f) { r.ok = false; r.why = "not enough directions: roll and tip the head too"; return r; }
        if (r.fieldUT < 15.0f || r.fieldUT > 90.0f) { r.ok = false; r.why = "field strength wrong: move it further from the magnet"; return r; }
        if (r.rms > 0.08f) { r.ok = false; r.why = "readings too noisy: magnet or wires too close, or moved during"; return r; }
        r.ok = true;
        r.why = "";
        return r;
    }

    // Tilt-compensated heading (degrees clockwise from magnetic north, 0..360) of the direction
    // `fwd` (sensor frame), given "up" (gravity reaction, sensor frame, unit) and a calibrated
    // field m (sensor frame). Returns false when the head points too far up/down to tell.
    inline bool Heading(const float *m, const float *up, const float *fwd, float &hdg, float &dipDeg)
    {
        auto dot = [](const float *a, const float *b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; };
        const float mn = sqrtf(dot(m, m));
        if (mn < 1e-3f) return false;
        dipDeg = asinf(fmaxf(-1.0f, fminf(1.0f, -dot(m, up) / mn))) * 57.29578f;  // + = field points down (north hemisphere)
        float N[3], F[3];
        const float mu = dot(m, up), fu = dot(fwd, up);
        for (int i = 0; i < 3; ++i) { N[i] = m[i] - mu * up[i]; F[i] = fwd[i] - fu * up[i]; }
        const float nn = sqrtf(dot(N, N)), fn = sqrtf(dot(F, F));
        if (nn < 1e-3f || fn < 0.35f) return false;      // looking more than ~70 deg up or down
        // East = North x Up
        const float E[3] = {N[1] * up[2] - N[2] * up[1], N[2] * up[0] - N[0] * up[2], N[0] * up[1] - N[1] * up[0]};
        float h = atan2f(dot(F, E) / nn, dot(F, N) / nn) * 57.29578f;
        if (h < 0) h += 360.0f;
        hdg = h;
        return true;
    }
}
