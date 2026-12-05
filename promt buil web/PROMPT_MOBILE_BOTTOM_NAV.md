# PROMPT: Thanh điều hướng dưới cùng cho điện thoại (Mobile Bottom Nav) – iParts Store

> Dán nguyên file này cho agent. Agent đọc hết rồi mới code. Làm **tuần tự từng bước**, xong mỗi bước tự kiểm tra.

> ## ⛔ QUY TẮC SỐ 1: CHỈ SỬA GIAO DIỆN ĐIỆN THOẠI, KHÔNG ĐƯỢC ĐỔI GIAO DIỆN LAPTOP/MÁY TÍNH
> - Giao diện máy tính và laptop (màn hình **≥ 1024px**, breakpoint `lg` của Tailwind) chủ dự án **đã duyệt, đang rất đẹp**. Mọi trang ở màn hình ≥ 1024px phải **trông và hoạt động y hệt trước khi sửa**, không lệch 1px nào.
> - Mọi phần tử **mới** thêm vào phải có `lg:hidden` (hoặc nằm trong `@media (max-width: 1023px)`).
> - Mọi thứ cần **ẩn hoặc bỏ** trên điện thoại thì chỉ ẩn bằng `max-lg:hidden`. **Không xoá** khỏi HTML nếu phần tử đó đang hiển thị trên máy tính. Ngoại lệ duy nhất là thanh mua hàng dính đáy ở bước 2: thanh này bỏ trên mọi màn hình.
> - **Không** sửa class không có tiền tố (không phải `max-lg:` hay `lg:`) của phần tử đang có, vì sẽ ảnh hưởng tới máy tính. Không đổi màu, font, header, footer, bố cục lưới của bản máy tính.
> - Sửa xong, tự kiểm tra lại ở độ rộng **1280px** và **1440px**: header, trang chủ, danh sách sản phẩm, chi tiết sản phẩm, giỏ hàng, thanh toán, trang khuyến mãi phải **giống hệt** trước khi sửa. Nếu có gì khác thì sửa lại cho giống.

## 0. Bối cảnh

- Dự án: **iParts Store**, web bán linh kiện iPhone. Django 6, Django Templates, **Tailwind CSS 3 (build local)**, JavaScript thuần (ES modules), icon **Lucide**.
- Màu chủ đạo `primary` = đỏ `#D70019` (xem `tailwind.config.js`).
- Giao diện **điện thoại** đang thiếu thanh menu dưới cùng như các web lớn (ClickBuy, CellphoneS, Thế Giới Di Động).
- Trang chi tiết sản phẩm hiện có **thanh mua hàng dính ở đáy** (`templates/store/_buy_bar.html`). Thanh này luôn nằm đè lên nội dung khi cuộn, che mất nội dung.

**Mục tiêu:** dưới màn hình `lg` (< 1024px), mọi trang khách hàng có **một thanh điều hướng cố định ở đáy**, 5 ô, giống ClickBuy:

```
┌─────────┬─────────┬───────────┬─────────┬─────────┐
│   🏠    │   ▦▦    │   (🎟️)    │   📦    │   🎧    │
│Trang chủ│Danh mục │  Ưu đãi   │Đơn hàng │ Liên hệ │
│         │         │(nút nổi)  │         │         │
└─────────┴─────────┴───────────┴─────────┴─────────┘
```

**Màn hình máy tính (≥ 1024px) giữ nguyên 100%, không thay đổi gì.**

## 1. Đọc trước khi code (bắt buộc)

Đọc kỹ các file sau để tái sử dụng, **không viết lại thứ đã có**:

