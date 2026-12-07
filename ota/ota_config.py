"""
ota_config.py – Cấu hình cho OTA Server và Agent.
Chỉnh sửa REPO_OWNER / REPO_NAME trước khi chạy.
"""
import os
from pathlib import Path

# ── Repo GitHub (public) ───────────────────────────────────────────────────────
REPO_OWNER = "TRUNGNT0"            # ← THAY thành username GitHub của bạn
REPO_NAME  = "lab_"       
REPO_URL   = f"https://github.com/{REPO_OWNER}/{REPO_NAME}.git"
GITHUB_API = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/releases"

# ── Đường dẫn trên Raspberry Pi ───────────────────────────────────────────────
# APP_DIR  = thư mục gốc dự án (cha của thư mục ota/)
APP_DIR    = Path(__file__).resolve().parent.parent
BACKUP_DIR = Path.home() / "safegate_backups"   # ~/safegate_backups/

# ── Systemd service của ứng dụng chính ────────────────────────────────────────
SERVICE_NAME = "safegate"                   # tên file: /etc/systemd/system/safegate.service

# ── Web Dashboard (Next.js) ───────────────────────────────────────────────────
# Chỉ build/restart khi đã cài service (bash install_dashboard.sh), ngược lại bỏ qua.
DASHBOARD_DIR        = APP_DIR / "dashboard"
DASHBOARD_SERVICE    = "safegate-dashboard"   # /etc/systemd/system/safegate-dashboard.service
DASHBOARD_HEALTH_URL = "http://localhost:3000/"
DASHBOARD_BUILD_MEMORY_MB = 1024              # giới hạn heap Node khi build trên Pi

# ── Health check sau khi restart ─────────────────────────────────────────────
HEALTH_URL      = "http://localhost:8080/api/status"
HEALTH_RETRIES  = 10    # số lần thử
HEALTH_INTERVAL = 3     # giây giữa mỗi lần thử

# ── OTA Web Server ────────────────────────────────────────────────────────────
OTA_HOST = "0.0.0.0"
OTA_PORT = 8888

# ── Xác thực Admin ────────────────────────────────────────────────────────────
# Đặt biến môi trường OTA_PASSWORD để ghi đè.
# Đặt rỗng "" để tắt xác thực (chỉ dùng khi mạng nội bộ an toàn).
ADMIN_PASSWORD = os.environ.get("OTA_PASSWORD", "safegate-ota")
