# TBV Smart — Home Assistant Add-ons

Kho lưu trữ Add-on chính thức của **TBV Smart** dành cho Home Assistant.

## Cách cài đặt trên Home Assistant
1. Mở **Home Assistant → Cài đặt → Ứng dụng (Add-ons) → Cửa hàng ứng dụng**.
2. Bấm dấu **3 chấm (`⋮`)** góc trên bên phải → **Kho lưu trữ (Repositories)**.
3. Dán đường dẫn `https://github.com/Tanbovo/tbv-ha-addons` và bấm **Thêm**.
4. Tải lại trang và cài đặt Add-on bạn cần.

## Danh sách Add-on
1. **TBV Media (`v2.6.0`)** *(thay thế hoàn toàn TBV Music)*: Trung tâm giải trí hợp nhất — YouTube không quảng cáo (hỗ trợ iPhone/Android/PC/Tivi Sony), gắn **nhiều nguồn NAS (SMB & thư mục cục bộ)** phát **nhạc Lossless nguyên bản** (tự giải mã Lossless 2 kênh cho file đa kênh DTS 5.1/6.1 mà không đụng file gốc) lẫn phim, tua bài chính xác (`-10s`/`+10s` & thanh kéo), **Bộ chỉnh âm thanh chuyên nghiệp Equalizer 10 dải + Preamp + True Bypass**, Radio VOV, quản lý ẩn/hiện loa & Tivi.
2. **TBV Drive Sync (`v2.2.3`)**: Công cụ tải và đồng bộ nhạc Lossless, phim, dữ liệu từ **Google Drive chạy ngầm 24/7** — hỗ trợ **hàng đợi nhiều link**, 5 bộ lọc file an toàn, hướng dẫn gắn Google Drive trực quan ngay trên giao diện, và đa kho lưu trữ (**`/media` của HA** tương thích ngay với TBV Media, **`/share`**, **NAS SMB mạng LAN**, hoặc **Copy sang Google Drive riêng**).
3. **TBV NVR AI (`v3.0.2`)**: Đầu ghi Camera NVR chuyên nghiệp chạy độc lập trên Home Assistant (tích hợp sẵn `go2rtc` + `ffmpeg` + Intel VAAPI), ghi hình 24/7 (lưu `/media`, NAS SMB hoặc Google Drive), cùng động cơ **AI v3.0** nhận diện Người/Xe/Thú, vẽ **Vùng báo động (Zone/ROI)**, **Nhận diện Khuôn mặt Người nhà / Người lạ** với bảng quản lý ảnh trực tiếp, **Cảnh báo Lảng vảng (Loitering)** và gửi ảnh cảnh báo Telegram.
