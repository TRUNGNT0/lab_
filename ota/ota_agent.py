#!/usr/bin/env python3
"""
ota_agent.py – Script thực thi cập nhật OTA cho SafeGate.

Được gọi bởi ota_server.py như một subprocess:
    python ota_agent.py <tag>                    # cập nhật lên <tag>
    python ota_agent.py --rollback <backup_dir>  # khôi phục thủ công

Ghi log ra stdout theo format:
    [HH:MM:SS] [LEVEL] message

Exit code: 0 = thành công, 1 = thất bại (đã rollback).
"""
import os
import shutil
import stat
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

# Thêm thư mục ota/ vào sys.path để import ota_config
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ota_config import (
    APP_DIR,
    BACKUP_DIR,
    DASHBOARD_BUILD_MEMORY_MB,
    DASHBOARD_DIR,
    DASHBOARD_HEALTH_URL,
    DASHBOARD_SERVICE,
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

# dashboard/node_modules: rất lớn và cài lại được bằng `npm ci` → không backup,
# và khi khôi phục thì giữ nguyên bản đang có (cài lại nếu package-lock khác).
KEEP_ON_RESTORE = {"node_modules"}

TOTAL_STEPS = 7

# Bước build có chạy không (để biết có cần restart / health check dashboard)
_dashboard_rebuilt = False


# ─────────────────────────── Tiện ích ─────────────────────────────────────────

def log(msg: str, level: str = "INFO") -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] [{level}] {msg}", flush=True)


def step(n: int, msg: str) -> None:
    log(f"[BƯỚC {n}/{TOTAL_STEPS}] {msg}")


def run_cmd(cmd: list, cwd: Path | None = None, env: dict | None = None) -> None:
    """Chạy lệnh shell, in output, raise RuntimeError nếu lỗi."""
    log(f"$ {' '.join(str(c) for c in cmd)}")
    result = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    for line in (result.stdout or "").strip().splitlines():
        log(f"  {line}")
    if result.returncode != 0:
        err = (result.stderr or "").strip() or "(no stderr)"
        for line in err.splitlines():
            log(f"  {line}", "ERROR")
        raise RuntimeError(f"Lệnh thất bại (exit {result.returncode}): {' '.join(str(c) for c in cmd)}")


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def _replace(src: Path, dst: Path) -> None:
    """Đưa dst về đúng như src, nhưng giữ lại các thư mục KEEP_ON_RESTORE có sẵn trong dst."""
    if src.is_dir() and dst.is_dir() and not dst.is_symlink():
        for child in dst.iterdir():
            if child.name not in KEEP_ON_RESTORE and not (src / child.name).exists():
                _remove(child)
        for child in src.iterdir():
            _replace(child, dst / child.name)
        return
    if dst.exists() or dst.is_symlink():
        _remove(dst)
    if src.is_dir():
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)


def _is_special(path: Path) -> bool:
    """Named pipe / socket / device: không copy được (lgpio tạo pipe .lgd-nfy* trong thư mục chạy main.py)."""
    if path.name.startswith(".lgd-"):
        return True
    try:
        mode = path.lstat().st_mode
    except OSError:
        return True
    return not (stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode))


def _backup_ignore(dirpath: str, names: list[str]) -> set[str]:
    """Bỏ qua cache Python, node_modules, .next/cache và file đặc biệt (pipe, socket) khi backup."""
    ignored = {n for n in names if n in ("__pycache__", "node_modules") or n.endswith((".pyc", ".pyo"))}
    ignored |= {n for n in names if _is_special(Path(dirpath) / n)}
    if Path(dirpath).name == ".next" and "cache" in names:
        ignored.add("cache")
    return ignored


def _git_rev() -> str | None:
    if not (APP_DIR / ".git").exists():
        return None
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=APP_DIR, capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def _changed_since(old_rev: str | None, path: str) -> bool:
    """True nếu <path> khác giữa old_rev và HEAD (không biết old_rev → coi như có đổi)."""
    if not old_rev:
        return True
    result = subprocess.run(["git", "diff", "--quiet", old_rev, "HEAD", "--", path], cwd=APP_DIR)
    return result.returncode != 0