| File | Vì sao cần đọc |
|---|---|
| `templates/base.html` | Layout chung. Thanh mới sẽ được include ở đây. |
| `templates/includes/header.html` | Đã có menu hamburger mobile (`data-drawer-open="mobile-drawer"`). Xem cách drawer hoạt động để làm bảng trượt cùng kiểu. |
| `templates/includes/footer.html` | Đã có Hotline, Email, Giờ làm việc, Zalo, Facebook, Messenger (biến `store.*`). Tái sử dụng SVG icon Zalo/Messenger ở đây. |
| `templates/includes/chat_widget.html` | Nút chat nổi `#chat-launcher` và menu `#contact-menu`. |
| `templates/store/product_detail.html` (khoảng dòng 165–171) và `templates/store/_buy_bar.html` | Thanh mua hàng dính đáy cần bỏ. |
| `templates/store/_purchase_panel.html` | Đã có sẵn nút "Thêm vào giỏ hàng" và "Mua ngay" trong trang. Sau khi bỏ thanh dính đáy, khách vẫn mua được bằng 2 nút này. |
| `static/js/store/main.js`: hàm `initBottomBar()` (~dòng 95) | Đo chiều cao phần tử `[data-bottom-bar]`, ghi vào biến CSS `--bottom-bar-h`. |
| `static/src/input.css` (~dòng 134–152) | Các rule `body:has([data-bottom-bar])` đẩy nút chat lên trên và thêm padding đáy trang. |
| `core/context_processors.py` | Đã có `store`, `nav_categories`, `cart_count`, `is_customer`, `is_admin_user` cho mọi template. |
| `products/urls.py`, `orders/urls.py`, `core/urls.py`, `accounts/urls.py` | Các URL dùng lại: `products:home`, `products:sale` (`/khuyen-mai/`), `products:compatibility`, `orders:list` (`/tai-khoan/don-hang/`), `core:contact` (`/lien-he/`), `accounts:login`. |
| `products/views.py`: `sale_list`, `api_iphone_models`, `api_categories` | Trang khuyến mãi và API danh mục, dòng máy đã có sẵn. |

Chạy `grep -rn "data-bottom-bar" templates static/js` để biết **những trang nào đang có thanh dính đáy riêng** (giỏ hàng, thanh toán…), dùng ở bước 3.

## 2. Bỏ thanh mua hàng dính đáy ở trang chi tiết sản phẩm (cả điện thoại lẫn máy tính)

> Đây là **ngoại lệ duy nhất** của Quy tắc số 1. Chủ dự án thấy thanh này thừa và đã duyệt bỏ nó **trên mọi màn hình**. Khách vẫn mua bằng hai nút "Thêm vào giỏ hàng" / "Mua ngay" có sẵn trong `_purchase_panel.html`.

1. Trong `templates/store/product_detail.html` (~dòng 165–171), **xoá** khối:
   ```django
   <div class="fixed inset-x-0 bottom-0 z-40 ... data-buy-bar data-bottom-bar>
     {% include 'store/_buy_bar.html' %}
   </div>
   <div class="h-20 max-lg:hidden" aria-hidden="true"></div>
   ```
2. Kiểm tra JS (`grep -rn "bar_html\|data-buy-bar" static/js`). Nếu JS tìm `[data-buy-bar]` để thay HTML khi đổi biến thể, sửa cho JS **bỏ qua an toàn khi không tìm thấy phần tử**, không được để lỗi console. Nếu `bar_html` không còn nơi nào dùng, xoá khỏi API trong `products/views.py` (~dòng 252) và xoá file `_buy_bar.html`. Cập nhật test liên quan, nếu có.
3. Kiểm tra trên cả điện thoại và máy tính: đổi loại màn hình hoặc màu ở trang chi tiết thì giá và hai nút trong `_purchase_panel.html` vẫn cập nhật đúng biến thể và bấm được. Cuối trang chi tiết trên máy tính không còn khoảng trắng thừa. Ngoài việc thanh mua biến mất, phần còn lại của trang trên máy tính **phải giữ y hệt**.

## 3. Tạo thanh điều hướng đáy `templates/includes/mobile_bottom_nav.html`

### 3.1 Hiển thị ở đâu

