"""Spam-tap guard: run with  python3 pi/tests/test_spam_taps.py  (needs pyserial + Pillow).

Starts the real HTTP handler against a fake bridge whose ESP takes 300 ms per command,
then hammers it the way a thumb on a phone does.
"""
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import protopanda_bridge as pb  # noqa: E402


class FakeBridge:
    connected = True
    flashing = False
    status, faces, log = {}, [], []

    def __init__(self):
        self.sent = []
        self.lock = threading.Lock()
        self.sdr = None
        self.updater = None

    def send(self, obj, force=False):
        time.sleep(0.3)                     # a slow ESP / busy UART
        with self.lock:
            self.sent.append(obj)
        return True, None


def post(base, path, obj, rid=None):
    req = urllib.request.Request(base + path, data=json.dumps(obj).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **({"X-Req-Id": rid} if rid else {})})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def main():
    bridge = FakeBridge()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), pb.make_handler(bridge))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    fails = 0

    def check(name, cond):
        nonlocal fails
        print(("ok   " if cond else "FAIL ") + name)
        fails += 0 if cond else 1

    # 1. ten taps on the same face at once -> sent once, the rest told "busy" or given the first answer
    with ThreadPoolExecutor(10) as ex:
        res = list(ex.map(lambda _: post(base, "/api/cmd", {"cmd": "face", "i": 3}), range(10)))
    faces = [o for o in bridge.sent if o.get("cmd") == "face"]
    check("10 simultaneous taps on one face reach the ESP once", len(faces) == 1)
    check("the extra taps are answered busy (409) or as duplicates",
          all(c == 200 or (c == 409 and j.get("busy")) for c, j in res))

    # 2. a quick double tap right after it finished is merged too
    bridge.sent.clear()
    post(base, "/api/cmd", {"cmd": "mic", "on": True})
    c, j = post(base, "/api/cmd", {"cmd": "mic", "on": True})
    check("a double tap right after is merged", len(bridge.sent) == 1 and c == 200 and j.get("dup"))

    # 3. ...but the same command later goes through again
    time.sleep(pb.RequestGate.WINDOW + 0.1)
    post(base, "/api/cmd", {"cmd": "mic", "on": True})
    check("the same command later is sent again", len(bridge.sent) == 2)

    # 4. game/remote buttons are never merged
    bridge.sent.clear()
    with ThreadPoolExecutor(3) as ex:
        list(ex.map(lambda _: post(base, "/api/cmd", {"cmd": "button", "b": "right"}), range(3)))
    check("three presses of ▶ are three moves", len(bridge.sent) == 3)

    # 5. different commands are not blocked by each other
    bridge.sent.clear()
    with ThreadPoolExecutor(2) as ex:
        list(ex.map(lambda o: post(base, "/api/cmd", o), [{"cmd": "face", "i": 1}, {"cmd": "face", "i": 2}]))
    check("two different faces both go through", len(bridge.sent) == 2)

    # 6. a retry with the same request id is answered without sending again
    bridge.sent.clear()
    post(base, "/api/cmd", {"cmd": "bright", "v": 100}, rid="abc")
    time.sleep(pb.RequestGate.WINDOW + 0.1)
    c, j = post(base, "/api/cmd", {"cmd": "bright", "v": 100}, rid="abc")
    check("a retry with the same X-Req-Id is not sent twice", len(bridge.sent) == 1 and j.get("dup"))

    srv.shutdown()
    print("all good" if not fails else f"{fails} failed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