def dashboard_installed() -> bool:
    """Dashboard chỉ được build/restart khi đã chạy install_dashboard.sh."""
    return DASHBOARD_DIR.is_dir() and Path(f"/etc/systemd/system/{DASHBOARD_SERVICE}.service").exists()


def _npm() -> str:
    """Đường dẫn npm.

    safegate-ota chạy dưới systemd với PATH tối giản (/usr/bin:/bin...), nên npm cài
    qua nvm hay ở /usr/local/... thường không có trong PATH. Thứ tự tìm:
    PATH → npm trong ExecStart= của safegate-dashboard.service (install_dashboard.sh
    ghi đường dẫn tuyệt đối vào đó) → ~/.nvm → /usr/local/bin.
    """
    npm = shutil.which("npm")
    if npm:
        return npm
    unit = Path(f"/etc/systemd/system/{DASHBOARD_SERVICE}.service")
    candidates: list[Path] = []
    if unit.exists():
        for line in unit.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("ExecStart="):
                candidates.append(Path(line.split("=", 1)[1].split()[0]))
    candidates += sorted(Path.home().glob(".nvm/versions/node/*/bin/npm"), reverse=True)
    candidates.append(Path("/usr/local/bin/npm"))
    for path in candidates:
        if path.name == "npm" and path.is_file() and os.access(path, os.X_OK):
            return str(path)
    raise RuntimeError("Không tìm thấy npm (chạy bash install_dashboard.sh để cài Node.js)")


def _node_env(npm: str, **extra: str) -> dict:
    """Env để chạy npm: thêm thư mục chứa npm vào PATH (npm gọi `node` qua PATH)."""
    path = os.environ.get("PATH", "/usr/bin:/bin")
    return {**os.environ, "PATH": f"{Path(npm).parent}{os.pathsep}{path}", **extra}


def _restart(service: str) -> None:
    if TEST_MODE:
        log(f"⚡ TEST MODE: bỏ qua sudo systemctl restart {service}")
        return
    run_cmd(["sudo", "systemctl", "restart", service])


def _wait_http(url: str, name: str) -> None:
    for attempt in range(1, HEALTH_RETRIES + 1):
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                if resp.status == 200:
                    log(f"{name}: OK (lần {attempt}/{HEALTH_RETRIES}) ✓")
                    return
                log(f"{name} lần {attempt}: HTTP {resp.status}", "WARN")
        except Exception as exc:
            log(f"{name} lần {attempt}/{HEALTH_RETRIES}: {exc}", "WARN")

        if attempt < HEALTH_RETRIES:
            time.sleep(HEALTH_INTERVAL)

    raise RuntimeError(
        f"{name} không phản hồi sau {HEALTH_RETRIES} lần kiểm tra "
        f"({HEALTH_RETRIES * HEALTH_INTERVAL}s)"
    )


# ─────────────────────────── Các bước cập nhật ────────────────────────────────