- Chỉ hiện dưới `lg`: dùng class `lg:hidden`.
- Include trong `templates/base.html`, ngay sau `{% include 'includes/footer.html' %}`, bọc trong một block để trang con tắt được:
  ```django
  {% block mobile_bottom_nav %}{% if not is_admin_user %}{% include 'includes/mobile_bottom_nav.html' %}{% endif %}{% endblock %}
  ```
- **Tắt** (override `{% block mobile_bottom_nav %}{% endblock %}`) ở các trang **đã có thanh dính đáy riêng**, tìm được bằng grep ở bước 1, ví dụ trang giỏ hàng, trang thanh toán (`checkout/checkout.html`), trang chuyển khoản (`checkout/bank_transfer.html`). Như vậy mỗi trang chỉ có **một** thanh dính đáy.
- **Không** hiện trong admin `/quan-tri/` (đã dùng `base_admin.html`, chỉ cần kiểm tra lại) và không hiện cho tài khoản admin xem trang khách (`is_admin_user`).

### 3.2 Khung thanh

- Phần tử gốc: `<nav class="fixed inset-x-0 bottom-0 z-40 border-t border-border bg-white/95 pb-safe shadow-[0_-4px_16px_rgba(15,23,42,.08)] backdrop-blur lg:hidden" data-bottom-bar aria-label="Điều hướng chính">`.
- **Bắt buộc có `data-bottom-bar`**. Nhờ đó các cơ chế sẵn có tự chạy: `initBottomBar()` đo chiều cao, nút chat `#chat-launcher` tự né lên trên, cuối trang tự có padding nên footer không bị che. **Không viết thêm cơ chế né riêng.**
- `initBottomBar()` hiện dùng `document.querySelector('[data-bottom-bar]')` (lấy phần tử đầu tiên). Vì đã tắt nav ở trang có thanh riêng nên mỗi trang chỉ có một phần tử. Vẫn kiểm tra lại cho chắc.
- Lưới 5 cột đều nhau: `grid grid-cols-5`. Mỗi ô là thẻ `<a>` hoặc `<button>`, gồm icon Lucide (h-6 w-6) phía trên và chữ (text-[11px] font-medium) phía dưới. Chiều cao vùng bấm ≥ 56px.
- Màu: mặc định `text-muted`. **Mục đang ở trang hiện tại** dùng `text-primary` và thêm `aria-current="page"`. Xác định mục hiện tại bằng `request.resolver_match.view_name`, ví dụ `products:home` → Trang chủ, `products:sale` → Ưu đãi, `orders:list`/`orders:detail` → Đơn hàng, `core:contact` → Liên hệ.

### 3.3 Năm ô chức năng

| # | Ô | Icon Lucide | Hành vi |
|---|---|---|---|
| 1 | **Trang chủ** | `house` | Link tới `{% url 'products:home' %}`. |
| 2 | **Danh mục** | `layout-grid` | Mở **bảng trượt từ dưới lên** (bottom sheet, xem 3.4). |
| 3 | **Ưu đãi** | `ticket-percent` | **Nút tròn nổi ở giữa** giống ClickBuy: hình tròn `bg-primary` màu đỏ, icon trắng, đường kính ~56px, nhô lên trên thanh khoảng 16–20px (`-mt-5`), viền trắng 4px, có bóng. Chữ "Ưu đãi" màu `text-primary` bên dưới. Link tới `{% url 'products:sale' %}`. |
| 4 | **Đơn hàng** | `package` | **Đã đăng nhập** (khách hàng): link tới `{% url 'orders:list' %}`. Nếu khách có đơn **đang xử lý** (chưa hoàn tất, chưa huỷ), hiện **chấm đỏ có số** ở góc icon, giống badge giỏ hàng trên header. Thêm biến đếm vào `core/context_processors.py` (ví dụ `active_order_count`), chỉ chạy query khi `is_customer`. Dùng đúng trường trạng thái trong `orders/models.py`, **đọc model trước, không đoán tên trạng thái**. **Chưa đăng nhập**: link tới `{% url 'accounts:login' %}?next={% url 'orders:list' %}`. |
| 5 | **Liên hệ** | `headset` | Mở **bảng trượt Liên hệ** (xem 3.5). |

