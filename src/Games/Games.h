// Mini games drawn straight onto the HUB75 panels: Snake, Breakout, Tetris, Slots.
// Inspired by proto-panda's Lua scripts; written from scratch for the six remote buttons.
//
// While a game runs, main.cpp skips the face renderer (the same path MediaService uses)
// and calls Games::Frame() to fill the 64x32 panel buffer instead.
// All game state lives in one PSRAM block that is only allocated while a game is open,
// so the games cost no internal RAM when you are not playing.
#pragma once

#include <Arduino.h>
#include <Preferences.h>
#include <esp_heap_caps.h>
#include <esp_random.h>
#include "../Peripherals/BleRemote.h"
#include "../Materials/RGBColor.h"

namespace Games
{
    enum class Id : uint8_t { None = 0, Snake, Breakout, Tetris, Slots, Count };
    constexpr int W = 64, H = 32;

    inline const char *Name(Id g)
    {
        switch (g)
        {
        case Id::Snake: return "Snake";
        case Id::Breakout: return "Breakout";
        case Id::Tetris: return "Tetris";
        case Id::Slots: return "Slots";
        default: return "";
        }
    }

    // Slot machine data (see Slots.h).
    struct SlotReel
    {
        float pos;          // strip position in symbols; the symbol at floor(pos) sits on the payline when pos is whole
        float speed;        // symbols per second
        float brakeFrom, brakeDist, brakeT, brakeDur;
        uint32_t stopAtMs;  // when this reel is asked to stop
        uint8_t target;     // strip index it lands on
        uint8_t phase;      // 0 stopped, 1 spinning, 2 braking
    };
    struct SlotsData
    {
        SlotReel reel[3];
        int32_t credits;
        int32_t rollup;     // win still being counted into credits
        int bet;
        uint32_t spinStartMs, winStartMs, rollupMs;
        int32_t lastWin;
        uint8_t winKind;    // 0 none, 1 small, 2 big, 3 jackpot
        uint8_t winMask;    // reels that are part of the win
        bool spinning, autoSpin, tease;
        uint32_t spins;
        float coinX[24], coinY[24], coinV[24];
    };

    struct State
    {
        uint8_t fb[H][W][3];
        // Snake: 32x16 grid of 2x2 cells, body kept in a ring buffer
        static constexpr int kGW = 32, kGH = 16, kRing = 512;
        uint8_t sx[kRing], sy[kRing];
        int head, len, dir, turns[2], turnCount;   // the next two turns wait here, so a quick U-turn works
        uint8_t fx, fy;
        // Breakout
        float bx, by, vx, vy, paddle, paddleTarget, speed;
        uint8_t bricks[6][8];
        int lives, bricksLeft, level;
        bool launched;
        // Tetris: 10x16 field of 2x2 cells
        static constexpr int kFW = 10, kFH = 16;
        uint8_t field[kFH][kFW];
        int piece, rot, px, py, nextPiece, lines;
        uint32_t dropMs;
        SlotsData sl;
    };

    inline State *s = nullptr;
    inline Id game = Id::None;
    inline bool over = false;
    inline bool newBest = false;
    inline uint32_t score = 0;
    inline uint32_t best[static_cast<int>(Id::Count)] = {};
    inline bool bestLoaded = false;
    inline uint32_t lastStepMs = 0, lastFrameMs = 0;

    inline bool Active() { return game != Id::None && s != nullptr; }
    inline Id Current() { return game; }
    inline uint32_t Score() { return score; }
    inline bool IsOver() { return over; }
    inline uint32_t Best(Id g)
    {
        if (!bestLoaded)
        {
            Preferences p;
            if (p.begin("ppgames", true))
            {
                best[1] = p.getUInt("snake", 0);
                best[2] = p.getUInt("breakout", 0);
                best[3] = p.getUInt("tetris", 0);
                best[4] = p.getUInt("slots", 0);
                p.end();
            }
            bestLoaded = true;
        }
        return best[static_cast<int>(g)];
    }
    inline uint32_t Rand(uint32_t n) { return n ? esp_random() % n : 0; }

