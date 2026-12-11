# TBV Drive Sync v2.0.0 — Hướng dẫn sử dụng

**TBV Drive Sync** là ứng dụng tải và đồng bộ dữ liệu từ **Google Drive chạy ngầm 24/7** ngay trong Home Assistant (hỗ trợ đóng trình duyệt/tắt điện thoại vẫn tiếp tục tải).

## Tính năng chính
- **Hàng đợi nhiều link (Multi-Link Queue):** Dán cùng lúc nhiều link thư mục hoặc file Google Drive (mỗi link 1 dòng), đang tải vẫn dán thêm link mới vào hàng chờ với đích lưu và bộ lọc riêng biệt.
- **Đa đích lưu trữ (Đa phương tiện cấu hình):**
  - **Thư mục Media của HA (`/media`):** Tải nhạc/phim về đây là **TBV Media** nhận và phát ngay lập tức (hỗ trợ luôn các ổ NAS đã gắn qua *Cài đặt → Hệ thống → Lưu trữ* của Home Assistant).
  - **Thư mục Share của HA (`/share`):** Chia sẻ dữ liệu chung cho các Add-on khác.
  - **Thêm NAS SMB mạng LAN trực tiếp:** Khai báo IP NAS, Share, tài khoản/mật khẩu ngay trong giao diện để tải thẳng từ Google Drive sang NAS mà không cần mount thủ công.
  - **Copy sang Google Drive của bạn:** Copy server-side tốc độ cao (tối đa 750 GB/ngày, không tốn băng thông mạng nhà).
- **5 Bộ lọc thông minh:** Chỉ nhạc Lossless/MP3, Chỉ Phim & Phụ đề, Media An toàn (tự chặn virus), Chặn file chạy (`.exe`, `.bat`...), hoặc Tải tất cả.

## Hướng dẫn gắn Google Drive (chỉ làm 1 lần)
1. Mở **TBV Drive Sync** ở thanh bên Home Assistant → bấm nút **⚙️ Cài đặt Drive & NAS**.
2. Trên máy tính Windows/Mac, tải [rclone](https://rclone.org/downloads/) và chạy lệnh:
   ```
   rclone authorize "drive"
   ```
   Đăng nhập tài khoản Google của bạn trên trình duyệt vừa mở.
3. Copy đoạn mã JSON `{ "access_token": ... }` (hoặc copy toàn bộ nội dung file `rclone.conf` nếu bạn đã từng cài rclone) dán vào ô **Gắn Google Drive** rồi bấm **💾 Lưu & Kiểm tra kết nối**.

> **Lưu ý về dung lượng:** Nếu máy chủ Home Assistant của bạn dùng thẻ nhớ hoặc ổ cứng nhỏ (32–64 GB), hãy gắn thêm ổ NAS mạng (trong *Cài đặt → Hệ thống → Lưu trữ* của HA hoặc thêm trực tiếp **NAS SMB** trong mục Cài đặt của TBV Drive Sync) trước khi tải kho nhạc/phim lớn.
