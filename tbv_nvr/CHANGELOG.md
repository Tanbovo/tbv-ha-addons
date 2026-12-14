# Changelog — TBV NVR AI

## 3.0.1
- Đặt mặc định lưu trữ trên Home Assistant là ổ cứng trực tiếp (`/media/tbv_nvr`) và vùng đệm **Ổ cứng (`os_disk`)**; tự động kiểm tra dung lượng `/dev/shm` (< 256 MB tự lùi về ổ cứng) để tránh đầy RAM 64 MB mặc định của Docker.

## 3.0.0
- Đóng gói hoàn chỉnh **TBV NVR AI v3.0.0** thành Home Assistant Add-on độc lập (hỗ trợ HA Ingress + cổng trực tiếp `3033`, đa kiến trúc `amd64` & `aarch64`, tích hợp sẵn `go2rtc`, `ffmpeg`, `Node.js`, `OpenCV` + `ONNX Runtime`).
- Tích hợp 3 mô-đun AI bật/tắt độc lập trong Mục 4: **Vùng báo động (Zone/ROI)**, **Nhận diện Khuôn mặt Người nhà / Người lạ** kèm bảng tải & quản lý ảnh trực quan, và **Cảnh báo Lảng vảng (Loitering)**.
- Tự động tải sẵn 3 model AI (`yolov8n.onnx`, `YuNet`, `SFace`) lưu bền vững trong `/data/nvr_data/models/`.
