// Slot machine for the HUB75 panels. Included from Games.h (inside namespace Games).
//
// Three reels with original 12x12 pixel-art symbols. Spin with OK, the boop sensor or a nod
// (head motion); press again while the reels turn to stop them one by one sooner.
// Up/Down change the bet (1-3), Left turns auto spin on/off, Back quits.
//
// Each reel's stop is picked when the spin starts, so stopping early never changes the result.
// The payout table works out to roughly 95 % back over many spins. Credits are kept in NVS
// between sessions; going broke ends the game and OK starts again with 100.
// The score is the most credits you held this session, so "best" is your all-time peak.

namespace Slots
{
    enum Sym : uint8_t { Cherry, Lemon, Bell, Bar, Paw, Diamond, Seven, SymCount };

    constexpr int kStrip = 20;
    // Per-reel strips. Each has 5 cherries, 5 lemons, 3 bells, 3 bars, 2 paws, 1 diamond, 1 seven.
    static const uint8_t kStrips[3][kStrip] = {
        {Cherry, Lemon, Bell, Cherry, Bar, Lemon, Paw, Cherry, Seven, Lemon, Bell, Cherry, Bar, Lemon, Diamond, Cherry, Paw, Lemon, Bell, Bar},
        {Lemon, Cherry, Bar, Lemon, Bell, Cherry, Paw, Lemon, Diamond, Cherry, Bar, Lemon, Bell, Cherry, Seven, Lemon, Bar, Cherry, Paw, Bell},
        {Bell, Lemon, Cherry, Paw, Lemon, Bar, Cherry, Seven, Lemon, Bell, Cherry, Bar, Lemon, Paw, Cherry, Diamond, Bell, Lemon, Bar, Cherry},
    };
    // Three of a kind pays bet x this.
    static const uint8_t kTriple[SymCount] = {8, 8, 12, 15, 30, 50, 100};

    // 12x12 art. Palette letters below; '.' is off.
    static const char *const kArt[SymCount][12] = {
        {   // cherry
            "......gG....",
            ".....gG.....",
            "....G..G....",
            "...G....G...",
            "..G......G..",
            ".RRR....RRR.",
            "RwRRR..RwRRR",
            "RRRRR..RRRRR",
            "RRRRr..RRRRr",
            ".RRr....RRr.",
            "............",
            "............"},
        {   // lemon
            "............",
            "............",
            "....YYYY....",
            "..YYwwYYYY..",
            ".YYwYYYYYYY.",
            "YYYYYYYYYYYy",
            "YYYYYYYYYYYy",
            ".YYYYYYYYYy.",
            "..YYYYYYyy..",
            "....yyyy....",
            "............",
            "............"},
        {   // bell
            ".....oo.....",
            "....OOOO....",
            "...OwOOOO...",
            "...OwOOOO...",
            "..OOwOOOOO..",
            "..OOOOOOOO..",
            "..OOOOOOOO..",
            ".OOOOOOOOOO.",
            "OOOOOOOOOOOO",
            "oooooooooooo",
            ".....oo.....",
            "............"},
        {   // BAR plate
            "............",
            "............",
            "PPPPPPPPPPPP",
            "WWPPPWPPWWPP",
            "WPWPWPWPWPWP",
            "WWPPWWWPWWPP",
            "WPWPWPWPWPWP",
            "WWPPWPWPWPWP",
            "PPPPPPPPPPPP",
            "pppppppppppp",
            "............",
            "............"},
        {   // paw
            "...K....K...",
            "..KKK..KKK..",
            "..KKK..KKK..",
            "KK........KK",
            "KKK......KKK",
            ".K..KKKK..K.",
            "...KKKKKK...",
            "..KKKKKKKK..",
            "..KKKKKKKK..",
            "..KKKKKKKK..",
            "...KKKKKK...",
            "............"},
        {   // diamond
            "............",
            "...CCCCCC...",
            "..CwCCCCcC..",
            ".CwCCCCCCcC.",
            "CCCCCCCCCCCC",
            ".CCCCCCCCCc.",
            "..CCCCCCCc..",
            "...CCCCCc...",
            "....CCCc....",
            ".....Cc.....",
            "............",
            "............"},
        {   // seven
            "............",
            ".SSSSSSSSSS.",
            ".SSSSSSSSSS.",
            ".s......SSs.",
            ".......SSs..",
            "......SSs...",
            ".....SSs....",
            "....SSs.....",
            "....SSs.....",
            "...SSs......",
            "...SSs......",
            "............"},
    };