### 3.4 Bảng trượt "Danh mục"

- Làm cùng kiểu drawer/modal đang có trong `header.html` và `main.js` (`data-drawer`, đóng bằng nút X, phím Esc, bấm nền mờ). **Tái sử dụng JS sẵn có**, chỉ viết thêm nếu thật sự cần.
- Trượt từ **dưới lên**, bo góc trên `rounded-t-modal`, cao tối đa `85dvh`, cuộn được bên trong. Có thanh kéo nhỏ ở đầu và tiêu đề **"Danh mục sản phẩm"**.
- Nội dung có 2 phần:
  1. **Loại linh kiện**: lưới 3 cột (điện thoại nhỏ thì 2 cột) từ `nav_categories`. Mỗi ô có icon hoặc ảnh (nếu model `Category` có trường ảnh hay icon thì dùng, không có thì dùng icon Lucide phù hợp) và tên. Link `category.get_absolute_url`. Danh mục có `children` thì hiện danh mục con dạng chip nhỏ bên dưới.
  2. **Tìm theo dòng iPhone**: danh sách chip các đời iPhone (lấy từ model iPhone đang dùng cho tra cứu tương thích, xem `api_iphone_models` / model tương ứng trong `products/models.py`). Bấm vào một chip thì sang trang tra cứu tương thích `{% url 'products:compatibility' %}` kèm tham số dòng máy (đọc `compatibility_page` để dùng đúng tên tham số). Cuối phần có link **"Xem tất cả sản phẩm →"** tới `products:list`.
- Dữ liệu render sẵn phía server (dùng context processor, không gọi API khi mở bảng) để mở là có ngay. Nếu thêm danh sách iPhone vào context processor thì phải **cache**, tránh thêm query nặng cho mọi trang.

### 3.5 Bảng trượt "Liên hệ"

- Cùng kiểu bottom sheet ở 3.4, tiêu đề **"Liên hệ iParts Store"**, dòng phụ: `{{ store.working_hours }}`.
- Các nút lớn, mỗi nút một hàng, cao ≥ 56px, có icon màu thương hiệu bên trái, tên và mô tả bên phải. Chỉ hiện mục nào **có dữ liệu** (`{% if store.xxx %}`):
  1. **Gọi hotline**: `tel:{{ store.hotline }}`, hiện `{{ store.hotline_display }}`, icon `phone` nền xanh lá.
  2. **Chat Zalo**: `{{ store.zalo_url }}`, dùng lại SVG Zalo trong `footer.html`.
  3. **Messenger**: `{{ store.messenger_url }}`, dùng lại SVG Messenger trong `footer.html`.
  4. **Facebook**: `{{ store.facebook_url }}`.
  5. **Email**: `mailto:{{ store.email }}`.
  6. **Hỏi trợ lý AI**: đóng bảng rồi mở chatbot, gọi đúng hàm hoặc phát đúng sự kiện mà `static/js/chatbot/widget.js` dùng để mở `#chat-window`. **Đọc widget.js trước**, không được nhân bản chatbot.
- Link ra ngoài (Zalo, Messenger, Facebook) dùng `target="_blank" rel="noopener noreferrer"`.
- Cuối bảng có link nhỏ **"Gửi tin nhắn cho cửa hàng →"** tới `{% url 'core:contact' %}`.
- **Không** thêm địa chỉ cửa hàng hay chọn tỉnh thành như ClickBuy. iParts không có cửa hàng vật lý, nên chỉ hiện `store.address` nếu có, dưới dạng một dòng chữ nhỏ.

## 4. Trang "Ưu đãi" (`/khuyen-mai/`, view `sale_list`)

