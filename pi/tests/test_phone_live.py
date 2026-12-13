"""Phone live frames over UDP (4 chunks) reach show_frame:  python3 pi/tests/test_phone_live.py"""
import os, socket, sys, threading, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import media  # noqa: E402

got = []
m = media.Media.__new__(media.Media)
m.bridge = type("B", (), {"add_log": staticmethod(print)})()
m.phone_frames = {"udp": 0, "http": 0, "at": 0.0}
m.show_frame = lambda rgb: got.append(bytes(rgb))
threading.Thread(target=m._phone_udp, daemon=True).start()
time.sleep(0.3)

s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
def send(fid, frame, skip=None):
    for i in range(4):
        if i != skip:
            s.sendto(b"PPL1" + bytes([fid >> 8, fid & 255, i, 4]) + frame[i * 1536:(i + 1) * 1536], ("127.0.0.1", 5006))

a, b = bytes([1]) * 6144, bytes(range(256)) * 24
send(1, a)
send(2, b, skip=2)          # lost chunk: dropped
send(3, b)
time.sleep(0.3)
ok = got == [a, b] and m.phone_frames["udp"] == 2
print("ok   phone UDP frames reassembled, a frame with a lost chunk skipped" if ok else f"FAIL got {len(got)} frames")
sys.exit(0 if ok else 1)