    inline bool Pal(char c, uint8_t &r, uint8_t &g, uint8_t &b)
    {
        switch (c)
        {
        case 'R': r = 230; g = 20; b = 30; return true;
        case 'r': r = 120; g = 0; b = 10; return true;
        case 'G': r = 40; g = 200; b = 40; return true;
        case 'g': r = 20; g = 110; b = 20; return true;
        case 'w': r = 255; g = 255; b = 255; return true;
        case 'Y': r = 255; g = 220; b = 0; return true;
        case 'y': r = 170; g = 130; b = 0; return true;
        case 'O': r = 255; g = 170; b = 0; return true;
        case 'o': r = 150; g = 80; b = 0; return true;
        case 'P': r = 40; g = 40; b = 200; return true;
        case 'p': r = 15; g = 15; b = 90; return true;
        case 'W': r = 255; g = 255; b = 255; return true;
        case 'K': r = 255; g = 90; b = 170; return true;
        case 'C': r = 0; g = 220; b = 255; return true;
        case 'c': r = 0; g = 100; b = 160; return true;
        case 'S': r = 255; g = 30; b = 30; return true;
        case 's': r = 140; g = 0; b = 0; return true;
        default: return false;
        }
    }

    // Layout
    constexpr int kWinTop = 7, kWinBot = 24;      // reel window rows (inclusive)
    constexpr int kSymTop = 10;                    // top row of the symbol on the payline
    constexpr int kPitch = 14;                     // symbol height + gap
    constexpr int kReelX[3] = {3, 24, 45};         // each reel is 16 wide
    constexpr float kTopSpeed = 16.0f;             // symbols per second
    constexpr float kBrakeAt = 2.5f;               // symbols before the target where braking starts
    constexpr float kBackC1 = 1.2f;                // overshoot of the stop bounce
    constexpr float kBackC3 = kBackC1 + 1.0f;
    constexpr float kBackSlope = 3.0f * kBackC3 - 2.0f * kBackC1;  // d/du of the ease at u = 0

    inline SlotsData &D() { return s->sl; }

    inline void SaveCredits()
    {
        Preferences p;
        if (p.begin("ppgames", false))
        {
            p.putInt("slotcred", D().credits + D().rollup);
            p.end();
        }
    }
    inline int32_t LoadCredits()
    {
        int32_t c = 0;
        Preferences p;
        if (p.begin("ppgames", true))
        {
            c = p.getInt("slotcred", 0);
            p.end();
        }
        return c;
    }

    inline void Start(bool fresh)
    {
        SlotsData &d = D();
        memset(&d, 0, sizeof(d));
        d.credits = fresh ? LoadCredits() : 0;
        if (d.credits < 1) d.credits = 100;
        d.bet = 1;
        for (int i = 0; i < 3; ++i) d.reel[i].pos = float(Rand(kStrip));
        score = uint32_t(d.credits);
    }

    inline uint8_t SymAt(int reel, int idx) { return kStrips[reel][((idx % kStrip) + kStrip) % kStrip]; }

    // Win for three symbols, in multiples of the bet.
    inline int Payout(uint8_t a, uint8_t b, uint8_t c, uint8_t &mask)
    {
        mask = 0;
        if (a == b && b == c) { mask = 7; return kTriple[a]; }
        const int cherries = (a == Cherry) + (b == Cherry) + (c == Cherry);
        if (cherries == 2)
        {
            mask = (a == Cherry ? 1 : 0) | (b == Cherry ? 2 : 0) | (c == Cherry ? 4 : 0);
            return 3;
        }
        if (a == Cherry) { mask = 1; return 1; }  // cherry on the first reel: bet back
        return 0;
    }