Trang và view đã có, nút "Ưu đãi" chỉ cần link tới đây. **Không đổi bố cục, thứ tự sắp xếp hay giao diện của trang này trên máy tính.** Chỉ được:
- Kiểm tra trang trả về 200 và hiển thị đúng sản phẩm đang giảm giá. Nếu `on_sale_products()` có lỗi rõ ràng thì báo lại trong phần tổng kết, **không tự đổi logic**.
- (Tuỳ chọn, **chỉ điện thoại**) thêm một banner nhỏ màu đỏ "Ưu đãi hôm nay" ở đầu trang, với class `lg:hidden`.

## 5. Chất lượng và tương thích

- **iPhone có tai thỏ hoặc thanh home**: giữ `pb-safe`. `viewport-fit=cover` đã có trong `base.html`.
- **Không có khoảng trắng thừa** ở trang không có nav (máy tính) và **không bị che** nội dung ở trang có nav: footer và nút cuối trang phải nhìn thấy đầy đủ khi cuộn hết.
- **Nút chat 🤖** luôn nằm **trên** thanh nav, không đè lên ô "Liên hệ" hay "Đơn hàng".
- Khi mở bảng Danh mục hoặc Liên hệ thì nút chat bị ẩn (rule `body:has([data-drawer]:not([hidden]))` đã có, kiểm tra lại cho bottom sheet mới).
- Mở chat toàn màn hình trên điện thoại (`#chat-window`, z-85) thì thanh nav (z-40) nằm dưới, không lộ ra.
- Accessibility: `aria-label` cho từng ô; bottom sheet có `role="dialog"`, `aria-modal="true"`, tiêu đề `aria-labelledby`, focus vào nút đóng khi mở, trả focus về nút đã bấm khi đóng.
- Text tiếng Việt có dấu đầy đủ, đúng phong cách các trang hiện có.

## 6. Build CSS, cache, test

1. Chạy `npm run build` để build lại `static/css/tailwind.css`. File này **được commit trong repo** và server dùng file đã build, nên bắt buộc phải build.
2. Tăng số phiên bản cache trong `templates/base.html`: `tailwind.css?v=15` → `?v=16`, `js/store/main.js?v=6` → `?v=7`, kèm file JS khác nếu có sửa.
3. Viết test Django (ví dụ `core/tests/test_mobile_nav.py`):
   - Trang chủ trả 200 và có `data-bottom-bar` cùng 5 nhãn: Trang chủ, Danh mục, Ưu đãi, Đơn hàng, Liên hệ.
   - Chưa đăng nhập: link Đơn hàng trỏ tới trang đăng nhập có `next=/tai-khoan/don-hang/`.
   - Khách đã đăng nhập: link Đơn hàng trỏ tới `/tai-khoan/don-hang/`.
   - Trang chi tiết sản phẩm **không còn** `data-buy-bar` và **vẫn có** nút `data-buy-now`.
   - Nav mới có class `lg:hidden`, nên trên máy tính không hiện.
   - Trang thanh toán (và trang nào đã tắt nav) không render nav, chỉ có tối đa một `data-bottom-bar`.
   - Trang `/khuyen-mai/` trả 200.
4. Chạy **toàn bộ** test: `python manage.py test`. Tất cả phải PASS, kể cả test cũ của chatbot, đơn hàng, giỏ hàng.
5. Chạy `python manage.py check`. Không được có lỗi.

## 7. Ràng buộc bắt buộc

- **Không** sửa giao diện máy tính (≥ 1024px).
- **Không** đụng `.env`, `db.sqlite3`, `media/`, cấu hình deploy (`deploy/`, `.github/`), không lộ khoá bí mật nào.
- **Không** tạo migration trừ khi thật sự cần. Nếu cần thì giải thích lý do.
- **Không** đổi URL hiện có.
- **Không** `git push`. Chỉ code, build, test. Cuối cùng in ra:
  - Danh sách file đã tạo, sửa, xoá.
  - Kết quả `python manage.py test` (số test, PASS/FAIL).
  - Hướng dẫn ngắn để chủ dự án tự kiểm tra trên điện thoại (bật DevTools → chế độ iPhone 12/14, mở trang chủ, trang sản phẩm, trang khuyến mãi).
