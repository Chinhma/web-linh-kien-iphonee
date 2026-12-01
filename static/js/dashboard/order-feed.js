// Polling GET /quan-tri/don-hang/trang-thai-moi/?since=… : số đếm theo trạng thái + đơn vừa đổi trạng thái.
// Tự cập nhật badge "Đơn hàng"/"Duyệt đơn" ở sidebar. Dừng khi tab bị ẩn, chạy lại khi tab hiện.
import { apiFetch } from '../core/api.js';

const FEED_URL = '/quan-tri/don-hang/trang-thai-moi/';

export function setSideBadge(key, count) {
  document.querySelectorAll(`[data-side-badge="${key}"]`).forEach((b) => {
    b.textContent = count > 99 ? '99+' : String(count);
    b.hidden = !count;
  });
}

export function startOrderFeed(onData, { interval = 5000, kpi = false } = {}) {
  let since = Date.now() / 1000;
  let timer = null;
  let busy = false;
  const tick = async () => {
    if (busy || document.hidden) return;
    busy = true;
    try {
      const res = await apiFetch(`${FEED_URL}?since=${since}${kpi ? '&kpi=1' : ''}`, { silent: true });
      since = res.data.now;
      setSideBadge('orders', res.data.counts.pending);
      onData(res.data);
    } catch (e) { /* mạng chập chờn: thử lại lần sau */ } finally { busy = false; }
  };
  const start = () => { if (!timer) timer = setInterval(tick, interval); };
  const stop = () => { clearInterval(timer); timer = null; };
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stop(); else { tick(); start(); }
  });
  start();
  return { tick, stop };
}