    inline void Spin(uint32_t now)
    {
        SlotsData &d = D();
        if (d.spinning) return;
        // finish counting the last win first
        d.credits += d.rollup;
        d.rollup = 0;
        if (d.credits < 1) return;
        if (d.bet > d.credits) d.bet = int(d.credits);
        d.credits -= d.bet;
        d.spinning = true;
        d.spinStartMs = now;
        d.lastWin = 0;
        d.winKind = 0;
        d.winMask = 0;
        ++d.spins;
        for (int i = 0; i < 3; ++i)
        {
            SlotReel &r = d.reel[i];
            r.target = uint8_t(Rand(kStrip));
            r.phase = 1;
            r.speed = 0.0f;
            r.stopAtMs = now + 900 + 450 * i;
        }
        // Tease: first two reels match, so the last one keeps going a bit longer.
        d.tease = SymAt(0, d.reel[0].target) == SymAt(1, d.reel[1].target);
        if (d.tease) d.reel[2].stopAtMs += 1300;
        Serial.printf("[SLOTS] spin bet %d, credits %ld\n", d.bet, static_cast<long>(d.credits));
    }

    // Press while spinning: ask the next reel that isn't stopping yet to stop now.
    inline void StopNext(uint32_t now)
    {
        SlotsData &d = D();
        if (now - d.spinStartMs < 350) return;
        for (int i = 0; i < 3; ++i)
        {
            SlotReel &r = d.reel[i];
            if (r.phase == 1 && int32_t(r.stopAtMs - now) > 0)
            {
                r.stopAtMs = now;
                return;
            }
        }
    }

    inline void Settle(uint32_t now)
    {
        SlotsData &d = D();
        d.spinning = false;
        const uint8_t a = SymAt(0, d.reel[0].target), b = SymAt(1, d.reel[1].target), c = SymAt(2, d.reel[2].target);
        uint8_t mask;
        const int mult = Payout(a, b, c, mask);
        d.winMask = mask;
        d.lastWin = mult * d.bet;
        d.rollup = d.lastWin;
        d.rollupMs = now;
        d.winStartMs = now;
        d.winKind = mult == 0 ? 0 : (a == Seven && mask == 7) ? 3 : mult >= 12 ? 2 : 1;
        if (d.winKind >= 2)
            for (int i = 0; i < 24; ++i)
            {
                d.coinX[i] = float(Rand(W));
                d.coinY[i] = -float(Rand(40));
                d.coinV[i] = 18.0f + float(Rand(30));
            }
        if (d.lastWin) Serial.printf("[SLOTS] win %ld (x%d)\n", static_cast<long>(d.lastWin), mult);
        if (d.spins % 10 == 0) SaveCredits();
    }

    inline void Update(uint32_t now, float dt)
    {
        SlotsData &d = D();
        // count winnings into the credits
        if (d.rollup > 0)
        {
            const uint32_t step = d.lastWin > 60 ? 25 : 60;
            while (d.rollup > 0 && now - d.rollupMs >= step)
            {
                d.rollupMs += step;
                --d.rollup;
                ++d.credits;
            }
        }
        if (uint32_t(d.credits + d.rollup) > score) score = uint32_t(d.credits + d.rollup);

        if (d.spinning)
        {
            bool allStopped = true;
            for (int i = 0; i < 3; ++i)
            {
                SlotReel &r = d.reel[i];
                if (r.phase == 1)
                {
                    const float top = (i == 2 && d.tease && int32_t(r.stopAtMs - now) < 1300) ? kTopSpeed * 1.4f : kTopSpeed;
                    r.speed = std::min(top, r.speed + kTopSpeed * dt / 0.25f);  // spin up in ~0.25 s
                    r.pos += r.speed * dt;
                    if (r.pos >= kStrip) r.pos -= kStrip;
                    if (int32_t(now - r.stopAtMs) >= 0 && r.speed >= kTopSpeed * 0.9f)
                    {
                        float rem = fmodf(float(r.target) - r.pos + 10.0f * kStrip, float(kStrip));
                        if (rem <= kBrakeAt)
                        {
                            r.phase = 2;
                            r.brakeFrom = r.pos;
                            r.brakeDist = rem;
                            r.brakeT = 0.0f;
                            // match the current speed at the start of the ease
                            r.brakeDur = std::max(0.15f, rem * kBackSlope / r.speed);
                        }
                    }
                }
                else if (r.phase == 2)
                {
                    r.brakeT += dt;
                    const float u = std::min(1.0f, r.brakeT / r.brakeDur);
                    const float v = u - 1.0f;
                    const float e = 1.0f + kBackC3 * v * v * v + kBackC1 * v * v;
                    r.pos = r.brakeFrom + r.brakeDist * e;
                    if (u >= 1.0f)
                    {
                        r.phase = 0;
                        r.speed = 0.0f;
                        r.pos = float(r.target);
                    }
                }
                if (r.phase != 0) allStopped = false;
            }
            if (allStopped) Settle(now);
        }
        else
        {
            if (d.credits + d.rollup < 1) { GameOver(); SaveCredits(); return; }
            if (d.bet > d.credits + d.rollup) d.bet = int(std::max<int32_t>(1, d.credits + d.rollup));
            const uint32_t pause = d.winKind >= 2 ? 3500 : d.winKind ? 1500 : 700;
            if (d.autoSpin && d.rollup == 0 && now - d.winStartMs > pause) Spin(now);
        }

        if (d.winKind >= 2)
            for (int i = 0; i < 24; ++i)
            {
                d.coinY[i] += d.coinV[i] * dt;
                if (d.coinY[i] > H && now - d.winStartMs < 3000) { d.coinY[i] = -2.0f; d.coinX[i] = float(Rand(W)); }
            }
    }

