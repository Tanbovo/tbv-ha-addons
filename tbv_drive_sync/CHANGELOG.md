# Changelog — TBV Drive Sync

## 2.2.3
- **Bảo mật:** Bổ sung chống SSRF cho link HTTP/MediaFire (chặn IP nội bộ qua redirect), whitelist định dạng `rclone.conf`, chặn tiêm cờ CLI ở `rclone obscure` & tên remote, siết kiểm tra đường dẫn thư mục cục bộ (`/media`, `/share`) và ghi cấu hình atomic quyền `0600`.
- **Ổn định tiến trình:** Đưa thư mục đệm `tg_stage` (khi đích là SMB) ra `/media/.tbv_drive_sync_tmp/tg_stage` → `/share/.tbv_drive_sync_tmp/tg_stage` → `/tmp/tg_stage` (tránh phình `/data` backup HA), tự dọn file tạm khi lỗi, đẩy `ffprobe` sang thread riêng, đặt timeout `rclone moveto` và `daemon_threads = True`.
- **Giao diện Mobile & Light Mode:** Bổ sung `viewport-fit=cover` + safe-area, tối ưu thanh 3 Tab cho màn hình nhỏ, sửa độ tương phản Light Mode, tạm dừng polling khi ẩn tab/iframe và chống bấm đúp khi gửi tác vụ.

## 2.2.2
- Bổ sung hướng dẫn chi tiết từng bước lấy `API ID` & `API Hash` từ `my.telegram.org` ngay trong Tab Cài đặt và tài liệu `DOCS.md`.

## 2.2.1
- Giao diện **3 Tab gọn đẹp** (`Tải Drive / Link`, `Telegram`, `Cài đặt`) tối ưu cho điện thoại.
- Tích hợp trọn bộ **Telegram Music Sync (4 luồng Turbo)** trực tiếp vào giao diện web (đăng nhập OTP/2FA, tự tách thư mục `Artist - Album`).
- Sửa lỗi nhận nhầm `/data` và `/media` khi chạy độc lập trên Linux/LXC.

## 2.1.0

- **Hỗ trợ đa nguồn Cloud & Link trực tiếp**: Ngoài Google Drive, giờ hỗ trợ thêm **MediaFire** (tự bóc link tải trực tiếp, không cần tài khoản), **Direct HTTP/HTTPS URL**, và gắn trực tiếp **MEGA.nz** (Email + Mật khẩu ngay trên web), **OneDrive**, **Dropbox** qua `rclone`.

## 2.0.1

- **Tự động giữ tên thư mục gốc Google Drive**: Khi dán link thư mục Google Drive (1 link hoặc nhiều link trong hàng đợi), tự động lấy đúng tên thư mục gốc qua Google Drive API và tạo thư mục con tương ứng trên NAS/HA hoặc Google Drive đích (có nút tick bật/tắt ngay trên giao diện).
- Hiển thị rõ **Tên thư mục gốc** ngay khi bấm **Xem bên trong**.

## 2.0.0
- Phiên bản chính thức cho **Home Assistant Add-on** (hỗ trợ **Ingress** mở trực tiếp trong sidebar HA, lưu cấu hình bền vững trong `/data`).
- **Đa kho lưu trữ:** Hỗ trợ sẵn `/media` (tương thích trực tiếp **TBV Media** & HA Network Storage), `/share`, và thêm nhiều **NAS SMB mạng LAN** ngay trên giao diện không cần mount Linux.
- **Cài đặt Google Drive trực quan:** Hỗ trợ dán nhanh Token JSON từ `rclone authorize "drive"` hoặc dán nguyên file `rclone.conf`, kèm hướng dẫn tiếng Việt từng bước và nút ngắt kết nối.
- **Hàng đợi nhiều link (Queue):** Hỗ trợ dán nhiều link 1 lần, thêm link trong lúc đang tải, 5 bộ lọc file an toàn, xem dung lượng trực tiếp và giao diện Sáng/Tối.
