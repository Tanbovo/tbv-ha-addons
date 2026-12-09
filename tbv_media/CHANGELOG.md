## 2.0.9
- Sửa lỗi đọc nhầm ảnh bìa (MJPEG/600p/800p) của file WAV/MP3 trong ffprobe; hiển thị đúng thông số âm thanh gốc cho NAS, YouTube và Radio.
- Thu gọn các mục 1, 2, 3, 4 trong tab Cài đặt thành dạng xổ xuống (Accordion); hiện trạng thái & đồng hồ đếm ngược thời gian còn lại cho Hẹn giờ tắt nhạc.
- Hỗ trợ bấm ❤️ Yêu thích cho cả bài hát và phim trong Kho NAS.
- Thêm nút chuyển đổi hiển thị Danh sách / Lưới ngay trong tab ❤️ Yêu thích.

## 2.0.8
- Tự động đồng bộ chế độ nền Sáng / Tối / Theo máy cùng TBV Smart (`tbv_theme`), kèm nút chuyển nhanh trong tab Cài đặt.

## 2.0.7
- Hiển thị thông số chất lượng nhạc/video chi tiết (bit depth, kHz, bitrate, codec, độ phân giải) qua ffprobe.
- Gọn hóa Player Card: gộp nút Play/Pause thành 1 nút đỏ duy nhất cùng hàng Volume.
- Nâng cấp tab Kho NAS: dropdown chọn nguồn + thanh tìm kiếm toàn bộ kho (hỗ trợ không dấu), bỏ nút thừa.

# Changelog — TBV Media

## 2.0.6
- Hợp nhất **TBV Music** và **TBV Media** thành 1 ứng dụng chuẩn duy nhất (chạy được cả HA Add-on lẫn Server độc lập LXC/TBV Smart).
- Hỗ trợ thêm/xóa **nhiều nguồn NAS cùng lúc** (cả thư mục cục bộ lẫn NAS SMB), phát cả nhạc lossless lẫn phim/video.
- Hỗ trợ kết nối **Home Assistant (URL + Long-Lived Access Token)** khi chạy độc lập ngoài HA để điều khiển loa & chiếu video lên Tivi.
- Tích hợp phân quyền đa người dùng qua Nginx `auth_request` (cách ly tuyệt đối loa nhà với tài khoản khách).