    // ── Drawing ──
    inline void Clear() { memset(s->fb, 0, sizeof(s->fb)); }
    inline void Px(int x, int y, uint8_t r, uint8_t g, uint8_t b)
    {
        if (x < 0 || y < 0 || x >= W || y >= H) return;
        s->fb[y][x][0] = r;
        s->fb[y][x][1] = g;
        s->fb[y][x][2] = b;
    }
    inline void Box(int x, int y, int w, int h, uint8_t r, uint8_t g, uint8_t b)
    {
        for (int j = 0; j < h; ++j)
            for (int i = 0; i < w; ++i) Px(x + i, y + j, r, g, b);
    }
    // Adds light to a pixel, k = 0..1 (squared: the panels show dim values too bright otherwise)
    inline void Glow(int x, int y, uint8_t r, uint8_t g, uint8_t b, float k)
    {
        if (x < 0 || y < 0 || x >= W || y >= H || k <= 0.02f) return;
        k *= k;
        uint8_t *p = s->fb[y][x];
        p[0] = uint8_t(std::min(255.0f, p[0] + r * k));
        p[1] = uint8_t(std::min(255.0f, p[1] + g * k));
        p[2] = uint8_t(std::min(255.0f, p[2] + b * k));
    }
    // 3x5 digits, rows top to bottom, 3 bits per row.
    inline void Digit(int x, int y, int d, uint8_t r, uint8_t g, uint8_t b)
    {
        static const uint16_t font[10] = {0x7B6F, 0x2C97, 0x73E7, 0x73CF, 0x5BC9, 0x79CF, 0x79EF, 0x7292, 0x7BEF, 0x7BCF};
        const uint16_t bits = font[d % 10];
        for (int row = 0; row < 5; ++row)
            for (int col = 0; col < 3; ++col)
                if (bits & (1 << (14 - (row * 3 + col)))) Px(x + col, y + row, r, g, b);
    }
    inline int NumberWidth(uint32_t v)
    {
        int n = 1;
        while (v >= 10) { v /= 10; ++n; }
        return n * 4 - 1;
    }
    inline void Number(int x, int y, uint32_t v, uint8_t r, uint8_t g, uint8_t b)
    {
        char buf[12];
        snprintf(buf, sizeof(buf), "%lu", static_cast<unsigned long>(v));
        for (int i = 0; buf[i]; ++i) Digit(x + i * 4, y, buf[i] - '0', r, g, b);
    }
    inline void Hsv(uint16_t hueDeg, uint8_t &r, uint8_t &g, uint8_t &b)
    {
        const uint8_t region = (hueDeg % 360) / 60;
        const uint8_t rem = static_cast<uint8_t>(((hueDeg % 60) * 255) / 60);
        switch (region)
        {
        case 0: r = 255; g = rem; b = 0; break;
        case 1: r = 255 - rem; g = 255; b = 0; break;
        case 2: r = 0; g = 255; b = rem; break;
        case 3: r = 0; g = 255 - rem; b = 255; break;
        case 4: r = rem; g = 0; b = 255; break;
        default: r = 255; g = 0; b = 255 - rem; break;
        }
    }

    inline const char *BestKey(Id g)
    {
        switch (g)
        {
        case Id::Snake: return "snake";
        case Id::Breakout: return "breakout";
        case Id::Tetris: return "tetris";
        default: return "slots";
        }
    }
    // Saves the score as the best for the current game if it beats it. Returns true if it did.
    inline bool SaveBest()
    {
        if (score <= Best(game)) return false;
        best[static_cast<int>(game)] = score;
        Preferences p;
        if (p.begin("ppgames", false))
        {
            p.putUInt(BestKey(game), score);
            p.end();
        }
        return true;
    }

