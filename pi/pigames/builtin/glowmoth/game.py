"""Glowmoth: steer a glowing moth through a winding cave.

Hold A (or Up) to flutter upwards, let go to sink. Grab the floating spores for extra points.
"""
import math
import random

CAVE = [(40, 14, 70), (58, 20, 96), (76, 28, 120), (58, 20, 96)]
MOTH = (255, 236, 120)
SPORE = (90, 255, 170)


class Game:
    fps = 30

    def __init__(self, api):
        self.api = api
        self.best = int(api.data.get("best", 0))
        self.state = "title"
        self.t = 0.0
        self.over_at = 0.0
        self.reset()

    def reset(self):
        self.top = [3] * 64
        self.bot = [29] * 64
        self.centre = 16.0
        self.gap = 22.0
        self.scroll = 0.0
        self.dist = 0
        self.speed = 18.0
        self.y = 16.0
        self.vy = 0.0
        self.trail = []
        self.spores = []
        self.bonus = 0
        self.sparks = []

    def score(self):
        return self.dist // 4 + self.bonus

    def _column(self):
        self.centre += random.choice((-1.5, -1, 0, 0, 1, 1.5))
        want_gap = max(11.0, 22.0 - self.dist / 160.0)
        self.gap += (want_gap - self.gap) * 0.1
        half = self.gap / 2
        self.centre = min(31 - half, max(1 + half, self.centre))
        self.top.append(int(round(self.centre - half)))
        self.bot.append(int(round(self.centre + half)))
        del self.top[0], self.bot[0]
        if random.random() < 0.04:
            self.spores.append([63.0, float(random.randint(self.top[-1] + 2, self.bot[-1] - 3))])

    def update(self, dt, keys):
        api = self.api
        self.t += dt
        if self.state != "play":
            for s in self.sparks:
                s[0] += s[2] * dt
                s[1] += s[3] * dt
                s[3] += 40 * dt
                s[4] -= dt
            self.sparks = [s for s in self.sparks if s[4] > 0]
            ready = self.state == "title" or self.t - self.over_at > 0.7
            if ready and (api.pressed("a") or api.pressed("start")):
                self.reset()
                self.state = "play"
            return
        self.speed = min(42.0, 18.0 + self.dist / 90.0)
        self.scroll += self.speed * dt
        while self.scroll >= 1:
            self.scroll -= 1
            self.dist += 1
            self._column()
            for s in self.spores:
                s[0] -= 1
        lift = "a" in keys or "up" in keys
        self.vy += (-115.0 if lift else 70.0) * dt
        self.vy = max(-38.0, min(38.0, self.vy))
        self.y += self.vy * dt
        self.trail = ([(14, self.y)] + self.trail)[:7]
        x = 14
        for s in self.spores:
            if abs(s[0] - x) < 2.5 and abs(s[1] - self.y) < 2.5:
                s[0] = -10
                self.bonus += 10
        self.spores = [s for s in self.spores if s[0] > -2]
        yi = int(self.y)
        if yi < self.top[x] or yi + 1 >= self.bot[x] or yi < self.top[x + 1] or yi + 1 >= self.bot[x + 1]:
            self.state = "over"
            self.over_at = self.t
            self.sparks = [[x, self.y, random.uniform(-30, 30), random.uniform(-40, 10), random.uniform(0.4, 1.0)]
                           for _ in range(14)]
            if self.score() > self.best:
                self.best = self.score()
                api.data["best"] = self.best
                api.save()

    def _draw_cave(self, c):
        off = self.dist
        for x in range(64):
            col = CAVE[((x + off) // 6) % 4]
            if self.top[x] > 0:
                c.rect(x, 0, 1, self.top[x], col)
            if self.bot[x] < 32:
                c.rect(x, self.bot[x], 1, 32 - self.bot[x], col)
            c.pixel(x, self.top[x] - 1, (150, 70, 190))
            c.pixel(x, self.bot[x], (150, 70, 190))

    def draw(self, c):
        if self.state == "title":
            self._draw_cave(c)
            c.rect(6, 8, 52, 15, (0, 0, 0))
            c.text("GLOWMOTH", 32, 10, MOTH, center=True)
            if int(self.t * 2) % 2 == 0:
                c.text("A: FLY", 32, 17, (200, 200, 255), center=True)
            return
        self._draw_cave(c)
        for sx, sy in self.spores:
            glow = SPORE if int(self.t * 6 + sx) % 2 else (40, 160, 110)
            c.pixel(sx, sy, glow)
            c.pixel(sx + 1, sy, (30, 120, 80))
            c.pixel(sx - 1, sy, (30, 120, 80))
            c.pixel(sx, sy - 1, (30, 120, 80))
            c.pixel(sx, sy + 1, (30, 120, 80))
        if self.state == "play":
            for i, (tx, ty) in enumerate(self.trail[1:], 1):
                k = 1.0 - i / 8.0
                c.pixel(tx - i, ty + 1, (int(180 * k), int(150 * k), int(40 * k)))
            x, y = 14, int(self.y)
            flap = int(self.t * 14) % 2
            c.rect(x, y, 2, 2, MOTH)
            c.pixel(x - 1, y - flap, (255, 255, 255))
            c.pixel(x + 2, y - flap, (255, 255, 255))
        for s in self.sparks:
            k = max(0.0, min(1.0, s[4]))
            c.pixel(s[0], s[1], (255, int(200 * k), int(60 * k)))
        c.text(self.score(), 63 - self.api.text_width(self.score()), 1, (255, 255, 255))
        if self.state == "over":
            c.rect(8, 9, 48, 15, (0, 0, 0))
            c.text("SCORE %d" % self.score(), 32, 10, (255, 255, 255), center=True)
            c.text("BEST %d" % self.best, 32, 17, MOTH, center=True)
            if math.sin(self.t * 6) > 0:
                c.pixel(9, 10, SPORE)
