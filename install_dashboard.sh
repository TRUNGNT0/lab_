#!/usr/bin/env bash
# install_dashboard.sh – Build Web Dashboard (Next.js) và cài systemd service
# để dashboard tự chạy khi Raspberry Pi khởi động.
#
# Chạy từ thư mục gốc dự án:   bash install_dashboard.sh
# Chạy lại sau mỗi lần sửa code trong dashboard/ để build lại.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DASH_DIR="$APP_DIR/dashboard"
SERVICE="safegate-dashboard"
RUN_USER="$(whoami)"
NODE_MAJOR_WANTED=22   # Next.js 16 cần Node >= 20.9

echo "=============================================="
echo "  SafeGate Dashboard – Cài đặt"
echo "  APP_DIR : $APP_DIR"
echo "  USER    : $RUN_USER"
echo "=============================================="

# ── 1. Node.js >= 20.9 ────────────────────────────────────────────────────────
node_ok() {
  command -v node >/dev/null 2>&1 &&
    node -e 'const [a,b]=process.versions.node.split(".").map(Number);process.exit(a>20||(a===20&&b>=9)?0:1)'
}
if node_ok; then
  echo "[1/4] Node.js đã có: $(node -v)"
else
  echo "[1/4] Cài Node.js $NODE_MAJOR_WANTED (NodeSource)..."
  sudo apt-get update -qq
  sudo apt-get install -y curl ca-certificates
  curl -fsSL "https://deb.nodesource.com/setup_${NODE_MAJOR_WANTED}.x" | sudo -E bash -
  sudo apt-get install -y nodejs
  node_ok || { echo "❌ Node.js vẫn < 20.9 ($(node -v 2>/dev/null || echo 'none'))"; exit 1; }
  echo "    Node.js: $(node -v)"
fi
NPM_BIN="$(command -v npm)"

# ── 2. Cài thư viện ───────────────────────────────────────────────────────────
echo "[2/4] npm ci (lần đầu có thể mất vài phút)..."
cd "$DASH_DIR"
npm ci --no-audit --no-fund

# ── 3. Build bản production ──────────────────────────────────────────────────
# Build trên Pi khá nặng: giới hạn heap để tránh bị kill trên Pi ít RAM.
echo "[3/4] npm run build..."
NODE_OPTIONS="--max-old-space-size=1024" npm run build

# ── 4. Cài systemd service ───────────────────────────────────────────────────
echo "[4/4] Cài /etc/systemd/system/$SERVICE.service..."
sed -e "s|/home/pi/raspberrypi_labs_final|$APP_DIR|g" \
    -e "s|^User=.*|User=$RUN_USER|" \
    -e "s|^ExecStart=/usr/bin/npm|ExecStart=$NPM_BIN|" \
    -e "s|^Environment=PATH=|Environment=PATH=$(dirname "$NPM_BIN"):|" \
    "$APP_DIR/$SERVICE.service" | sudo tee "/etc/systemd/system/$SERVICE.service" >/dev/null

sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE"
sudo systemctl restart "$SERVICE"

IP="$(hostname -I | awk '{print $1}')"
echo ""
echo "=============================================="
echo "  ✅ Dashboard đang chạy: http://$IP:3000"
echo "     (cần main.py chạy để có dữ liệu ở :8080)"
echo ""
echo "  Trạng thái : sudo systemctl status $SERVICE"
echo "  Xem log    : sudo journalctl -fu $SERVICE"
echo "  Sửa code dashboard xong → chạy lại: bash install_dashboard.sh"
echo "=============================================="