    inline void GameOver()
    {
        over = true;
        newBest = SaveBest();
        Serial.printf("[GAME] %s over, score %lu%s\n", Name(game), static_cast<unsigned long>(score), newBest ? " (new best)" : "");
    }

    inline void DrawGameOver(uint32_t now)
    {
        Clear();
        // big-ish score in the middle, best underneath
        const int w = NumberWidth(score);
        Number((W - w) / 2, 8, score, 255, 255, 255);
        const bool blink = (now / 400) % 2;
        if (newBest && blink) Box((W - w) / 2 - 2, 15, w + 4, 1, 255, 200, 0);
        const uint32_t b = Best(game);
        Number((W - NumberWidth(b)) / 2, 19, b, 255, 160, 0);
        // little red border
        for (int x = 0; x < W; ++x) { Px(x, 0, 120, 0, 0); Px(x, H - 1, 120, 0, 0); }
        for (int y = 0; y < H; ++y) { Px(0, y, 120, 0, 0); Px(W - 1, y, 120, 0, 0); }
    }

    // ── Snake ──
    inline bool SnakeOccupied(int x, int y, int skipTail)
    {
        for (int k = 0; k < s->len - skipTail; ++k)
        {
            const int i = (s->head - k + State::kRing) % State::kRing;
            if (s->sx[i] == x && s->sy[i] == y) return true;
        }
        return false;
    }
    inline void SnakeFood()
    {
        for (int tries = 0; tries < 200; ++tries)
        {
            const int x = Rand(State::kGW), y = Rand(State::kGH);
            if (!SnakeOccupied(x, y, 0)) { s->fx = x; s->fy = y; return; }
        }
    }
    inline void SnakeStart()
    {
        s->head = 2;
        s->len = 3;
        for (int i = 0; i < 3; ++i) { s->sx[i] = 6 + i; s->sy[i] = 8; }
        s->dir = 1;
        s->turnCount = 0;
        SnakeFood();
    }
    inline void SnakeInput(BleRemote::Action a)
    {
        using A = BleRemote::Action;
        int d = -1;
        if (a == A::Up) d = 0;
        else if (a == A::Right) d = 1;
        else if (a == A::Down) d = 2;
        else if (a == A::Left) d = 3;
        if (d < 0 || s->turnCount >= 2) return;
        const int from = s->turnCount ? s->turns[s->turnCount - 1] : s->dir;
        if (d != from && (d + 2) % 4 != from) s->turns[s->turnCount++] = d;
    }
    inline void SnakeStep()
    {
        static const int dx[4] = {0, 1, 0, -1}, dy[4] = {-1, 0, 1, 0};
        if (s->turnCount) { s->dir = s->turns[0]; s->turns[0] = s->turns[1]; --s->turnCount; }
        const int nx = (s->sx[s->head] + dx[s->dir] + State::kGW) % State::kGW;  // walls wrap around
        const int ny = (s->sy[s->head] + dy[s->dir] + State::kGH) % State::kGH;
        const bool eat = nx == s->fx && ny == s->fy;
        if (SnakeOccupied(nx, ny, eat ? 0 : 1)) { GameOver(); return; }
        s->head = (s->head + 1) % State::kRing;
        s->sx[s->head] = nx;
        s->sy[s->head] = ny;
        if (eat)
        {
            if (s->len < State::kRing - 1) ++s->len;
            score += 1;
            SnakeFood();
        }
    }
    inline uint32_t SnakeInterval() { return uint32_t(std::max(70, 170 - s->len * 3)); }
    inline void SnakeDraw(uint32_t now)
    {
        Clear();
        for (int k = 0; k < s->len; ++k)
        {
            const int i = (s->head - k + State::kRing) % State::kRing;
            const uint8_t fade = static_cast<uint8_t>(std::max(60, 255 - k * 6));
            if (k == 0) Box(s->sx[i] * 2, s->sy[i] * 2, 2, 2, 180, 255, 180);
            else Box(s->sx[i] * 2, s->sy[i] * 2, 2, 2, 0, fade, fade / 4);
        }
        const uint8_t pulse = (now / 200) % 2 ? 255 : 140;
        Box(s->fx * 2, s->fy * 2, 2, 2, pulse, 0, 0);
    }

