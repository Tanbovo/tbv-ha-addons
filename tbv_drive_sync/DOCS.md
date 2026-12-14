# TBV Drive Sync (`v2.2.2`)

Công cụ tải & đồng bộ nhạc Lossless, phim, dữ liệu từ **Google Drive, MediaFire, Link trực tiếp, MEGA, OneDrive, Dropbox** và **Telegram (4 luồng Turbo)** chạy ngầm 24/7 trên Home Assistant.

## 1. Gắn Google Drive (chỉ làm 1 lần)
1. Tải `rclone` trên máy tính (`rclone.org/downloads`), mở CMD/PowerShell gõ: `rclone authorize "drive"`.
2. Đăng nhập Google, copy đoạn JSON `{"access_token":...}` dán vào **Tab ⚙️ Cài đặt → Mục 1** trên giao diện web.

## 2. Kết nối Telegram Music Sync (lấy API ID & API Hash)
1. Truy cập `https://my.telegram.org`, nhập SĐT Telegram (VD: `+84912345678`) và nhập mã xác nhận gửi về **tin nhắn Telegram**.
2. Chọn **API development tools**, điền tên bất kỳ (VD: `TBV Sync` / `tbvsync`, chọn `Other`) rồi bấm **Create application**.
3. Copy **App api_id** và **App api_hash** dán vào **Tab ⚙️ Cài đặt → Mục 3**, bấm **Gửi mã OTP**, nhập OTP (và mật khẩu 2FA nếu có).
4. Từ đó, chỉ cần Forward file nhạc (`.flac`, `.wav`, `.mp3`, `.dsf`...) vào **Saved Messages** trên Telegram là tự động tải về `/media/NHAC/Telegram` (hoặc NAS SMB) và tự xếp theo `Artist - Album`.
