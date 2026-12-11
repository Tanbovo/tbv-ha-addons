## 2.1.1
- **Nhạc Lossless nguyên bản 100% (không nén sang MP3)**: Các file `.wav`, `.flac`, `.m4a`, `.mp3` 2 kênh chuẩn được phát trực tiếp bit-perfect qua HTTP 206 Range (0% CPU, giữ nguyên chất lượng gốc).
- **Giải mã Lossless tự động cho DTS 5.1/6.1 & đa kênh**: Chỉ khi gặp file DTS 5.1/6.1 hoặc định dạng lạ (`.ape`, `.dsf`...) mới tự động giải mã 1 lần sang **WAV/FLAC Lossless 2 kênh** trong bộ nhớ đệm tạm (`/tmp/tbv_media_cache/`, tự dọn giữ tối đa 6 bài), không đụng vào file gốc trên NAS.
- **Sửa lỗi tua bài bị nhảy về 0:00**: Dùng route đuôi thật (`/stream/nas.wav`, `/stream/nas.flac`, `/stream/nas.m4a`) giúp MPD & điện thoại tua chính xác tuyệt đối, kết hợp khóa chống giật thanh tiến trình (`seekLockUntil`).

## 2.1.0
- Sửa dứt điểm lỗi lặp lại ở phút 1:30 trên iPhone/Safari khi phát nhạc DTS 5.1/6.1 hoặc WAV/FLAC bằng cơ chế tự động giải mã đệm tạm (`/tmp/tbv_media_cache`) hỗ trợ đầy đủ HTTP Range — giữ nguyên 100% file gốc trên NAS.
- Phát trực tiếp chuẩn Lossless (WAV/FLAC 2 kênh) không chuyển mã khi chọn Loa 3.5mm (MPD).
- Bổ sung tua bài trực tiếp trên thanh thời gian và nút tua nhanh `-10s` / `+10s` cho cả Loa 3.5mm (MPD), Home Assistant và loa điện thoại.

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