    // ── Breakout ──
    inline void BreakoutLevel()
    {
        s->bricksLeft = 0;
        for (int r = 0; r < 6; ++r)
            for (int c = 0; c < 8; ++c) { s->bricks[r][c] = 1; ++s->bricksLeft; }
        s->launched = false;
    }
    inline void BreakoutStart()
    {
        s->paddle = s->paddleTarget = 26;
        s->lives = 3;
        s->level = 1;
        s->speed = 28.0f;
        BreakoutLevel();
    }
    inline void BreakoutLaunch()
    {
        if (s->launched) return;
        s->launched = true;
        const float angle = (Rand(60) + 30) * DEG_TO_RAD;  // 30..90 degrees off horizontal
        const float sign = Rand(2) ? 1.0f : -1.0f;
        s->vx = cosf(angle) * s->speed * sign;
        s->vy = -sinf(angle) * s->speed;
    }
    inline void BreakoutInput(BleRemote::Action a)
    {
        using A = BleRemote::Action;
        // The BLE-M3 only sends swipes, so each swipe slides the paddle a step instead of holding.
        if (a == A::Left) s->paddleTarget = std::max(0.0f, s->paddleTarget - 12.0f);
        else if (a == A::Right) s->paddleTarget = std::min(52.0f, s->paddleTarget + 12.0f);
        else if (a == A::Ok || a == A::Up) BreakoutLaunch();
    }
    inline void BreakoutUpdate(float dt)
    {
        // paddle glides toward its target
        const float step = 70.0f * dt;
        if (fabsf(s->paddleTarget - s->paddle) <= step) s->paddle = s->paddleTarget;
        else s->paddle += s->paddleTarget > s->paddle ? step : -step;

        if (!s->launched)
        {
            s->bx = s->paddle + 6;
            s->by = 29;
            return;
        }
        // sub-steps of at most half a pixel so the ball never skips a brick
        const float dist = sqrtf(s->vx * s->vx + s->vy * s->vy) * dt;
        const int steps = std::max(1, int(dist / 0.5f) + 1);
        for (int i = 0; i < steps; ++i)
        {
            const float ox = s->bx, oy = s->by;
            s->bx += s->vx * dt / steps;
            s->by += s->vy * dt / steps;
            if (s->bx < 0) { s->bx = 0; s->vx = fabsf(s->vx); }
            if (s->bx > W - 1) { s->bx = W - 1; s->vx = -fabsf(s->vx); }
            if (s->by < 0) { s->by = 0; s->vy = fabsf(s->vy); }
            // paddle (row 30)
            if (s->vy > 0 && oy < 30 && s->by >= 30 && s->bx >= s->paddle - 1 && s->bx <= s->paddle + 13)
            {
                const float hit = (s->bx - (s->paddle + 6)) / 7.0f;  // -1..1 across the paddle
                const float angle = (90.0f - constrain(hit, -1.0f, 1.0f) * 60.0f) * DEG_TO_RAD;
                s->vx = cosf(angle) * s->speed;
                s->vy = -sinf(angle) * s->speed;
                // never go straight up and down, or the ball can loop forever
                const float minVx = s->speed * 0.25f;
                if (fabsf(s->vx) < minVx)
                {
                    s->vx = (s->vx < 0 || (s->vx == 0 && Rand(2))) ? -minVx : minVx;
                    s->vy = -sqrtf(s->speed * s->speed - minVx * minVx);
                }
                s->by = 29.9f;
            }
            if (s->by > H)
            {
                if (--s->lives <= 0) { GameOver(); return; }
                s->launched = false;
                return;
            }
            // bricks: rows at y = 2 + r*3 (2 px tall), columns 8 px wide
            const int c = int(s->bx) / 8;
            const int ry = int(s->by) - 2;
            if (ry >= 0 && ry < 18 && ry % 3 != 2 && c >= 0 && c < 8)
            {
                const int r = ry / 3;
                if (s->bricks[r][c])
                {
                    s->bricks[r][c] = 0;
                    --s->bricksLeft;
                    score += uint32_t(6 - r);
                    // bounce off the side we came from
                    if (int(oy) - 2 != ry) s->vy = -s->vy;
                    else s->vx = -s->vx;
                    if (s->bricksLeft <= 0)
                    {
                        ++s->level;
                        s->speed = std::min(60.0f, s->speed + 5.0f);
                        BreakoutLevel();
                        return;
                    }
                }
            }
        }
    }
    inline void BreakoutDraw()
    {
        Clear();
        for (int r = 0; r < 6; ++r)
        {
            uint8_t cr, cg, cb;
            Hsv(uint16_t(r * 50), cr, cg, cb);
            for (int c = 0; c < 8; ++c)
                if (s->bricks[r][c]) Box(c * 8, 2 + r * 3, 7, 2, cr, cg, cb);
        }
        // paddle and ball are drawn between pixels too (edge pixels dimmed), so they glide instead of stepping
        const int p0 = int(s->paddle);
        const float pf = s->paddle - p0;
        Box(p0 + 1, 30, 11, 1, 200, 200, 255);
        Glow(p0, 30, 200, 200, 255, 1.0f - pf);
        Glow(p0 + 12, 30, 200, 200, 255, pf);
        const int x0 = int(s->bx), y0 = int(s->by);
        const float fx = s->bx - x0, fy = s->by - y0;
        Glow(x0, y0, 255, 255, 255, (1 - fx) * (1 - fy));
        Glow(x0 + 1, y0, 255, 255, 255, fx * (1 - fy));
        Glow(x0, y0 + 1, 255, 255, 255, (1 - fx) * fy);
        Glow(x0 + 1, y0 + 1, 255, 255, 255, fx * fy);
        for (int i = 0; i < s->lives - 1; ++i) Px(W - 2 - i * 2, 0, 255, 0, 80);
    }