    inline void Input(BleRemote::Action a, uint32_t now)
    {
        using A = BleRemote::Action;
        SlotsData &d = D();
        if (a == A::Ok || a == A::Right)
        {
            if (d.spinning) StopNext(now);
            else Spin(now);
        }
        else if (!d.spinning && a == A::Up) d.bet = std::min(3, std::min<int>(d.bet + 1, int(std::max<int32_t>(1, d.credits + d.rollup))));
        else if (!d.spinning && a == A::Down) d.bet = std::max(1, d.bet - 1);
        else if (a == A::Left) { d.autoSpin = !d.autoSpin; d.winStartMs = now; }
    }

    // Small coin: 3x3 gold diamond
    inline void Coin(int x, int y)
    {
        Px(x + 1, y, 255, 200, 0);
        Px(x, y + 1, 255, 200, 0);
        Px(x + 1, y + 1, 255, 255, 150);
        Px(x + 2, y + 1, 200, 140, 0);
        Px(x + 1, y + 2, 200, 140, 0);
    }

    inline void DrawSymbol(int x, int y, uint8_t sym, uint8_t dim)
    {
        for (int row = 0; row < 12; ++row)
        {
            const int yy = y + row;
            if (yy < kWinTop || yy > kWinBot) continue;
            const char *line = kArt[sym][row];
            for (int col = 0; col < 12; ++col)
            {
                uint8_t r, g, b;
                if (!Pal(line[col], r, g, b)) continue;
                Px(x + col, yy, uint8_t(r * dim / 255), uint8_t(g * dim / 255), uint8_t(b * dim / 255));
            }
        }
    }

