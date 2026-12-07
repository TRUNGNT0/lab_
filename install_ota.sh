#!/usr/bin/env bash
# install_ota.sh – Cài OTA Admin Server cho SafeGate trên Raspberry Pi
# Chạy từ thư mục gốc dự án: bash install_ota.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OTA_DIR="$APP_DIR/ota"
VENV="$APP_DIR/.venv"

echo "=============================================="
echo "  SafeGate OTA – Cài đặt"
echo "  APP_DIR : $APP_DIR"
echo "  OTA_DIR : $OTA_DIR"
echo "=============================================="

# ── 1. Cài git nếu chưa có ────────────────────────────────────────────────────
if ! command -v git &>/dev/null; then
  echo "[1/5] Cài git..."
  sudo apt-get update -qq
  sudo apt-get install -y git
else
  echo "[1/5] git đã có: $(git --version)"
fi

# ── 2. Khởi tạo git repo nếu chưa có ─────────────────────────────────────────
if [ ! -d "$APP_DIR/.git" ]; then
  echo "[2/5] Khởi tạo git repo tại $APP_DIR..."
  cd "$APP_DIR"
  git init
  # Lấy REPO_URL từ ota_config.py
  REPO_URL=$(python3 -c "import sys; sys.path.insert(0,'$OTA_DIR'); from ota_config import REPO_URL; print(REPO_URL)" 2>/dev/null || true)
  if [ -n "$REPO_URL" ] && [ "$REPO_URL" != "https://github.com/YourGitHubUsername/raspberrypi_labs_final.git" ]; then
    git remote add origin "$REPO_URL"
    echo "    remote origin → $REPO_URL"
  else
    echo "    ⚠  Nhớ cập nhật REPO_OWNER trong ota/ota_config.py rồi chạy:"
    echo "       git remote add origin <repo-url>"
  fi
else
  echo "[2/5] git repo đã có: $(git -C "$APP_DIR" remote get-url origin 2>/dev/null || echo 'no remote')"
fi

# ── 3. Cài Flask vào .venv ────────────────────────────────────────────────────
echo "[3/5] Cài Flask vào .venv..."
if [ ! -f "$VENV/bin/pip" ]; then
  echo "    .venv chưa tồn tại, tạo mới..."
  python3 -m venv "$VENV" --system-site-packages
fi
"$VENV/bin/pip" install --quiet --upgrade flask
echo "    Flask đã cài: $("$VENV/bin/pip" show flask | grep Version)"

# ── 4. Quyền sudo cho systemctl (không cần password) ─────────────────────────
echo "[4/5] Cài quyền sudo cho systemctl restart safegate / safegate-dashboard..."
RUN_USER="$(whoami)"
SYSTEMCTL="$(command -v systemctl)"
SUDOERS_FILE="/etc/sudoers.d/safegate-ota"
SUDO_CMDS=""
for SVC in safegate safegate-dashboard; do
  for ACTION in restart stop start; do
    SUDO_CMDS="${SUDO_CMDS:+$SUDO_CMDS, }$SYSTEMCTL $ACTION $SVC"
  done
done
SUDOERS_CONTENT="$RUN_USER ALL=(ALL) NOPASSWD: $SUDO_CMDS"

if [ "$(sudo cat "$SUDOERS_FILE" 2>/dev/null)" = "$SUDOERS_CONTENT" ]; then
  echo "    sudoers đã được cài."
else
  TMP_SUDOERS="$(mktemp)"
  echo "$SUDOERS_CONTENT" > "$TMP_SUDOERS"
  # Kiểm tra cú pháp trước khi cài: file sudoers lỗi có thể khóa luôn sudo
  sudo visudo -cf "$TMP_SUDOERS" >/dev/null
  sudo install -m 440 -o root -g root "$TMP_SUDOERS" "$SUDOERS_FILE"
  rm -f "$TMP_SUDOERS"
  echo "    Đã tạo $SUDOERS_FILE (user: $RUN_USER)"
fi

# ── 5. Cài systemd services ───────────────────────────────────────────────────
echo "[5/5] Cài systemd services..."

# Cập nhật đường dẫn trong service files theo APP_DIR thực tế
for SVC in safegate safegate-ota; do
  SRC="$APP_DIR/$SVC.service"
  DEST="/etc/systemd/system/$SVC.service"
  if [ -f "$SRC" ]; then
    # Thay /home/pi/raspberrypi_labs_final và User=pi theo máy thực tế
    sed -e "s|/home/pi/raspberrypi_labs_final|$APP_DIR|g" \
        -e "s|^User=.*|User=$RUN_USER|" "$SRC" | sudo tee "$DEST" > /dev/null
    echo "    Đã cài $DEST"
  else
    echo "    ⚠  Không tìm thấy $SRC, bỏ qua"
  fi
done

sudo systemctl daemon-reload

# Enable safegate-ota (không auto-start safegate để không xung đột nếu đang chạy thủ công)
sudo systemctl enable safegate-ota
sudo systemctl start safegate-ota

echo ""
echo "=============================================="
echo "  ✅ Cài đặt hoàn tất!"
echo ""
echo "  OTA Admin : http://$(hostname -I | awk '{print $1}'):8888"
echo "  Password  : safegate-ota  (xem/đổi trong safegate-ota.service)"
echo ""
echo "  Để bật SafeGate chạy tự động lúc khởi động:"
echo "    sudo systemctl enable --now safegate"
echo ""
echo "  Xem log OTA:"
echo "    sudo journalctl -fu safegate-ota"
echo "=============================================="