    // ── Tetris ──
    inline uint16_t Shape(int piece, int rot)
    {
        static const uint16_t shapes[7][4] = {
            {0x0F00, 0x2222, 0x00F0, 0x4444},  // I
            {0x8E00, 0x6440, 0x0E20, 0x44C0},  // J
            {0x2E00, 0x4460, 0x0E80, 0xC440},  // L
            {0x6600, 0x6600, 0x6600, 0x6600},  // O
            {0x6C00, 0x4620, 0x06C0, 0x8C40},  // S
            {0x4E00, 0x4640, 0x0E40, 0x4C40},  // T
            {0xC600, 0x2640, 0x0C60, 0x4C80},  // Z
        };
        return shapes[piece][rot & 3];
    }
    inline void PieceColor(int piece, uint8_t &r, uint8_t &g, uint8_t &b)
    {
        static const uint8_t c[7][3] = {{0, 220, 255}, {0, 60, 255}, {255, 120, 0}, {255, 220, 0}, {0, 255, 60}, {180, 0, 255}, {255, 0, 40}};
        r = c[piece][0]; g = c[piece][1]; b = c[piece][2];
    }
    inline bool Fits(int piece, int rot, int px, int py)
    {
        const uint16_t sh = Shape(piece, rot);
        for (int r = 0; r < 4; ++r)
            for (int c = 0; c < 4; ++c)
            {
                if (!(sh & (0x8000 >> (r * 4 + c)))) continue;
                const int x = px + c, y = py + r;
                if (x < 0 || x >= State::kFW || y >= State::kFH) return false;
                if (y >= 0 && s->field[y][x]) return false;
            }
        return true;
    }
    inline void SpawnPiece()
    {
        s->piece = s->nextPiece;
        s->nextPiece = Rand(7);
        s->rot = 0;
        s->px = 3;
        s->py = -1;
        if (!Fits(s->piece, s->rot, s->px, s->py)) GameOver();
    }
    inline void TetrisStart()
    {
        memset(s->field, 0, sizeof(s->field));
        s->lines = 0;
        s->dropMs = 650;
        s->nextPiece = Rand(7);
        SpawnPiece();
    }
    inline void LockPiece()
    {
        const uint16_t sh = Shape(s->piece, s->rot);
        for (int r = 0; r < 4; ++r)
            for (int c = 0; c < 4; ++c)
                if (sh & (0x8000 >> (r * 4 + c)))
                {
                    const int y = s->py + r;
                    if (y < 0) { GameOver(); return; }
                    s->field[y][s->px + c] = uint8_t(s->piece + 1);
                }
        int cleared = 0;
        for (int y = State::kFH - 1; y >= 0; --y)
        {
            bool full = true;
            for (int x = 0; x < State::kFW; ++x) if (!s->field[y][x]) { full = false; break; }
            if (!full) continue;
            ++cleared;
            for (int yy = y; yy > 0; --yy) memcpy(s->field[yy], s->field[yy - 1], State::kFW);
            memset(s->field[0], 0, State::kFW);
            ++y;  // check the same row again
        }
        static const uint8_t points[5] = {0, 1, 3, 5, 8};
        score += points[cleared];
        s->lines += cleared;
        s->dropMs = uint32_t(std::max(120, 650 - (s->lines / 5) * 50));
        SpawnPiece();
    }
    // rotate, nudging off the walls if needed
    inline void TetrisTurn(int by)
    {
        const int nr = (s->rot + by) & 3;
        for (int kick : {0, -1, 1, -2, 2})
            if (Fits(s->piece, nr, s->px + kick, s->py)) { s->rot = nr; s->px += kick; break; }
    }
    inline void TetrisInput(BleRemote::Action a)
    {
        using A = BleRemote::Action;
        if (a == A::Left && Fits(s->piece, s->rot, s->px - 1, s->py)) --s->px;
        else if (a == A::Right && Fits(s->piece, s->rot, s->px + 1, s->py)) ++s->px;
        else if (a == A::Up || a == A::Ok) TetrisTurn(1);
        else if (a == A::Down)
        {
            while (Fits(s->piece, s->rot, s->px, s->py + 1)) ++s->py;  // hard drop
            LockPiece();
        }
    }
    inline void TetrisStep()
    {
        if (Fits(s->piece, s->rot, s->px, s->py + 1)) ++s->py;
        else LockPiece();
    }
    inline void TetrisDraw()
    {
        Clear();
        constexpr int ox = 22;  // field is 20 px wide, centred
        for (int y = 0; y < H; ++y) { Px(ox - 1, y, 60, 60, 60); Px(ox + 20, y, 60, 60, 60); }
        uint8_t r, g, b;
        for (int y = 0; y < State::kFH; ++y)
            for (int x = 0; x < State::kFW; ++x)
                if (s->field[y][x])
                {
                    PieceColor(s->field[y][x] - 1, r, g, b);
                    Box(ox + x * 2, y * 2, 2, 2, r, g, b);
                }
        if (!over)
        {
            PieceColor(s->piece, r, g, b);
            const uint16_t sh = Shape(s->piece, s->rot);
            for (int rr = 0; rr < 4; ++rr)
                for (int c = 0; c < 4; ++c)
                    if (sh & (0x8000 >> (rr * 4 + c))) Box(ox + (s->px + c) * 2, (s->py + rr) * 2, 2, 2, r, g, b);
        }
        // next piece (right) and score (left)
        PieceColor(s->nextPiece, r, g, b);
        const uint16_t nx = Shape(s->nextPiece, 0);
        for (int rr = 0; rr < 4; ++rr)
            for (int c = 0; c < 4; ++c)
                if (nx & (0x8000 >> (rr * 4 + c))) Box(48 + c * 2, 2 + rr * 2, 2, 2, r, g, b);
        Number(1, 2, score, 255, 255, 255);
        Number(1, 26, uint32_t(s->lines), 120, 120, 120);
    }

#include "Slots.h"