def step_backup() -> Path:
    """Sao lưu code hiện tại (không sao lưu data/models/node_modules)."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = BACKUP_DIR / f"backup_{ts}"
    dest.mkdir(parents=True, exist_ok=True)

    try:
        for item in APP_DIR.iterdir():
            if item.name in DATA_EXCLUDE:
                continue
            if _is_special(item):
                log(f"  Bỏ qua file đặc biệt: {item.name}")
                continue
            target = dest / item.name
            if item.is_dir():
                shutil.copytree(item, target, ignore=_backup_ignore)
            else:
                shutil.copy2(item, target)
    except Exception:
        # Không để lại backup dở dang (sẽ bị tính là bản mới nhất khi dọn backup)
        shutil.rmtree(dest, ignore_errors=True)
        raise

    log(f"Sao lưu xong → {dest}")
    return dest


def step_download(tag: str) -> None:
    """Tải code mới từ GitHub qua git."""
    if not (APP_DIR / ".git").exists():
        # Chưa có git repo → clone mới (giữ lại các file data)
        log(f"Chưa có git repo, clone {REPO_URL} ...")
        tmp = APP_DIR.parent / "_safegate_clone_tmp"
        if tmp.exists():
            shutil.rmtree(tmp)
        run_cmd(["git", "clone", "--depth", "1", "--branch", tag, REPO_URL, str(tmp)])

        # Copy code mới vào APP_DIR, bỏ qua data, giữ node_modules
        for item in tmp.iterdir():
            if item.name in DATA_EXCLUDE:
                continue
            _replace(item, APP_DIR / item.name)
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
        # git clean không đụng file bị .gitignore (node_modules, .next) → dashboard vẫn còn
        run_cmd(["git", "clean", "-fd",
                 "--exclude=.lgd-*",
                 "--exclude=users.db",
                 "--exclude=logs/",
                 "--exclude=.venv/",
                 "--exclude=models/",
                 "--exclude=test_images/"], cwd=APP_DIR)


def step_install_deps() -> None:
    """Cài / cập nhật thư viện Python trong .venv."""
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


# Commit mà bản build trong .next/ được tạo ra. Nằm trong .next/ nên được backup và
# rollback cùng bản build: sau rollback, .git vẫn ở commit mới (DATA_EXCLUDE) còn .next
# là bản cũ, nên so với HEAD cũ sẽ tưởng "không đổi" và bỏ qua build nhầm.
BUILD_REV_FILE = DASHBOARD_DIR / ".next" / "SAFEGATE_BUILD_REV"


def _built_rev() -> str | None:
    """Commit của bản build đang có; None nếu chưa build hoặc build trước khi có file này."""
    if not (DASHBOARD_DIR / ".next" / "BUILD_ID").exists() or not BUILD_REV_FILE.exists():
        return None
    return BUILD_REV_FILE.read_text(encoding="utf-8").strip() or None


def step_build_dashboard(old_rev: str | None) -> None:
    """Build lại Web Dashboard (Next.js) nếu bản build hiện tại khác code dashboard/ ở HEAD."""
    global _dashboard_rebuilt
    if not dashboard_installed():
        log(f"Chưa cài {DASHBOARD_SERVICE}.service (bash install_dashboard.sh) → bỏ qua build dashboard")
        return

    built = _built_rev()
    if built and not _changed_since(built, "dashboard"):
        log(f"dashboard/ không đổi so với bản build hiện tại ({built[:7]}) → giữ bản build")
        return
    if not built:
        log("Không rõ bản build hiện tại được tạo từ commit nào → build lại")

    npm = _npm()
    if not (DASHBOARD_DIR / "node_modules").exists() or _changed_since(old_rev, "dashboard/package-lock.json"):
        log("npm ci (package-lock.json thay đổi hoặc chưa có node_modules) ...")
        run_cmd([npm, "ci", "--no-audit", "--no-fund"], cwd=DASHBOARD_DIR, env=_node_env(npm))
    else:
        log("package-lock.json không đổi → giữ node_modules")

    log("npm run build (trên Pi có thể mất vài phút) ...")
    _dashboard_rebuilt = True   # từ đây .next có thể đã bị ghi đè → rollback phải restart dashboard
    env = _node_env(npm, NODE_OPTIONS=f"--max-old-space-size={DASHBOARD_BUILD_MEMORY_MB}")
    run_cmd([npm, "run", "build"], cwd=DASHBOARD_DIR, env=env)
    rev = _git_rev()
    if rev:
        BUILD_REV_FILE.write_text(rev + "\n", encoding="utf-8")


def step_restart_service() -> None:
    """Khởi động lại systemd service (app chính, và dashboard nếu vừa build)."""
    _restart(SERVICE_NAME)
    if _dashboard_rebuilt:
        _restart(DASHBOARD_SERVICE)
    if TEST_MODE:
        log("⚡ TEST MODE: giả lập 2s khởi động ...")
        time.sleep(2)
        return
    log("Đã gửi restart, chờ 3 giây service khởi động ...")
    time.sleep(3)


def step_health_check() -> None:
    """Kiểm tra app (và dashboard nếu vừa build) phản hồi HTTP."""
    _wait_http(HEALTH_URL, "App SafeGate")
    if _dashboard_rebuilt:
        _wait_http(DASHBOARD_HEALTH_URL, "Dashboard")


def step_cleanup_old_backups(keep: int = 3) -> None:
    """Giữ tối đa <keep> bản backup gần nhất."""
    if not BACKUP_DIR.exists():
        return
    backups = sorted(BACKUP_DIR.glob("backup_*"), key=lambda p: p.stat().st_mtime)
    for old in backups[:-keep]:
        shutil.rmtree(old)
        log(f"Đã xóa backup cũ: {old.name}")


# ─────────────────────────── Rollback ─────────────────────────────────────────

def do_rollback(backup_path: Path | None, health_check: bool = False) -> bool:
    """Khôi phục code từ backup và restart các service. Trả về True nếu thành công."""
    if backup_path is None or not backup_path.exists():
        log("Không tìm thấy backup để rollback!", "ERROR")
        return False

    log(f"Rollback từ {backup_path.name} ...", "WARN")
    lock = DASHBOARD_DIR / "package-lock.json"
    lock_before = lock.read_bytes() if lock.exists() else None

    for item in backup_path.iterdir():
        if item.name in DATA_EXCLUDE:
            continue
        _replace(item, APP_DIR / item.name)
        log(f"  Khôi phục: {item.name}")

    ok = True
    use_dashboard = dashboard_installed()
    if use_dashboard and (lock.read_bytes() if lock.exists() else None) != lock_before:
        # node_modules không nằm trong backup → cài lại theo package-lock cũ
        try:
            log("package-lock.json khác bản đang cài → npm ci ...", "WARN")
            npm = _npm()
            run_cmd([npm, "ci", "--no-audit", "--no-fund"], cwd=DASHBOARD_DIR, env=_node_env(npm))
        except Exception as exc:
            log(f"Lỗi npm ci sau rollback: {exc}", "ERROR")
            ok = False

    services = [SERVICE_NAME] + ([DASHBOARD_SERVICE] if use_dashboard else [])
    for service in services:
        try:
            _restart(service)
            log(f"Service {service} đã restart sau rollback", "WARN")
        except Exception as exc:
            log(f"Lỗi restart {service} sau rollback: {exc}", "ERROR")
            ok = False

    if health_check and not TEST_MODE:
        time.sleep(3)
        checks = [(HEALTH_URL, "App SafeGate")] + ([(DASHBOARD_HEALTH_URL, "Dashboard")] if use_dashboard else [])
        for url, name in checks:
            try:
                _wait_http(url, name)
            except Exception as exc:
                log(f"⚠️  {exc}", "WARN")
                ok = False

    log("Rollback hoàn tất ✓" if ok else "Rollback xong nhưng có lỗi, xem log phía trên", "WARN")
    return ok


# ─────────────────────────── Main ─────────────────────────────────────────────

def update(tag: str) -> None:
    backup_path: Path | None = None
    try:
        log(f"{'=' * 50}")
        log(f"Bắt đầu cập nhật SafeGate → {tag}")
        log(f"APP_DIR : {APP_DIR}")
        log(f"BACKUP  : {BACKUP_DIR}")
        log(f"{'=' * 50}")

        old_rev = _git_rev()

        step(1, "Sao lưu code hiện tại ...")
        backup_path = step_backup()

        step(2, "Tải code mới từ GitHub ...")
        step_download(tag)

        step(3, "Cài / cập nhật thư viện Python ...")
        step_install_deps()

        step(4, "Build Web Dashboard ...")
        step_build_dashboard(old_rev)

        step(5, "Khởi động lại service ...")
        step_restart_service()

        step(6, "Kiểm tra hoạt động ...")
        step_health_check()

        step(7, "Dọn dẹp backup cũ ...")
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


def main() -> None:
    if len(sys.argv) >= 3 and sys.argv[1] == "--rollback":
        ok = do_rollback(Path(sys.argv[2]), health_check=True)
        sys.exit(0 if ok else 1)
    if len(sys.argv) < 2:
        print("Usage: ota_agent.py <tag-or-branch> | --rollback <backup_dir>", file=sys.stderr)
        sys.exit(1)
    update(sys.argv[1])


if __name__ == "__main__":
    main()
