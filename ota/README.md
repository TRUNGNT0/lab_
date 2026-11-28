# SafeGate OTA – Hướng dẫn nạp & chạy trên Raspberry Pi

## 1. Tổng quan (Không ảnh hưởng app chính)

Hệ thống OTA chạy **hoàn toàn độc lập** với ứng dụng SafeGate chính:

| Thành phần | Service | Port | Vai trò |
|---|---|---|---|
| App chính (`main.py`) | `safegate.service` | `8080` | Nhận diện khuôn mặt, PPE, điều khiển cửa/LED/LCD |
| Web Admin OTA (`ota/ota_server.py`) | `safegate-ota.service` | `8888` | Giao diện web để xem version, cập nhật code/thư viện & rollback |

- Bình thường, OTA server chỉ mở thêm port `8888` ở chế độ chờ, **không can thiệp** vào camera, GPIO, database hay hiệu năng của app chính.
- Chỉ khi bạn bấm **Cập nhật** (hoặc **Rollback**) trên web `:8888`, `ota_agent.py` mới backup code cũ, kéo code mới từ GitHub, cập nhật thư viện Python và restart `safegate.service`.
- Các dữ liệu quan trọng luôn được giữ nguyên, không bao giờ bị ghi đè: `users.db`, `logs/`, `models/`, `test_images/`, `.venv/`, `.git/`.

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

### Bước 3: Kiểm tra username (nếu không phải user `pi`)
Mặc định `safegate.service`, `safegate-ota.service` và `install_ota.sh` dùng user `pi`. Nếu trên Pi bạn dùng username khác (ví dụ `admin`), hãy đổi `pi` thành username của bạn trong:
- `safegate.service` (`User=...`)
- `safegate-ota.service` (`User=...`)
- `install_ota.sh` (dòng `SUDOERS_CONTENT=...`)

### Bước 4: Cài đặt môi trường & dịch vụ OTA
Chạy lần lượt từ thư mục gốc `~/raspberrypi_labs_final`:
```bash
# 1. Cài thư viện cho app chính (nếu chưa cài)
bash install_pi.sh

# 2. Cài Flask, quyền sudo cho systemctl và cài 2 systemd service
bash install_ota.sh

# 3. Bật app chính chạy nền qua systemd (để OTA restart & health check được)
sudo systemctl enable --now safegate
```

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
4. Theo dõi log 6 bước realtime:
   - `[1/6]` Backup code cũ sang `~/safegate_backups/`
   - `[2/6]` `git fetch` & checkout tag mới
   - `[3/6]` `pip install --upgrade` cho `requirements.txt` & `requirements-ppe.txt`
   - `[4/6]` `sudo systemctl restart safegate`
   - `[5/6]` Health check `http://localhost:8080/api/status` (tối đa 10 lần × 3s)
   - `[6/6]` Dọn backup cũ (giữ 3 bản gần nhất)
   - Nếu bước 2–5 gặp lỗi, hệ thống **tự động rollback** về bản backup trước đó và restart lại `safegate`.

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
