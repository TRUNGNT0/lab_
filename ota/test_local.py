#!/usr/bin/env python3
"""
test_local.py – Chạy thử OTA Server trên laptop Windows/Mac/Linux.

Làm 3 việc tự động:
  1. Khởi động "Fake SafeGate" trên port 8080 (giả lập /api/status)
  2. Bật TEST_MODE để ota_agent bỏ qua systemctl
  3. Chạy OTA Server trên port 8888

Chạy:
    python ota/test_local.py

Rồi mở: http://localhost:8888
"""
import json
import os
import sys
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# ── 1. Fake SafeGate server (port 8080) ──────────────────────────────────────

FAKE_STATUS = {
    "system": {
        "title": "Safety Access [FAKE]",
        "phase": "idle",
        "started_at": time.time(),
        "uptime_s": 0,
        "hardware_mock": True,
        "users": 2,
    },
    "devices": {
        "green_led":  {"on": False, "pin": 17},
        "yellow_led": {"on": False, "pin": 23},
        "red_led":    {"on": True,  "pin": 27},
        "buzzer":     {"on": False, "pin": 22},
        "servo_left":  {"angle": 134, "pin": 18, "door": "locked"},
        "servo_right": {"angle": 95,  "pin": 13, "door": "locked"},
        "lcd":    {"connected": True, "address": "0x27", "cols": 16, "rows": 2, "lines": ["SafeGate FAKE", "Ready"]},
        "camera": {"online": True, "width": 640, "height": 480, "last_frame_at": None},
    },
    "last_event": None,
    "counters": {"granted": 3, "ppe_missing": 1, "denied": 0},
    "server_time": time.time(),
}


class FakeHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass   # im lặng

    def _json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/status":
            FAKE_STATUS["server_time"] = time.time()
            FAKE_STATUS["system"]["uptime_s"] = round(time.time() - FAKE_STATUS["system"]["started_at"], 1)
            self._json(FAKE_STATUS)
        else:
            self._json({"error": "not found"}, 404)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()


def start_fake_safegate(port=8080):
    server = ThreadingHTTPServer(("127.0.0.1", port), FakeHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server


# ── 2. Môi trường test ────────────────────────────────────────────────────────

def setup_test_env():
    os.environ["OTA_TEST_MODE"] = "1"
    os.environ["OTA_PASSWORD"]  = ""    # không cần đăng nhập khi test local


# ── 3. Khởi động OTA server ───────────────────────────────────────────────────

def start_ota_server():
    # Thêm thư mục ota/ vào path
    ota_dir = Path(__file__).resolve().parent
    sys.path.insert(0, str(ota_dir))

    from ota_server import app
    from ota_config import OTA_HOST, OTA_PORT
    app.run(host="0.0.0.0", port=OTA_PORT, debug=False, threaded=True, use_reloader=False)


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    print("=" * 55)
    print("  SafeGate OTA – Chế độ TEST LOCAL")
    print("=" * 55)

    # Kiểm tra flask
    try:
        import flask  # noqa: F401
    except ImportError:
        print("\n❌ Chưa cài Flask! Chạy:\n")
        print("   pip install flask\n")
        sys.exit(1)

    # Kiểm tra git
    import subprocess
    try:
        subprocess.run(["git", "--version"], capture_output=True, check=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        print("\n⚠️  git không tìm thấy. Cài git để test luồng download code.")
        print("   Các bước khác (backup, pip install, health check) vẫn test được.\n")

    # Kiểm tra git repo + tags
    app_dir = Path(__file__).resolve().parent.parent
    git_ok = True
    if not (app_dir / ".git").exists():
        print("\n⚠️  Chưa có git repo. Khởi tạo nhanh để test:")
        print(f"   cd {app_dir}")
        print("   git init && git add . && git commit -m 'init' && git tag v0.1.0\n")
    else:
        result = subprocess.run(
            ["git", "tag"], cwd=app_dir, capture_output=True, text=True
        )
        tags = result.stdout.strip().splitlines()
        if tags:
            print(f"\n✅ Git tags có sẵn: {', '.join(tags[-5:])}")
        else:
            print("\n⚠️  Chưa có git tag. Tạo tag để test:")
            print(f"   cd {app_dir}")
            print("   git add . && git commit -m 'init' && git tag v0.1.0\n")

    setup_test_env()

    # Start fake safegate
    print("\n[1/2] Khởi động Fake SafeGate trên port 8080 ...")
    start_fake_safegate(8080)
    time.sleep(0.3)
    print("      ✓ http://localhost:8080/api/status (trả JSON giả)")

    print("[2/2] Khởi động OTA Server trên port 8888 ...")
    print()
    print("=" * 55)
    print("  🌐 Mở trình duyệt: http://localhost:8888")
    print("  🔑 Không cần password (test mode)")
    print()
    print("  TEST MODE bật:")
    print("  - Bỏ qua: sudo systemctl restart safegate")
    print("  - Bỏ qua: health check → dùng fake server :8080")
    print("  - Giữ nguyên: git checkout, pip install, backup")
    print()
    print("  Ctrl+C để dừng")
    print("=" * 55)

    start_ota_server()


if __name__ == "__main__":
    main()
