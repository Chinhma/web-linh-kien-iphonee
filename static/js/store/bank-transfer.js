// Trang chuyển khoản VietQR: đếm ngược tới hạn thanh toán + hỏi trạng thái mỗi 3 giây.
// paid -> hiện "Thanh toán thành công", 3 giây sau chuyển sang chi tiết đơn; expired -> báo hết hạn.
// Tab bị ẩn thì ngừng hỏi, quay lại tab thì hỏi ngay.
const root = document.querySelector('[data-bank-transfer]');

if (root) {
  const POLL_MS = 3000;
  const countdown = root.querySelector('[data-countdown]');
  const expiresAt = root.dataset.expires ? new Date(root.dataset.expires).getTime() : null;
  let state = root.dataset.state;
  let pollTimer = null;
  let tickTimer = null;

  const show = (next) => {
    state = next;
    root.querySelectorAll('[data-state-panel]').forEach((p) => { p.hidden = p.dataset.statePanel !== next; });
    if (next !== 'unpaid') {
      clearTimeout(pollTimer);
      clearInterval(tickTimer);
    }
    if (next === 'paid') setTimeout(() => { window.location.href = root.dataset.detailUrl; }, 3000);
    window.lucide?.createIcons();
  };

  const tick = () => {
    if (!expiresAt || !countdown) return;
    const left = Math.max(0, Math.floor((expiresAt - Date.now()) / 1000));
    const m = String(Math.floor(left / 60)).padStart(2, '0');
    const s = String(left % 60).padStart(2, '0');
    countdown.textContent = `${m}:${s}`;
    countdown.classList.toggle('text-danger', left <= 60);
    if (left === 0) poll();  // hết giờ: hỏi server để xử lý hết hạn
  };

  async function poll() {
    clearTimeout(pollTimer);
    if (state !== 'unpaid' || document.hidden) return;
    try {
      const res = await fetch(root.dataset.statusUrl, {
        headers: { 'X-Requested-With': 'XMLHttpRequest', Accept: 'application/json' },
        credentials: 'same-origin', cache: 'no-store',
      });
      if (res.ok) {
        const data = await res.json();
        if (data.status && data.status !== 'unpaid') { show(data.status); return; }
      }
    } catch (e) { /* mất mạng tạm thời: thử lại lần sau */ }
    pollTimer = setTimeout(poll, POLL_MS);
  }

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) clearTimeout(pollTimer);
    else poll();
  });

  if (state === 'unpaid') {
    tick();
    tickTimer = setInterval(tick, 1000);
    pollTimer = setTimeout(poll, POLL_MS);
  } else if (state === 'paid') {
    show('paid');
  }
}
