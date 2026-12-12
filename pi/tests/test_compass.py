"""Compass (MPU9250) on the Pi side: run with  python3 pi/tests/test_compass.py  (needs numpy).

Checks which offset the radar heading uses (gyro "north" vs compass "mag_trim"), what
"I'm facing north" and "Recenter" change, and that the calibration buttons reach the ESP.
"""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import protopanda_sdr as ps  # noqa: E402


class FakeBridge:
    def __init__(self):
        self.sent, self.imu, self.imu_at, self.magcal, self.log = [], None, 0.0, None, []

    def send(self, obj, force=False):
        self.sent.append(obj)
        return True, None

    def add_log(self, line):
        self.log.append(line)


class FakeHandler:
    def _send(self, code, obj):
        self.code, self.obj = code, obj


def post(s, body):
    h = FakeHandler()
    assert s.handle(h, "POST", "/api/sdr", json.dumps(body).encode())
    return h.obj


def main():
    b = FakeBridge()
    s = ps.SdrService(b, conf_path=os.path.join(tempfile.mkdtemp(), "sdr.json"))

    # MPU6050: gyro heading, "north" offset
    b.imu, b.imu_at = {"type": "imu", "hdg": 30.0, "cmp": "none"}, time.time()
    post(s, {"action": "north"})
    assert abs(s.conf["north"] + 30) < 0.01 and s.conf["mag_trim"] == 0, s.conf
    assert abs(s.heading()) < 0.01
    b.imu = {"type": "imu", "hdg": 120.0, "cmp": "none"}
    assert abs(s.heading() - 90) < 0.01

    # MPU9250 calibrated: compass heading, "north" is ignored, "I'm facing north" sets mag_trim
    b.imu = {"type": "imu", "hdg": 10.0, "cmp": "ok", "fld": 48}
    assert abs(s.heading() - 10) < 0.01, s.heading()
    post(s, {"action": "north"})
    assert abs(s.conf["mag_trim"] + 10) < 0.01 and abs(s.conf["north"] + 30) < 0.01, s.conf
    assert abs(s.heading()) < 0.01
    st = post(s, {"action": "recenter"})          # levels only: compass north stays
    assert b.sent[-1] == {"cmd": "imu", "recenter": True}
    assert abs(s.conf["mag_trim"] + 10) < 0.01
    assert st["compass"]["state"] == "ok" and st["compass"]["field"] == 48

    # field looks wrong: still compass-referenced (gyro carries on from the last good heading)
    b.imu = {"type": "imu", "hdg": 350.0, "cmp": "bad"}
    assert abs(s.heading() - 340) < 0.01

    # calibration buttons
    post(s, {"action": "magcal_start"})
    assert b.sent[-1] == {"cmd": "imu", "magcal": "start"} and b.magcal["state"] == "starting"
    for what in ("finish", "cancel"):
        post(s, {"action": "magcal_" + what})
        assert b.sent[-1] == {"cmd": "imu", "magcal": what}
    post(s, {"action": "magcal_clear"})
    assert b.sent[-1] == {"cmd": "imu", "magcal": "clear"} and s.conf["mag_trim"] == 0
    print("compass: all checks passed")


if __name__ == "__main__":
    main()
