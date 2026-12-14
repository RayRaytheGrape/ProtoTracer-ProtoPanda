"""Hexlane: a runner on three glowing lanes.

Up / Down change lanes, A jumps over the low orange bars. Pink walls can't be jumped:
change lanes. Green gems are worth extra.
"""
import random

LANE_TOP = (5, 14, 23)          # each lane is 8 pixels tall
LINES = (4, 13, 22, 31)    # dashed lane edges
RUNNER = (90, 230, 255)
WALL = (255, 60, 170)
LOW = (255, 150, 30)
GEM = (80, 255, 120)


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
        self.lane = 1
        self.y = float(LANE_TOP[1])
        self.z = 0.0
        self.vz = 0.0
        self.speed = 30.0
        self.dist = 0.0
        self.things = []        # [x, lane, kind]
        self.next_spawn = 40.0
        self.gems = 0
        self.flash = 0.0

    def score(self):
        return int(self.dist / 5) + self.gems * 15

    def _spawn(self):
        free = random.randrange(3)
        pattern = random.random()
        for lane in range(3):
            if lane == free:
                if random.random() < 0.5:
                    self.things.append([66.0, lane, "gem"])
                continue
            if pattern < 0.45:
                self.things.append([66.0, lane, "wall"])
            elif pattern < 0.8:
                self.things.append([66.0, lane, "low"])
            elif random.random() < 0.5:
                self.things.append([66.0, lane, "wall"])
        self.next_spawn = random.uniform(26, 44) + self.speed * 0.2

    def update(self, dt, keys):
        api = self.api
        self.t += dt
        self.flash = max(0.0, self.flash - dt)
        if self.state != "play":
            ready = self.state == "title" or self.t - self.over_at > 0.7
            if ready and (api.pressed("a") or api.pressed("start")):
                self.reset()
                self.state = "play"
            return
        if api.pressed("up") and self.lane > 0:
            self.lane -= 1
        if api.pressed("down") and self.lane < 2:
            self.lane += 1
        if api.pressed("a") and self.z == 0:
            self.vz = 34.0
        target = LANE_TOP[self.lane]
        self.y += (target - self.y) * min(1.0, dt * 18)
        if self.z > 0 or self.vz > 0:
            self.z += self.vz * dt
            self.vz -= 120.0 * dt
            if self.z <= 0:
                self.z, self.vz = 0.0, 0.0
        self.speed = min(85.0, self.speed + dt * 1.2)
        step = self.speed * dt
        self.dist += step
        self.next_spawn -= step
        if self.next_spawn <= 0:
            self._spawn()
        for th in self.things:
            th[0] -= step
        on_lane = min(range(3), key=lambda i: abs(LANE_TOP[i] - self.y))
        for th in self.things:
            x, lane, kind = th
            if lane != on_lane or not (5 <= x <= 11):
                continue
            if kind == "gem":
                th[0] = -99
                self.gems += 1
                self.flash = 0.15
            elif kind == "wall" or (kind == "low" and self.z < 3):
                self.state = "over"
                self.over_at = self.t
                if self.score() > self.best:
                    self.best = self.score()
                    api.data["best"] = self.best
                    api.save()
                return
        self.things = [th for th in self.things if th[0] > -6]

    def _road(self, c):
        off = int(self.dist) % 8
        for i, y in enumerate(LINES):
            col = (40, 40, 110) if i in (0, 3) else (70, 30, 120)
            for x in range(-off, 64, 8):
                c.line(x, y, x + 4, y, col)

    def draw(self, c):
        self._road(c)
        if self.state == "title":
            c.rect(8, 7, 48, 18, (0, 0, 0))
            c.text("HEXLANE", 32, 9, RUNNER, center=True)
            if int(self.t * 2) % 2 == 0:
                c.text("A: RUN", 32, 17, (255, 255, 255), center=True)
            return
        for x, lane, kind in self.things:
            top = LANE_TOP[lane]
            xi = int(x)
            if kind == "wall":
                c.rect(xi, top, 3, 8, WALL)
                c.line(xi, top, xi + 2, top, (255, 200, 240))
            elif kind == "low":
                c.rect(xi, top + 5, 4, 3, LOW)
            else:
                c.pixel(xi + 1, top + 2, GEM)
                c.line(xi, top + 3, xi + 2, top + 3, GEM)
                c.pixel(xi + 1, top + 4, GEM)
        y = int(round(self.y)) + 2 - int(self.z)
        if self.z > 0:
            c.line(7, int(round(self.y)) + 7, 10, int(round(self.y)) + 7, (30, 60, 70))
        legs = int(self.t * 12) % 2 if self.z == 0 and self.state == "play" else 0
        col = (255, 255, 255) if self.flash > 0 else RUNNER
        c.rect(8, y, 3, 4, col)
        c.pixel(9, y - 1, col)
        c.pixel(8 + legs * 2, y + 4, col)
        w = self.api.text_width(self.score())
        c.rect(62 - w, 0, w + 2, 4, (0, 0, 0))
        c.text(self.score(), 63 - w, 0, (255, 255, 255))
        if self.state == "over":
            c.rect(6, 7, 52, 18, (0, 0, 0))
            c.text("SCORE %d" % self.score(), 32, 9, (255, 255, 255), center=True)
            c.text("BEST %d" % self.best, 32, 17, RUNNER, center=True)
