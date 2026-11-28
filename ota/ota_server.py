#!/usr/bin/env python3
"""
ota_server.py – Admin web server cho OTA SafeGate.
Port 8888, hoàn toàn độc lập với preview_server.py (port 8080).

Chạy:
    python ota/ota_server.py
    # hoặc qua systemd: sudo systemctl start safegate-ota
"""
import json
import queue
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    Response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

# Thêm thư mục ota/ vào sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ota_config import (
    ADMIN_PASSWORD,
    APP_DIR,
    BACKUP_DIR,
    GITHUB_API,
    HEALTH_URL,
    OTA_HOST,
    OTA_PORT,
    REPO_NAME,
    REPO_OWNER,
    SERVICE_NAME,
)

# ── Flask app ─────────────────────────────────────────────────────────────────
_templates = Path(__file__).resolve().parent / "templates"
app = Flask(__name__, template_folder=str(_templates))
app.secret_key = "safegate-ota-secret-32chars-changeme!"  # đổi nếu cần bảo mật hơn

# ── Job state (thread-safe) ───────────────────────────────────────────────────
_lock   = threading.Lock()
_job: dict = {
    "status":      "idle",   # idle | running | success | error
    "tag":         None,
    "started_at":  None,
    "finished_at": None,
    "log_lines":   [],
}
_sse_queues: list[queue.Queue] = []   # SSE subscribers


def _push_log(line: str) -> None:
    """Thêm dòng log và push đến tất cả SSE client đang kết nối."""
    with _lock:
        _job["log_lines"].append(line)
    for q in list(_sse_queues):
        try:
            q.put_nowait(line)
        except queue.Full:
            pass


def _finish_job(status: str) -> None:
    with _lock:
        _job["status"]      = status
        _job["finished_at"] = datetime.now().isoformat()
    # Sentinel: báo SSE client dừng lại
    for q in list(_sse_queues):
        try:
            q.put_nowait(None)
        except queue.Full:
            pass


# ── Auth decorator ────────────────────────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if ADMIN_PASSWORD and not session.get("logged_in"):
            if request.path.startswith("/api/"):
                return {"error": "Chưa đăng nhập"}, 401
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


# ── Auth routes ───────────────────────────────────────────────────────────────

@app.route("/login", methods=["GET", "POST"])
def login():
    if not ADMIN_PASSWORD:
        return redirect(url_for("index"))
    error = None
    if request.method == "POST":
        if request.form.get("password") == ADMIN_PASSWORD:
            session["logged_in"] = True
            return redirect(url_for("index"))
        error = "Sai mật khẩu, thử lại."
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ── Page routes ───────────────────────────────────────────────────────────────

@app.route("/")
@login_required
def index():
    return render_template("index.html",
                           repo_owner=REPO_OWNER,
                           repo_name=REPO_NAME)


# ── API: thông tin ────────────────────────────────────────────────────────────

