# SafeGate OTA – Hướng dẫn nạp & chạy trên Raspberry Pi

## 1. Tổng quan (Không ảnh hưởng app chính)

Hệ thống OTA chạy **hoàn toàn độc lập** với ứng dụng SafeGate chính:

| Thành phần | Service | Port | Vai trò |
|---|---|---|---|
| App chính (`main.py`) | `safegate.service` | `8080` | Nhận diện khuôn mặt, PPE, điều khiển cửa/LED/LCD |
| Web Admin OTA (`ota/ota_server.py`) | `safegate-ota.service` | `8888` | Giao diện web để xem version, cập nhật code/thư viện & rollback |
| Web Dashboard (`dashboard/`, tùy chọn) | `safegate-dashboard.service` | `3000` | Giao diện giám sát Next.js (cài bằng `bash install_dashboard.sh`) |

- Bình thường, OTA server chỉ mở thêm port `8888` ở chế độ chờ, **không can thiệp** vào camera, GPIO, database hay hiệu năng của app chính.
- Chỉ khi bạn bấm **Cập nhật** (hoặc **Rollback**) trên web `:8888`, `ota_agent.py` mới backup code cũ, kéo code mới từ GitHub, cập nhật thư viện Python, build lại dashboard (nếu đã cài và có thay đổi) và restart các service.
- Các dữ liệu quan trọng luôn được giữ nguyên, không bao giờ bị ghi đè: `users.db`, `logs/`, `models/`, `test_images/`, `.venv/`, `.git/`. `dashboard/node_modules/` không được backup, và được giữ nguyên khi khôi phục (cài lại bằng `npm ci` nếu `package-lock.json` khác).

---

## 2. Test trước trên Laptop (Windows / Mac / Linux)

Script `ota/test_local.py` tự động bật `OTA_TEST_MODE=1` (bỏ qua `systemctl` và không cài `lgpio` trên Windows), tắt mật khẩu và dựng Fake SafeGate ở port `8080` để giả lập health check.

1. Đảm bảo đã cài Flask:
   ```bash
   pip install flask
   ```
2. Commit các thay đổi đang làm dở (vì bấm **Cập nhật** sẽ chạy `git reset --hard <tag>`).
3. Chạy server test từ thư mục gốc dự án:
   ```bash
   python ota/test_local.py
   ```
4. Mở trình duyệt vào `http://localhost:8888` để thử cập nhật sang tag có sẵn (ví dụ `v0.2.0`, `v0.3.0`) hoặc rollback.

---

## 3. Nạp code & cài đặt lần đầu trên Raspberry Pi

### Bước 1: Đưa code lên GitHub (trên laptop)
Đẩy toàn bộ code mới nhất lên repo `https://github.com/TRUNGNT0/lab_` và gắn tag phiên bản đầu tiên:
```bash
git add .
git commit -m "feat: add OTA firmware update"
git push origin main
git tag v0.4.0
git push origin v0.4.0
```
*(Khuyên dùng)* Vào mục **Releases** trên GitHub tạo một Release từ tag `v0.4.0` để dropdown trên web OTA tự hiển thị danh sách phiên bản.

### Bước 2: Nạp code lên Raspberry Pi (nên dùng `git clone`)
SSH vào Raspberry Pi và clone repo về:
```bash
git clone https://github.com/TRUNGNT0/lab_.git ~/raspberrypi_labs_final
cd ~/raspberrypi_labs_final
```
*(Nếu có dữ liệu riêng như `models/`, `users.db`, `logs/` thì copy vào thư mục này sau khi clone.)*

> [!NOTE]
> Nếu bạn lỡ copy code tay (không có thư mục `.git`) lên Pi, hãy chạy đồng bộ 1 lần trước khi dùng OTA:
> ```bash
> cd ~/raspberrypi_labs_final
> git init
> git remote add origin https://github.com/TRUNGNT0/lab_.git
> git fetch --tags origin
> git reset --hard v0.4.0
> ```