    inline void Draw(uint32_t now)
    {
        SlotsData &d = D();
        Clear();
        const uint32_t sinceWin = now - d.winStartMs;
        const bool celebrating = !d.spinning && d.winKind && sinceWin < (d.winKind == 3 ? 6000u : d.winKind == 2 ? 4000u : 2000u);

        // reels
        for (int i = 0; i < 3; ++i)
        {
            const SlotReel &r = d.reel[i];
            const int x0 = kReelX[i];
            // dark reel background so the window reads as a drum
            for (int y = kWinTop; y <= kWinBot; ++y)
            {
                const int dist = abs(2 * y - (kWinTop + kWinBot));
                const uint8_t v = uint8_t(std::max(0, 22 - dist));
                Box(x0, y, 16, 1, v, v, v + 4);
            }
            const int c = int(floorf(r.pos));
            const float f = r.pos - float(c);
            const bool blur = r.phase == 1 && r.speed > kTopSpeed * 0.6f;
            for (int j = -2; j <= 2; ++j)
            {
                const int y = kSymTop + int(lroundf((f - float(j)) * kPitch));
                uint8_t dim = blur ? 150 : 255;
                // winning symbols pulse
                if (celebrating && j == 0 && (d.winMask & (1 << i))) dim = ((now / 150) % 2) ? 255 : 90;
                else if (celebrating && j == 0) dim = 110;
                DrawSymbol(x0 + 2, y, SymAt(i, c + j), dim);
            }
        }

        // frame with chasing lights around the reels
        const int fx0 = 1, fx1 = 62, fy0 = kWinTop - 1, fy1 = kWinBot + 1;
        for (int x = fx0; x <= fx1; ++x) { Px(x, fy0, 70, 40, 0); Px(x, fy1, 70, 40, 0); }
        for (int y = fy0; y <= fy1; ++y) { Px(fx0, y, 70, 40, 0); Px(fx1, y, 70, 40, 0); }
        for (int i = 0; i < 2; ++i)
            for (int y = fy0; y <= fy1; ++y) Px(kReelX[i] + 17, y, 50, 30, 0), Px(kReelX[i] + 18, y, 50, 30, 0);
        {
            const int perim = 2 * (fx1 - fx0) + 2 * (fy1 - fy0);
            const uint32_t rate = d.spinning ? 25 : celebrating ? 18 : 120;
            const int shift = int((now / rate) % 4);
            for (int k = 0; k < perim; ++k)
            {
                if ((k + shift) % 4) continue;
                int x, y;
                if (k < fx1 - fx0) { x = fx0 + k; y = fy0; }
                else if (k < (fx1 - fx0) + (fy1 - fy0)) { x = fx1; y = fy0 + (k - (fx1 - fx0)); }
                else if (k < 2 * (fx1 - fx0) + (fy1 - fy0)) { x = fx1 - (k - (fx1 - fx0) - (fy1 - fy0)); y = fy1; }
                else { x = fx0; y = fy1 - (k - 2 * (fx1 - fx0) - (fy1 - fy0)); }
                uint8_t r = 255, g = 200, b = 60;
                if (celebrating && d.winKind == 3) Hsv(uint16_t((k * 12 + now / 3) % 360), r, g, b);
                else if (celebrating && (now / 120) % 2) { r = 255; g = 255; b = 255; }
                Px(x, y, r, g, b);
            }
        }
        // payline arrows
        const uint8_t pa = d.tease && d.spinning && d.reel[2].phase != 0 ? (((now / 80) % 2) ? 255 : 60) : 200;
        Px(0, 15, pa, 0, 0); Px(0, 16, pa, 0, 0);
        Px(63, 15, pa, 0, 0); Px(63, 16, pa, 0, 0);
        if (d.tease && d.spinning && d.reel[2].phase != 0)
        {
            // flash the last reel's frame while it decides
            const uint8_t v = ((now / 80) % 2) ? 255 : 0;
            for (int y = fy0; y <= fy1; ++y) { Px(kReelX[2] - 2, y, v, 0, v / 2); Px(kReelX[2] + 16, y, v, 0, v / 2); }
        }

        // top: credits (left), bet as coins (right), auto marker
        Number(1, 0, uint32_t(std::max<int32_t>(0, d.credits)), 255, 200, 0);
        for (int i = 0; i < d.bet; ++i) Coin(60 - i * 4, 1);
        if (d.autoSpin && (now / 500) % 2) Box(46, 2, 2, 2, 0, 200, 255);

        // bottom: last win, or a hint to spin
        if (d.lastWin > 0 && !d.spinning)
        {
            const uint8_t g = (celebrating && (now / 150) % 2) ? 255 : 180;
            const int w = NumberWidth(uint32_t(d.lastWin));
            Number((W - w) / 2, 27, uint32_t(d.lastWin), 40, g, 40);
            const int px = (W - w) / 2 - 5;  // "+" in front of the amount
            Box(px, 29, 3, 1, 40, g, 40);
            Box(px + 1, 28, 1, 3, 40, g, 40);
        }
        else if (!d.spinning)
        {
            // little down-arrow "pull" hint that bobs
            const int y = 27 + int((now / 300) % 2);
            const uint8_t v = 120;
            Px(31, y, v, v, v); Px(32, y, v, v, v);
            Px(30, y + 1, v, v, v); Px(31, y + 1, v, v, v); Px(32, y + 1, v, v, v); Px(33, y + 1, v, v, v);
            Px(31, y + 2, v, v, v); Px(32, y + 2, v, v, v);
        }

        // big wins: coin shower; jackpot: rainbow wash at the top and bottom edge rows
        if (d.winKind >= 2 && sinceWin < 5000)
            for (int i = 0; i < 24; ++i)
                if (d.coinY[i] > -3 && d.coinY[i] < H) Coin(int(d.coinX[i]), int(d.coinY[i]));
        if (celebrating && d.winKind == 3)
            for (int x = 0; x < W; ++x)
            {
                uint8_t r, g, b;
                Hsv(uint16_t((x * 8 + now / 2) % 360), r, g, b);
                Px(x, 31, r, g, b);
            }
    }
}
