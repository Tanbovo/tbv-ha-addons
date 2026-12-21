# TBV NVR AI (`v3.0.2`)

Đầu ghi hình Camera NVR độc lập tích hợp AI nhận diện cục bộ dành cho Home Assistant (hỗ trợ cả **Ingress trên thanh bên** lẫn truy cập trực tiếp qua cổng `3033`).

## Tính năng chính
- **Xem trực tiếp độ trễ thấp (`go2rtc`)**: Tự động chuyển mã H.265 → H.264 nhẹ CPU (hỗ trợ Intel VAAPI nếu máy chủ có iGPU).
- **Ghi hình 24/7 & Xem lại theo thanh thời gian**: Lưu trực tiếp vào `/media/tbv_nvr`, ổ NAS SMB mạng LAN hoặc đồng bộ Google Drive (OAuth Device Flow), tự động xóa đè theo dung lượng giới hạn.
- **AI Nhận diện 2 tầng (Motion + YOLOv8n ONNX)**: Nhận diện **Người**, **Xe máy/Xe đạp**, **Ô tô/Xe tải**, **Chó/Mèo** với tỉ lệ bỏ qua khung hình tĩnh >95% giúp cực nhẹ CPU.
- **3 mô-đun AI nâng cao bật/tắt độc lập trong Mục 4**:
  1. **Vùng báo động (Zone / ROI)**: Vẽ đa giác trực tiếp trên ảnh live từng camera để loại bỏ đường phố / báo động giả.
  2. **Nhận diện Khuôn mặt (YuNet + SFace)**: Tải bộ ảnh người nhà ngay trên giao diện Cài đặt, hiển thị lưới quản lý ảnh và tùy chọn *Chỉ báo động khi gặp Người lạ*.
  3. **Cảnh báo Lảng vảng (Loitering)**: Cảnh báo khi có người đứng liên tục trước camera vượt quá số giây cấu hình.
- **Thông báo tức thì**: Hiện popup kèm ảnh trên màn hình NVR và gửi ảnh về **Telegram**.

## Cấu hình Add-on
- `storage_dir`: Thư mục lưu video ghi hình (mặc định `/media/tbv_nvr`).
- `telegram_bot_token` / `telegram_chat_id`: (Tuỳ chọn) Thông tin bot Telegram để gửi cảnh báo AI kèm ảnh (có thể nhập ở đây hoặc ngay trong giao diện NVR).
- `auto_download_ai_models`: Tự động tải 3 model AI (`yolov8n.onnx`, `YuNet`, `SFace` tổng ~50 MB) vào `/data/nvr_data/models` ở lần chạy đầu tiên.
