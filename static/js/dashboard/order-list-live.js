// Tất cả đơn hàng: số đếm trên tab + badge trạng thái / thanh toán của từng dòng tự cập nhật mỗi 5 giây.
import { startOrderFeed } from './order-feed.js';

function flash(node) {
  node.classList.remove('status-flash');
  void node.offsetWidth;  // chạy lại hiệu ứng
  node.classList.add('status-flash');
}

startOrderFeed((data) => {
  document.querySelectorAll('[data-tab-count]').forEach((span) => {
    const key = span.dataset.tabCount === 'all' ? '' : span.dataset.tabCount;
    if (key in data.counts) span.textContent = data.counts[key];
  });
  data.changed.forEach((c) => {
    const row = document.querySelector(`[data-order-row="${CSS.escape(c.code)}"]`);
    if (!row) return;
    const cell = row.querySelector('[data-status-cell]');
    const badge = document.createElement('span');
    badge.className = `badge-${data.colors[c.status] || 'muted'}`;
    badge.textContent = c.status_label;
    cell.replaceChildren(badge);
    flash(badge);
    const pay = row.querySelector('[data-pay-badge]');
    if (pay && pay.textContent !== c.payment_label) {
      pay.className = `badge-${c.payment_color}`;
      pay.textContent = c.payment_label;
      flash(pay);
    }
  });
});
