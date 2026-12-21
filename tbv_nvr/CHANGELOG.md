# Changelog — TBV NVR AI

## 3.0.2
- **Sửa lỗi mở giao diện qua HA Ingress:** gỡ bỏ hẳn đoạn kiểm tra `adminToken`/`userToken` gây chuyển hướng sai và bọc `nvrUrl()` cho toàn bộ ảnh sự kiện AI / khuôn mặt.
- **Tối ưu hiệu năng Async & hạ tải CPU/I/O:** chuyển quét thống kê (`15 phút`), đọc tải GPU `/proc` (`8s`), dời đoạn ghi hình, dọn ổ cứng (`15 phút`) sang bất đồng bộ; giảm nhịp kiểm tra ổ đĩa xuống `60s` (`dd` mỗi `5 phút`).
- **Tăng cường bảo mật & ổn định:** khóa whitelist proxy `/stream/*` sang `go2rtc`, kiểm tra URL `rtsp://`/`rtsps://`, lọc ký tự cấm SMB, cho phép đường dẫn lưu trữ trong `/media/`, `/share/`, `/mnt/`, ẩn bí mật khi xuất backup & giữ bí mật cũ khi nhập, tắt sạch `ffmpeg` + `node` + `go2rtc` qua `SIGTERM`/`SIGINT`.
- **Nâng cấp giao diện & PWA:** App-Shell `100dvh` + safe-area, sửa Light Mode & header mobile, tối ưu tải video trực tiếp bằng `<a download>`, chống race condition & tự dừng poll khi lỗi hoặc ẩn tab.
- **Tinh gọn Docker image:** bỏ gói `cifs-utils` không dùng tới.

## 3.0.1
- Đặt mặc định lưu trữ trên Home Assistant là ổ cứng trực tiếp (`/media/tbv_nvr`) và vùng đệm **Ổ cứng (`os_disk`)**; tự động kiểm tra dung lượng `/dev/shm` (< 256 MB tự lùi về ổ cứng) để tránh đầy RAM 64 MB mặc định của Docker.

## 3.0.0
- Đóng gói hoàn chỉnh **TBV NVR AI v3.0.0** thành Home Assistant Add-on độc lập (hỗ trợ HA Ingress + cổng trực tiếp `3033`, đa kiến trúc `amd64` & `aarch64`, tích hợp sẵn `go2rtc`, `ffmpeg`, `Node.js`, `OpenCV` + `ONNX Runtime`).
- Tích hợp 3 mô-đun AI bật/tắt độc lập trong Mục 4: **Vùng báo động (Zone/ROI)**, **Nhận diện Khuôn mặt Người nhà / Người lạ** kèm bảng tải & quản lý ảnh trực quan, và **Cảnh báo Lảng vảng (Loitering)**.
- Tự động tải sẵn 3 model AI (`yolov8n.onnx`, `YuNet`, `SFace`) lưu bền vững trong `/data/nvr_data/models/`.
