"""Spark Jar: catch the falling sparks in your jar, dodge the soot.

Left / Right move the jar, A dashes. Each spark you miss or soot you catch costs a heart.
Catching sparks in a row builds a combo.
"""
import random

JAR = (140, 200, 255)
SOOT = (70, 70, 80)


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
        self.x = 28.0
        self.face = 1
        self.dash = 0.0
        self.drops = []          # [x, y, vy, kind]
        self.bits = []           # burst particles [x, y, vx, vy, life, colour]
        self.spawn_in = 0.5
        self.hearts = 5
        self.points = 0
        self.combo = 0
        self.level = 0.0
        self.hurt = 0.0

    def _burst(self, x, y, col, n=6):
        for _ in range(n):
            self.bits.append([x, y, random.uniform(-25, 25), random.uniform(-35, -5), random.uniform(0.3, 0.6), col])

    def update(self, dt, keys):
        api = self.api
        self.t += dt
        self.hurt = max(0.0, self.hurt - dt)
        for b in self.bits:
            b[0] += b[2] * dt
            b[1] += b[3] * dt
            b[3] += 80 * dt
            b[4] -= dt
        self.bits = [b for b in self.bits if b[4] > 0]
        if self.state != "play":
            ready = self.state == "title" or self.t - self.over_at > 0.7
            if ready and (api.pressed("a") or api.pressed("start")):
                self.reset()
                self.state = "play"
            return
        move = ("right" in keys) - ("left" in keys)
        if move:
            self.face = move
        if api.pressed("a") and self.dash <= 0:
            self.dash = 0.14
        speed = 150.0 if self.dash > 0 else 48.0
        self.dash -= dt
        self.x += (self.face if self.dash > 0 else move) * speed * dt
        self.x = max(0.0, min(56.0, self.x))
        self.level = min(1.0, self.level + dt / 90.0)
        self.spawn_in -= dt
        if self.spawn_in <= 0:
            kind = "soot" if random.random() < 0.18 + 0.12 * self.level else "spark"
            self.drops.append([random.uniform(1, 62), -2.0, random.uniform(10, 16) + 22 * self.level, kind])
            self.spawn_in = random.uniform(0.45, 0.9) - 0.3 * self.level
        jx = self.x
        for d in self.drops:
            d[1] += d[2] * dt
            if 25 <= d[1] <= 28 and jx - 0.5 <= d[0] <= jx + 8.5:
                if d[3] == "spark":
                    self.combo += 1
                    self.points += 1 + self.combo // 5
                    self._burst(d[0], 26, (255, 210, 80))
                else:
                    self._lose(d[0])
                d[1] = 99
            elif d[1] > 31 and d[1] < 90:
                if d[3] == "spark":
                    self._lose(d[0])
                d[1] = 99
        self.drops = [d for d in self.drops if d[1] < 90]
        if self.hearts <= 0:
            self.state = "over"
            self.over_at = self.t
            if self.points > self.best:
                self.best = self.points
                api.data["best"] = self.best
                api.save()

    def _lose(self, x):
        self.hearts -= 1
        self.combo = 0
        self.hurt = 0.3
        self._burst(x, 29, (120, 120, 140), 4)

    def draw(self, c):
        if self.state == "title":
            for i in range(6):
                x = (i * 11 + int(self.t * 7)) % 64
                y = (i * 7 + int(self.t * 13)) % 32
                c.pixel(x, y, (255, 160 + i * 15, 40))
            c.rect(8, 7, 48, 18, (0, 0, 0))
            c.text("SPARK JAR", 32, 9, (255, 190, 60), center=True)
            if int(self.t * 2) % 2 == 0:
                c.text("A: CATCH", 32, 17, (255, 255, 255), center=True)
            return
        for x, y, vy, kind in self.drops:
            if kind == "spark":
                hot = (255, 230, 120) if int(self.t * 10 + x) % 2 else (255, 140, 30)
                c.pixel(x, y, hot)
                c.pixel(x, y - 1, (160, 60, 0))
                c.pixel(x, y - 2, (60, 20, 0))
            else:
                c.rect(x - 1, y - 1, 2, 2, SOOT)
                c.pixel(x, y, (200, 30, 30))
        for b in self.bits:
            k = max(0.0, min(1.0, b[4] * 2))
            c.pixel(b[0], b[1], tuple(int(v * k) for v in b[5]))
        jx = int(self.x)
        col = (255, 80, 80) if self.hurt > 0 else JAR
        c.line(jx, 25, jx, 31, col)
        c.line(jx + 8, 25, jx + 8, 31, col)
        c.line(jx, 31, jx + 8, 31, col)
        fill = min(5, self.combo // 2)
        if fill:
            c.rect(jx + 1, 31 - fill, 7, fill, (255, 150 + min(100, self.combo * 5), 40))
        for i in range(self.hearts):
            c.pixel(1 + i * 3, 1, (255, 60, 90))
            c.pixel(2 + i * 3, 1, (255, 60, 90))
        c.text(self.points, 63 - self.api.text_width(self.points), 0, (255, 255, 255))
        if self.state == "over":
            c.rect(6, 7, 52, 18, (0, 0, 0))
            c.text("SCORE %d" % self.points, 32, 9, (255, 255, 255), center=True)
            c.text("BEST %d" % self.best, 32, 17, (255, 190, 60), center=True)