### Bước 3: Username
`install_ota.sh` và `install_dashboard.sh` tự lấy user đang chạy script (`whoami`) để điền vào `User=` của các service và quyền sudo, nên **không cần sửa tay**. Chỉ cần chạy 2 script bằng user sẽ chạy SafeGate (không chạy bằng `sudo bash ...`).

### Bước 4: Cài đặt môi trường & dịch vụ OTA
Chạy lần lượt từ thư mục gốc `~/raspberrypi_labs_final`:
```bash
# 1. Cài thư viện cho app chính (nếu chưa cài)
bash install_pi.sh

# 2. Cài Flask, quyền sudo cho systemctl và cài 2 systemd service
bash install_ota.sh

# 3. Bật app chính chạy nền qua systemd (để OTA restart & health check được)
sudo systemctl enable --now safegate

# 4. (Tùy chọn) Cài Node.js, build và chạy Web Dashboard ở port 3000
bash install_dashboard.sh
```
Từ lúc cài dashboard, mỗi lần cập nhật OTA sẽ tự build lại dashboard khi code trong `dashboard/` thay đổi.

### Bước 5: Đổi mật khẩu Admin OTA (khuyến nghị)
Mật khẩu mặc định là `safegate-ota` (cấu hình trong `/etc/systemd/system/safegate-ota.service`). Để đổi:
```bash
sudo nano /etc/systemd/system/safegate-ota.service
# Sửa dòng: Environment=OTA_PASSWORD=mat-khau-moi-cua-ban
sudo systemctl daemon-reload
sudo systemctl restart safegate-ota
```

---

## 4. Quy trình cập nhật OTA hàng ngày

1. **Trên laptop:** Sửa code → commit → push lên GitHub → tạo tag mới (ví dụ `v0.5.0`):
   ```bash
   git add .
   git commit -m "fix: update logic"
   git push origin main
   git tag v0.5.0
   git push origin v0.5.0
   ```
   *(Có thể tạo thêm GitHub Release cho tag `v0.5.0` để hiện trong dropdown.)*
2. **Trên trình duyệt** (cùng mạng LAN với Pi): Truy cập `http://<IP-của-Pi>:8888` và đăng nhập.
3. Chọn phiên bản trong dropdown (hoặc nhập tay tag `v0.5.0`) → bấm **Cập nhật**.
4. Theo dõi log 7 bước realtime:
   - `[1/7]` Backup code cũ sang `~/safegate_backups/` (bỏ qua `node_modules` và `.next/cache`)
   - `[2/7]` `git fetch` & checkout tag mới
   - `[3/7]` `pip install --upgrade` cho `requirements.txt` & `requirements-ppe.txt`
   - `[4/7]` Build dashboard: chỉ chạy khi đã cài `safegate-dashboard.service` **và** `dashboard/` khác bản đang chạy. `npm ci` chỉ chạy khi `package-lock.json` đổi, sau đó `npm run build`
   - `[5/7]` `sudo systemctl restart safegate` (và `safegate-dashboard` nếu vừa build)
   - `[6/7]` Health check `http://localhost:8080/api/status`, và `http://localhost:3000/` nếu vừa build dashboard (tối đa 10 lần × 3s mỗi cái)
   - `[7/7]` Dọn backup cũ (giữ 3 bản gần nhất)
   - Nếu bước 2–6 gặp lỗi, hệ thống **tự động rollback** về bản backup trước đó và restart lại `safegate` (và `safegate-dashboard`).
   - Build Next.js trên Pi mất vài phút và tốn RAM; Pi có ≤ 1 GB RAM nên bật thêm swap trước khi cập nhật dashboard.

---

## 5. Lệnh kiểm tra & xem log trên Raspberry Pi

```bash
# Kiểm tra trạng thái 2 service
sudo systemctl status safegate
sudo systemctl status safegate-ota

# Xem log realtime
sudo journalctl -fu safegate-ota
sudo journalctl -fu safegate

# Xem IP của Pi để mở web :8888
hostname -I
```
