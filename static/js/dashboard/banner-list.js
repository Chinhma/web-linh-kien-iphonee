// Danh sách banner: ô nhập thứ tự (dự phòng khi không kéo thả được), cập nhật số sau khi kéo thả,
// badge trạng thái đổi ngay khi bật/tắt công tắc.
import { apiFetch } from '../core/api.js';
import { toast } from '../core/toast.js';

const table = document.querySelector('[data-banner-table]');
const tbody = table?.querySelector('tbody[data-sortable-url]');

// 1. Nhập số thứ tự
table?.querySelectorAll('[data-order-input]').forEach((input) => {
  let last = input.value;
  input.addEventListener('change', async () => {
    const value = input.value.trim();
    if (value === last) return;
    const body = new FormData();
    body.append('display_order', value);
    try {
      const res = await apiFetch(input.dataset.url, { method: 'POST', body });
      last = String(res.data.display_order);
      input.value = last;
      toast(res.message || 'Đã lưu thứ tự.', 'success');
    } catch (e) {
      input.value = last;  // lỗi -> trả lại số cũ (apiFetch đã báo lỗi)
    }
  });
});

// 2. Kéo thả xong: server đặt thứ tự 1, 2, 3... theo vị trí -> cập nhật lại các ô số
tbody?.addEventListener('dragend', () => {
  setTimeout(() => {
    tbody.querySelectorAll(':scope > tr').forEach((tr, i) => {
      const input = tr.querySelector('[data-order-input]');
      if (input) input.value = String(i + 1);
    });
  }, 50);
});

// 3. Bật/tắt: cập nhật badge trạng thái thực tế (Đang hiển thị / Đã tắt / Chờ đến giờ / Hết hạn)
const BADGE = {
  on: ['badge-success', 'Đang hiển thị'], off: ['badge-muted', 'Đã tắt'],
  scheduled: ['badge-warning', 'Chờ đến giờ'], expired: ['badge-danger', 'Hết hạn'],
};
table?.querySelectorAll('tr[data-sort-id]').forEach((tr) => {
  const sw = tr.querySelector('[role="switch"]');
  const badge = tr.querySelector('[data-state-badge]');
  if (!sw || !badge) return;
  new MutationObserver(() => {
    const now = Date.now() / 1000;
    const start = Number(tr.dataset.start) || 0;
    const end = Number(tr.dataset.end) || 0;
    let state = 'on';
    if (!sw.classList.contains('is-on')) state = 'off';
    else if (end && end <= now) state = 'expired';
    else if (start && start > now) state = 'scheduled';
    const [cls, label] = BADGE[state];
    badge.className = cls;
    badge.textContent = label;
  }).observe(sw, { attributes: true, attributeFilter: ['class'] });
});