    // Optional inputs, set by OledMenu: the boop sensor (returns true once per boop) and nods
    // from head motion (HeadMotion calls OnNod()).
    inline bool (*boopPulse)() = nullptr;
    inline volatile bool nodPending = false;
    inline void OnNod() { if (game == Id::Slots) nodPending = true; }

    // ── Held buttons (game pad on the phone, page or a controller, through the Pi) ──
    // Same bits as the Pi's pad: up, down, left, right, a, b, x, y, l, r, start, select.
    enum PadBit : uint16_t { PUp = 1, PDown = 2, PLeft = 4, PRight = 8, PA = 16, PB = 32, PX = 64, PY = 128, PL = 256, PR = 512, PStart = 1024, PSelect = 2048 };
    inline uint16_t held = 0;
    inline uint32_t heldMs = 0, repeatMs = 0, softMs = 0;

    // ── Control ──
    inline bool freshStart = false;
    inline void Restart()
    {
        score = 0;
        over = false;
        newBest = false;
        lastStepMs = lastFrameMs = millis();
        switch (game)
        {
        case Id::Snake: SnakeStart(); break;
        case Id::Breakout: BreakoutStart(); break;
        case Id::Tetris: TetrisStart(); break;
        case Id::Slots: Slots::Start(freshStart); break;
        default: break;
        }
        freshStart = false;
    }

