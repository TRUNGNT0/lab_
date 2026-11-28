#!/usr/bin/env python3
"""
ota_agent.py – Script thực thi cập nhật OTA cho SafeGate.

Được gọi bởi ota_server.py như một subprocess:
    python ota_agent.py <tag>

Ghi log ra stdout theo format:
    [HH:MM:SS] [LEVEL] message

Exit code: 0 = thành công, 1 = thất bại (đã rollback).
"""
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

# Thêm thư mục cha vào sys.path để import ota_config
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ota_config import (
    APP_DIR,
    BACKUP_DIR,
    HEALTH_INTERVAL,
    HEALTH_RETRIES,
    HEALTH_URL,
    REPO_URL,
    SERVICE_NAME,
)

# TEST_MODE=1 → bỏ qua systemctl, không cần sudo
# Bật bằng: OTA_TEST_MODE=1 python ota_agent.py <tag>
TEST_MODE = os.environ.get("OTA_TEST_MODE", "0") == "1"

# Các thư mục/file KHÔNG bao giờ bị backup ghi đè (data người dùng + môi trường)
# .git cũng được loại trừ: không backup/restore git history
#   → trên Pi: git checkout thực sự cập nhật working tree
#   → trên Windows: tránh PermissionError do Windows lock file trong .git/objects
DATA_EXCLUDE = {"users.db", "logs", ".venv", "__pycache__", "models", "test_images", ".git"}


# ─────────────────────────── Tiện ích log ──────────────────────────────────────

def log(msg: str, level: str = "INFO") -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] [{level}] {msg}", flush=True)


def run_cmd(cmd: list[str], cwd: Path | None = None) -> None:
    """Chạy lệnh shell, in output, raise RuntimeError nếu lỗi."""
    log(f"$ {' '.join(str(c) for c in cmd)}")
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    for line in (result.stdout or "").strip().splitlines():
        log(f"  {line}")
    if result.returncode != 0:
        err = (result.stderr or "").strip() or "(no stderr)"
        for line in err.splitlines():
            log(f"  {line}", "ERROR")
        raise RuntimeError(f"Lệnh thất bại (exit {result.returncode}): {' '.join(str(c) for c in cmd)}")


# ─────────────────────────── Các bước cập nhật ────────────────────────────────

