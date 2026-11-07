# Nâng cấp Zalo Bot cho Home Assistant 2026.11 / Marketplace

Phiên bản tích hợp: **2026.11.7.1**. Yêu cầu Home Assistant Core **2026.11.0+** để sử dụng đầy đủ API hiện tại. Giữ nguyên domain `zalo_bot`, các tên action và `unique_id` entity hiện có.

## Cài đặt từ bản nguồn

1. Sao lưu cấu hình Home Assistant (`/config/.storage/core.config_entries`) và các automation quan trọng; không chỉnh sửa thủ công `.storage`.
2. Chép thư mục `custom_components/zalo_bot` trong mã nguồn vào `/config/custom_components/zalo_bot` trên Home Assistant (ghi đè các file cũ).
3. Khởi động lại Home Assistant. Mở **Settings > Devices & services > Zalo Bot** để kiểm tra kết nối và chỉnh Options.
4. Sau khi Home Assistant khởi động, đợi lần cập nhật đầu của các binary sensor (tối đa khoảng 1 phút). Polling không chặn giai đoạn config-entry setup/startup.

## Cài đặt/cập nhật qua Marketplace

Marketplace là HACS tích hợp sẵn trong Home Assistant 2026.11. Nhà phát hành cần đẩy mã nguồn lên GitHub và tạo tag/release `v2026.11.7.1` kèm asset **`zalo_bot.zip`**. Workflow `.github/workflows/release.yml` tạo asset tự động khi đẩy tag `v*`. Không chỉ đẩy một file ZIP lên GitHub mà không tạo release: cấu hình `hacs.json` hiện sử dụng `zip_release=true` và `filename=zalo_bot.zip`.

Người dùng mở **Settings > Marketplace**, tìm Zalo Bot (hoặc thêm repository tùy chỉnh nếu chưa có trong danh mục) và cài đặt/cập nhật. Tùy theo phiên bản đang dùng, cài lại integration qua UI không bắt buộc nếu config entry còn nguyên.

## Thay đổi hành vi và lưu ý về dữ liệu

- `binary_sensor.*login*` chuyển sang **unavailable** khi không thể đọc/trust danh sách tài khoản Zalo. Trạng thái **off** chỉ thể hiện rằng server trả kết quả hợp lệ với tổng tài khoản bằng 0; không còn nhầm lỗi kết nối/API thành đăng xuất.
- Thuộc tính `accounts` của sensor giờ chỉ chứa `account_hash` (tối đa 20 mục) thay vì dữ liệu tài khoản thô, để tránh ghi thông tin riêng tư vào Recorder. Nếu automation của bạn dựa vào tên/ID thô từ attribute này, cần đổi sang action `zalo_bot.get_logged_accounts` với yêu cầu `response_variable` hoặc cơ chế nhận dữ liệu tương ứng.
- Sensor trạng thái server phản ánh `/api/health` hoặc endpoint dự phòng cho server cũ, và thêm `error_code`, `last_check` để chẩn đoán.
- Password trong **Options** được để trống mặc định; để trống để giữ password đang có. Nhập giá trị mới chỉ khi muốn thay đổi.
- **Download diagnostics** trên trang integration chỉ xuất các giá trị được cho phép (trạng thái/đếm/mã lỗi/hash ID); không bao gồm credentials, nội dung tin nhắn, QR, đường dẫn gốc, phản hồi API.
- Bật DEBUG khi cần: logger `custom_components.zalo_bot`. Log request HTTP có `request_id`, path, HTTP status, thời lượng và thống kê payload an toàn; không in nguyên body. Nếu log lỗi liên quan Zalo Bot Server, cần cung cấp log phía server để đối chiếu request ID (nếu server hỗ trợ).

## Kiểm tra tự động

Chạy từ thư mục repository:

```bash
python -m compileall -q custom_components/zalo_bot
python -m unittest discover -s tests -v
```

CI chạy **hacs/action** và **hassfest** trên GitHub. Bộ kiểm thử độc lập ở đây không thay thế kiểm thử tích hợp trên Home Assistant 2026.11 thực tế và Zalo Bot Server đang hoạt động. Nên thử trên bản sao HA hoặc môi trường staging trước khi cập nhật hệ thống chính.

## Khôi phục

Nếu cập nhật gặp lỗi, khôi phục thư mục `custom_components/zalo_bot` đã sao lưu và restart HA. Không xóa config entry để tránh thay đổi entity registry và automation đang tham chiếu đến các entity cũ.