    inline bool Start(Id g)
    {
        if (!s) s = static_cast<State *>(heap_caps_calloc(1, sizeof(State), MALLOC_CAP_SPIRAM));
        if (!s) { Serial.println("[GAME] no PSRAM for game state"); return false; }
        game = g;
        Best(g);
        freshStart = true;
        nodPending = false;
        held = 0;
        if (boopPulse) boopPulse();  // drop a boop from before the game
        Restart();
        Serial.printf("[GAME] %s started\n", Name(g));
        return true;
    }

    inline void Stop()
    {
        if (game == Id::Slots && s && !over) { Slots::SaveCredits(); SaveBest(); }
        game = Id::None;
        over = false;
        if (s) { heap_caps_free(s); s = nullptr; }
    }

    // Buttons while a game is open. Returns false when the player quit (Back).
    inline bool OnButton(BleRemote::Action a)
    {
        using A = BleRemote::Action;
        if (!Active()) return false;
        if (a == A::Back) { Stop(); return false; }
        if (over) { if (a == A::Ok) Restart(); return true; }
        switch (game)
        {
        case Id::Snake: SnakeInput(a); break;
        case Id::Breakout: BreakoutInput(a); break;
        case Id::Tetris: TetrisInput(a); break;
        case Id::Slots: Slots::Input(a, millis()); break;
        default: break;
        }
        return true;
    }

