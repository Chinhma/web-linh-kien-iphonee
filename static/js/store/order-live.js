// Chi tiết đơn của khách: thanh tiến trình + lịch sử tự cập nhật mỗi 5 giây (không cần F5).
// Dừng khi đơn ở trạng thái cuối hoặc tab bị ẩn; tab hiện lại thì kiểm tra ngay.
import { apiFetch } from '../core/api.js';
import { initModals } from '../core/modal.js';
import { refreshIcons } from '../core/utils.js';

const root = document.querySelector('[data-order-live]');
if (root && !root.dataset.final) {
  const top = root.querySelector('[data-live-top]');
  const history = document.querySelector('[data-live-history]');
  let status = null;
  let timer = null;
  let busy = false;

  const stop = () => { clearInterval(timer); timer = null; };
  const tick = async () => {
    if (busy || document.hidden) return;
    busy = true;
    try {
      const { data } = await apiFetch(root.dataset.statusUrl, { silent: true });
      if (status !== null && data.status !== status) {
        if (data.status === 'delivered') { window.location.reload(); return; }  // hiện nút Đánh giá
        top.innerHTML = data.top_html;
        initModals(top);
        top.querySelector('[data-stepper] [aria-current="step"] span')?.classList.add('status-flash');
      }
      if (history) history.innerHTML = data.history_html;
      refreshIcons();
      status = data.status;
      if (data.final) { root.dataset.done = '1'; stop(); }
    } catch (e) { /* thử lại lần sau */ } finally { busy = false; }
  };
  const start = () => { if (!timer) timer = setInterval(tick, 5000); };
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stop(); else if (!root.dataset.done) { tick(); start(); }
  });
  tick();
  start();
}