def step_backup() -> Path:
    """Bước 1 – Sao lưu code hiện tại (không sao lưu data/models)."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = BACKUP_DIR / f"backup_{ts}"
    dest.mkdir(parents=True, exist_ok=True)

    for item in APP_DIR.iterdir():
        if item.name in DATA_EXCLUDE:
            continue
        target = dest / item.name
        if item.is_dir():
            shutil.copytree(item, target,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
        else:
            shutil.copy2(item, target)

    log(f"Sao lưu xong → {dest}")
    return dest


def step_download(tag: str) -> None:
    """Bước 2 – Tải code mới từ GitHub qua git."""
    if not (APP_DIR / ".git").exists():
        # Chưa có git repo → clone mới (giữ lại các file data)
        log(f"Chưa có git repo, clone {REPO_URL} ...")
        tmp = APP_DIR.parent / "_safegate_clone_tmp"
        if tmp.exists():
            shutil.rmtree(tmp)
        run_cmd(["git", "clone", "--depth", "1", "--branch", tag, REPO_URL, str(tmp)])

        # Copy code mới vào APP_DIR, bỏ qua data
        for item in tmp.iterdir():
            if item.name in DATA_EXCLUDE or item.name == ".git":
                continue
            target = APP_DIR / item.name
            if target.exists():
                shutil.rmtree(target) if target.is_dir() else target.unlink()
            shutil.copytree(item, target) if item.is_dir() else shutil.copy2(item, target)
        shutil.rmtree(tmp)
    else:
        # Có git repo sẵn
        if TEST_MODE:
            # Không có remote origin khi test local → bỏ qua fetch, dùng tag local
            log("⚡ TEST MODE: bỏ qua git fetch (không có remote), checkout tag local ...")
        else:
            log("git fetch --tags origin ...")
            run_cmd(["git", "fetch", "--tags", "--prune", "origin"], cwd=APP_DIR)

        log(f"git checkout {tag} ...")
        run_cmd(["git", "checkout", tag], cwd=APP_DIR)
        # Đặt lại trạng thái working tree cho sạch
        run_cmd(["git", "reset", "--hard", tag], cwd=APP_DIR)
        run_cmd(["git", "clean", "-fd",
                 "--exclude=users.db",
                 "--exclude=logs/",
                 "--exclude=.venv/",
                 "--exclude=models/",
                 "--exclude=test_images/"], cwd=APP_DIR)


def step_install_deps() -> None:
    """Bước 3 – Cài / cập nhật thư viện Python trong .venv."""
    # Tìm pip trong virtualenv
    pip = APP_DIR / ".venv" / "bin" / "pip"
    if not pip.exists():
        pip = APP_DIR / ".venv" / "Scripts" / "pip.exe"   # Windows (dev)
    if not pip.exists():
        log("Không tìm thấy .venv/bin/pip, dùng pip3 hệ thống", "WARN")
        pip = "pip3"

    for req_name in ["requirements.txt", "requirements-ppe.txt"]:
        req_path = APP_DIR / req_name
        if req_path.exists():
            log(f"pip install -r {req_name} ...")
            run_cmd([str(pip), "install", "--upgrade", "-r", str(req_path)])
        else:
            log(f"{req_name} không tồn tại, bỏ qua")


def step_restart_service() -> None:
    """Bước 4 – Khởi động lại systemd service."""
    if TEST_MODE:
        log("⚡ TEST MODE: bỏ qua systemctl restart, giả lập 2s khởi động...")
        time.sleep(2)
        log("   (trên Pi thật sẽ chạy: sudo systemctl restart safegate)")
        return
    run_cmd(["sudo", "systemctl", "restart", SERVICE_NAME])
    log("Đã gửi restart, chờ 3 giây service khởi động ...")
    time.sleep(3)


def step_health_check() -> None:
    """Bước 5 – Kiểm tra app phản hồi HTTP."""
    import urllib.request as _req

    for attempt in range(1, HEALTH_RETRIES + 1):
        try:
            with _req.urlopen(HEALTH_URL, timeout=5) as resp:
                if resp.status == 200:
                    log(f"Health check OK (lần {attempt}/{HEALTH_RETRIES}) ✓")
                    return
                log(f"Lần {attempt}: HTTP {resp.status}", "WARN")
        except Exception as exc:
            log(f"Lần {attempt}/{HEALTH_RETRIES}: {exc}", "WARN")

        if attempt < HEALTH_RETRIES:
            time.sleep(HEALTH_INTERVAL)

    raise RuntimeError(
        f"App không phản hồi sau {HEALTH_RETRIES} lần kiểm tra "
        f"({HEALTH_RETRIES * HEALTH_INTERVAL}s)"
    )


def step_cleanup_old_backups(keep: int = 3) -> None:
    """Bước 6 – Giữ tối đa <keep> bản backup gần nhất."""
    if not BACKUP_DIR.exists():
        return
    backups = sorted(BACKUP_DIR.glob("backup_*"), key=lambda p: p.stat().st_mtime)
    for old in backups[:-keep]:
        shutil.rmtree(old)
        log(f"Đã xóa backup cũ: {old.name}")


# ─────────────────────────── Rollback ─────────────────────────────────────────

def do_rollback(backup_path: Path | None) -> None:
    """Khôi phục code từ backup và restart service."""
    if backup_path is None or not backup_path.exists():
        log("Không tìm thấy backup để rollback!", "ERROR")
        return

    log(f"Rollback từ {backup_path.name} ...", "WARN")

    for item in backup_path.iterdir():
        if item.name in DATA_EXCLUDE:
            continue
        target = APP_DIR / item.name
        if target.exists():
            shutil.rmtree(target) if target.is_dir() else target.unlink()
        shutil.copytree(item, target) if item.is_dir() else shutil.copy2(item, target)

    if TEST_MODE:
        log("⚡ TEST MODE: bỏ qua systemctl restart sau rollback")
    else:
        try:
            run_cmd(["sudo", "systemctl", "restart", SERVICE_NAME])
            log("Service đã restart sau rollback", "WARN")
        except Exception as exc:
            log(f"Lỗi restart service sau rollback: {exc}", "ERROR")

    log("Rollback hoàn tất ✓", "WARN")


# ─────────────────────────── Main ─────────────────────────────────────────────

def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: ota_agent.py <tag-or-branch>", file=sys.stderr)
        sys.exit(1)

    tag = sys.argv[1]
    backup_path: Path | None = None

    try:
        log(f"{'=' * 50}")
        log(f"Bắt đầu cập nhật SafeGate → {tag}")
        log(f"APP_DIR : {APP_DIR}")
        log(f"BACKUP  : {BACKUP_DIR}")
        log(f"{'=' * 50}")

        log("[BƯỚC 1/6] Sao lưu code hiện tại ...")
        backup_path = step_backup()

        log("[BƯỚC 2/6] Tải code mới từ GitHub ...")
        step_download(tag)

        log("[BƯỚC 3/6] Cài / cập nhật thư viện Python ...")
        step_install_deps()

        log("[BƯỚC 4/6] Khởi động lại service SafeGate ...")
        step_restart_service()

        log("[BƯỚC 5/6] Kiểm tra hoạt động ...")
        step_health_check()

        log("[BƯỚC 6/6] Dọn dẹp backup cũ ...")
        step_cleanup_old_backups(keep=3)

        log(f"{'=' * 50}")
        log(f"✅ Cập nhật {tag} thành công!", "SUCCESS")
        log(f"{'=' * 50}")
        sys.exit(0)

    except Exception as exc:
        log(f"{'=' * 50}")
        log(f"❌ Lỗi: {exc}", "ERROR")
        log("Đang rollback về bản trước ...", "WARN")
        do_rollback(backup_path)
        log("=== ROLLBACK HOÀN TẤT ===", "WARN")
        log(f"{'=' * 50}")
        sys.exit(1)


if __name__ == "__main__":
    main()