    // Everything held on the pad right now. Returns false when Select (= Back) closed the game.
    inline bool Pad(uint16_t m)
    {
        using A = BleRemote::Action;
        if (!Active()) { held = 0; return true; }
        const uint32_t now = millis();
        const uint16_t e = m & ~held;     // just pressed
        held = m;
        heldMs = now;
        if (e & PSelect) { held = 0; Stop(); return false; }
        if (over) { if (e & (PA | PStart)) Restart(); return true; }
        switch (game)
        {
        case Id::Snake:
            if (e & PUp) SnakeInput(A::Up);
            if (e & PDown) SnakeInput(A::Down);
            if (e & PLeft) SnakeInput(A::Left);
            if (e & PRight) SnakeInput(A::Right);
            break;
        case Id::Breakout:                // left/right: HeldTick slides the paddle while they are down
            if (e & (PA | PB | PUp | PStart)) BreakoutLaunch();
            break;
        case Id::Tetris:
            if (e & (PLeft | PRight)) { TetrisInput(e & PLeft ? A::Left : A::Right); repeatMs = now + 180; }
            if (e & (PUp | PA)) TetrisTurn(1);
            if (e & PB) TetrisTurn(-1);
            if (e & PDown) softMs = now;
            if (e & (PX | PY)) TetrisInput(A::Down);   // all the way down
            break;
        case Id::Slots:
            if (e & (PA | PStart)) Slots::Input(A::Ok, now);
            if (e & PUp) Slots::Input(A::Up, now);
            if (e & PDown) Slots::Input(A::Down, now);
            if (e & (PLeft | PRight | PY)) Slots::Input(A::Left, now);   // auto spin on/off
            break;
        default: break;
        }
        return true;
    }
    inline void HeldTick(uint32_t now, float dt)
    {
        if (!held) return;
        if (now - heldMs > 1500) { held = 0; return; }   // the Pi repeats it twice a second: it went away
        const int side = ((held & PRight) ? 1 : 0) - ((held & PLeft) ? 1 : 0);
        if (game == Id::Breakout && side)
        {
            s->paddle = constrain(s->paddle + side * 62.0f * dt, 0.0f, 52.0f);
            s->paddleTarget = s->paddle;
        }
        else if (game == Id::Tetris)
        {
            if (side && int32_t(now - repeatMs) >= 0) { TetrisInput(side < 0 ? BleRemote::Action::Left : BleRemote::Action::Right); repeatMs = now + 50; }
            if ((held & PDown) && int32_t(now - softMs) >= 0)
            {
                softMs = now + 45;
                lastStepMs = now;
                if (Fits(s->piece, s->rot, s->px, s->py + 1)) ++s->py;
                else { held &= ~PDown; LockPiece(); }      // the next piece doesn't rush down too
            }
        }
    }

    // Called once per frame instead of the face renderer. colors is the 64x32 render buffer,
    // which is stored bottom-up (the panel fill flips it back), so rows are written flipped.
    inline void Frame(ProtoRGBColor *colors)
    {
        if (!Active() || !colors) return;
        const uint32_t now = millis();
        const float dt = std::min(0.05f, (now - lastFrameMs) / 1000.0f);
        lastFrameMs = now;
        // Boop acts like OK in every game (spin, launch, rotate, play again); a nod pulls the slot lever.
        const bool booped = boopPulse && boopPulse();
        const bool nod = nodPending;
        nodPending = false;
        if (booped || nod)
        {
            if (over) { if (booped) Restart(); }
            else if (game == Id::Slots) Slots::Input(BleRemote::Action::Ok, now);
            else if (booped && game == Id::Breakout) BreakoutInput(BleRemote::Action::Ok);
            else if (booped && game == Id::Tetris) TetrisInput(BleRemote::Action::Ok);
        }
        if (!over) HeldTick(now, dt);
        if (!over)
        {
            switch (game)
            {
            case Id::Snake:
                if (now - lastStepMs >= SnakeInterval()) { lastStepMs = now; SnakeStep(); }
                break;
            case Id::Breakout: BreakoutUpdate(dt); break;
            case Id::Slots: Slots::Update(now, dt); break;
            case Id::Tetris:
                if (now - lastStepMs >= s->dropMs) { lastStepMs = now; TetrisStep(); }
                break;
            default: break;
            }
        }
        if (over) DrawGameOver(now);
        else if (game == Id::Snake) SnakeDraw(now);
        else if (game == Id::Breakout) BreakoutDraw();
        else if (game == Id::Slots) Slots::Draw(now);
        else TetrisDraw();

        for (int y = 0; y < H; ++y)
        {
            ProtoRGBColor *row = colors + (H - 1 - y) * W;
            for (int x = 0; x < W; ++x)
            {
                row[x].R = s->fb[y][x][0];
                row[x].G = s->fb[y][x][1];
                row[x].B = s->fb[y][x][2];
            }
        }
    }
}