@app.route("/api/releases")
@login_required
def api_releases():
    """Lấy danh sách releases từ GitHub API."""
    try:
        req = urllib.request.Request(
            GITHUB_API,
            headers={"Accept": "application/vnd.github+json",
                     "User-Agent": "SafeGate-OTA/1.0"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            releases = json.loads(resp.read())

        data = [
            {
                "tag":        r["tag_name"],
                "name":       r.get("name") or r["tag_name"],
                "published":  (r.get("published_at") or "")[:10],
                "prerelease": r.get("prerelease", False),
                "body":       (r.get("body") or "")[:200],
            }
            for r in releases
        ]
        return {"releases": data}
    except Exception as exc:
        return {"releases": [], "error": str(exc)}, 500


@app.route("/api/version")
@login_required
def api_version():
    """Trả về version hiện tại (git describe hoặc git log)."""
    try:
        result = subprocess.run(
            ["git", "describe", "--tags", "--always", "--dirty"],
            cwd=APP_DIR, capture_output=True, text=True, timeout=5
        )
        tag = result.stdout.strip() if result.returncode == 0 else "unknown"

        result2 = subprocess.run(
            ["git", "log", "-1", "--format=%h %s %ai"],
            cwd=APP_DIR, capture_output=True, text=True, timeout=5
        )
        commit = result2.stdout.strip() if result2.returncode == 0 else ""

        return {"version": tag, "commit": commit}
    except Exception as exc:
        return {"version": "unknown", "commit": "", "error": str(exc)}


@app.route("/api/backups")
@login_required
def api_backups():
    """Liệt kê các bản backup (tối đa 5 gần nhất)."""
    if not BACKUP_DIR.exists():
        return {"backups": []}
    backups = sorted(
        BACKUP_DIR.glob("backup_*"),
        key=lambda p: p.stat().st_mtime,
        reverse=True
    )
    return {"backups": [b.name for b in backups[:5]]}


@app.route("/api/service-status")
@login_required
def api_service_status():
    """Kiểm tra trạng thái systemd service."""
    try:
        result = subprocess.run(
            ["systemctl", "is-active", SERVICE_NAME],
            capture_output=True, text=True, timeout=5
        )
        active = result.stdout.strip()
        return {"service": SERVICE_NAME, "active": active}
    except Exception as exc:
        return {"service": SERVICE_NAME, "active": "unknown", "error": str(exc)}


@app.route("/api/ota/status")
@login_required
def api_ota_status():
    """Trạng thái job OTA hiện tại."""
    with _lock:
        return dict(_job)


# ── API: hành động ────────────────────────────────────────────────────────────

@app.route("/api/update", methods=["POST"])
@login_required
def api_update():
    """Kích hoạt cập nhật. Body JSON: {"tag": "v1.2.0"}"""
    with _lock:
        if _job["status"] == "running":
            return {"error": "Đang có job cập nhật chạy, vui lòng chờ"}, 409

        body = request.get_json(silent=True) or {}
        tag  = (body.get("tag") or "").strip()
        if not tag:
            return {"error": 'Thiếu trường "tag"'}, 400

        _job["status"]      = "running"
        _job["tag"]         = tag
        _job["started_at"]  = datetime.now().isoformat()
        _job["finished_at"] = None
        _job["log_lines"]   = []

    threading.Thread(target=_run_update_job, args=(tag,), daemon=True).start()
    return {"ok": True, "tag": tag}


@app.route("/api/rollback", methods=["POST"])
@login_required
def api_rollback():
    """Rollback thủ công về bản backup gần nhất (hoặc chỉ định trong body)."""
    with _lock:
        if _job["status"] == "running":
            return {"error": "Đang có job đang chạy"}, 409

    # Chọn backup
    body        = request.get_json(silent=True) or {}
    backup_name = (body.get("backup") or "").strip()

    if not BACKUP_DIR.exists():
        return {"error": "Không có backup nào"}, 404

    if backup_name:
        backup_path = BACKUP_DIR / backup_name
        if not backup_path.exists():
            return {"error": f"Backup không tồn tại: {backup_name}"}, 404
    else:
        backups = sorted(BACKUP_DIR.glob("backup_*"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not backups:
            return {"error": "Không có backup nào"}, 404
        backup_path = backups[0]

    with _lock:
        _job["status"]      = "running"
        _job["tag"]         = f"rollback:{backup_path.name}"
        _job["started_at"]  = datetime.now().isoformat()
        _job["finished_at"] = None
        _job["log_lines"]   = []

    threading.Thread(target=_run_rollback_job, args=(backup_path,), daemon=True).start()
    return {"ok": True, "backup": backup_path.name}


# ── SSE stream ────────────────────────────────────────────────────────────────

@app.route("/api/update/stream")
@login_required
def api_update_stream():
    """
    Server-Sent Events – client nhận log realtime.
    Khi kết nối, server flush ngay các dòng đã có, rồi tiếp tục stream.
    """
    q: queue.Queue = queue.Queue(maxsize=500)

    with _lock:
        existing = list(_job["log_lines"])
        is_done  = _job["status"] not in ("running", "idle")

    def generate():
        # Flush các dòng cũ
        for line in existing:
            yield f"data: {json.dumps(line)}\n\n"

        # Nếu job đã xong thì dừng ngay
        if is_done and existing:
            yield "data: __DONE__\n\n"
            return

        # Đăng ký nhận log mới
        _sse_queues.append(q)
        try:
            while True:
                try:
                    line = q.get(timeout=20)
                    if line is None:                     # sentinel từ _finish_job
                        yield "data: __DONE__\n\n"
                        return
                    yield f"data: {json.dumps(line)}\n\n"
                except queue.Empty:
                    yield ": keepalive\n\n"              # giữ connection sống
        finally:
            try:
                _sse_queues.remove(q)
            except ValueError:
                pass

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control":    "no-cache",
            "X-Accel-Buffering": "no",        # tắt buffer ở nginx
        },
    )


# ── Background job runners ────────────────────────────────────────────────────

def _run_update_job(tag: str) -> None:
    """Chạy ota_agent.py như subprocess, pipe stdout → SSE."""
    agent  = Path(__file__).resolve().parent / "ota_agent.py"
    # Dùng python trong .venv của ứng dụng chính
    python = APP_DIR / ".venv" / "bin" / "python3"
    if not python.exists():
        python = Path(sys.executable)   # fallback: python hiện tại

    try:
        proc = subprocess.Popen(
            [str(python), str(agent), tag],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            cwd=str(APP_DIR),
        )
        for raw_line in proc.stdout:
            _push_log(raw_line.rstrip())
        proc.wait()
        _finish_job("success" if proc.returncode == 0 else "error")
    except Exception as exc:
        _push_log(f"[SERVER] Lỗi khởi chạy agent: {exc}")
        _finish_job("error")


def _run_rollback_job(backup_path: Path) -> None:
    """Rollback trực tiếp trong luồng server (không qua agent)."""
    DATA_EXCLUDE = {"users.db", "logs", ".venv", "__pycache__", "models", "test_images", ".git"}

    def log(msg):
        _push_log(f"[{datetime.now().strftime('%H:%M:%S')}] [ROLLBACK] {msg}")

    try:
        log(f"Khôi phục từ {backup_path.name} ...")
        for item in backup_path.iterdir():
            if item.name in DATA_EXCLUDE:
                continue
            target = APP_DIR / item.name
            if target.exists():
                shutil.rmtree(target) if target.is_dir() else target.unlink()
            shutil.copytree(item, target) if item.is_dir() else shutil.copy2(item, target)
            log(f"  Khôi phục: {item.name}")

        log(f"Restart service {SERVICE_NAME} ...")
        subprocess.run(["sudo", "systemctl", "restart", SERVICE_NAME],
                       check=True, timeout=15)
        time.sleep(3)

        # Health check nhẹ
        try:
            with urllib.request.urlopen(HEALTH_URL, timeout=5) as resp:
                if resp.status == 200:
                    log("✅ Service đang chạy bình thường sau rollback")
        except Exception:
            log("⚠️  Service chưa phản hồi (có thể vẫn đang khởi động)")

        log("✅ Rollback hoàn tất")
        _finish_job("success")
    except Exception as exc:
        log(f"❌ Lỗi rollback: {exc}")
        _finish_job("error")


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print(f"[OTA] SafeGate OTA Admin Server")
    print(f"[OTA] URL  : http://0.0.0.0:{OTA_PORT}")
    print(f"[OTA] Repo : https://github.com/{REPO_OWNER}/{REPO_NAME}")
    if ADMIN_PASSWORD:
        print(f"[OTA] Auth : password được đặt (OTA_PASSWORD)")
    else:
        print("[OTA] Auth : TẮT – ai cũng vào được (đặt OTA_PASSWORD để bật)")
    print()
    app.run(host=OTA_HOST, port=OTA_PORT, debug=False, threaded=True)
