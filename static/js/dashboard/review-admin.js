// Admin – Duyệt đánh giá / Tất cả đánh giá: duyệt, từ chối (bắt buộc lý do), ẩn, hiện lại, xóa hẳn, trả lời – AJAX,
// thẻ biến mất có hiệu ứng, badge sidebar cập nhật. Xem ảnh/video bằng lightbox.
import '../core/lightbox.js';
import { apiFetch } from '../core/api.js';
import { closeModal, confirmDialog, openModal } from '../core/modal.js';
import { toast } from '../core/toast.js';
import { setSideBadge } from './order-feed.js';
import { readReason, resetReason } from './reason-modal.js';

const root = document.querySelector('[data-review-admin]');
const list = root.querySelector('[data-card-list]');
const bar = root.querySelector('[data-bulk-actions]');
const selectAll = root.querySelector('[data-select-all]');
const modal = document.getElementById('reject-modal');
const reasonForm = modal.querySelector('form');
let pending = null;  // {action, ids}

const cards = () => [...list.querySelectorAll('[data-card]')];
const selected = () => cards().filter((c) => c.querySelector('[data-select]').checked).map((c) => Number(c.dataset.card));

function refreshBar() {
  const ids = selected();
  bar.classList.toggle('hidden', !ids.length);
  bar.classList.toggle('flex', !!ids.length);
  bar.querySelector('[data-selected-count]').textContent = ids.length;
  if (selectAll) {
    selectAll.checked = !!cards().length && ids.length === cards().length;
    selectAll.indeterminate = !!ids.length && ids.length < cards().length;
  }
}

function removeCards(ids) {
  ids.forEach((id) => {
    const card = list.querySelector(`[data-card="${id}"]`);
    if (!card) return;
    card.style.maxHeight = `${card.offsetHeight}px`;
    requestAnimationFrame(() => Object.assign(card.style, { opacity: '0', transform: 'translateX(24px)', maxHeight: '0', marginTop: '0', borderWidth: '0' }));
    setTimeout(() => {
      card.remove();
      refreshBar();
      if (!cards().length) {
        root.querySelector('[data-empty]').classList.remove('hidden');
        selectAll?.closest('label')?.remove();
      }
    }, 320);
  });
}

async function send(action, ids, extra = {}) {
  const res = await apiFetch(root.dataset.actionUrl, { method: 'POST', body: { action, ids, ...extra } });
  const { done, failed, pending_count: count } = res.data;
  removeCards([...done, ...failed.filter((f) => f.gone).map((f) => f.id)]);
  const total = root.querySelector('[data-pending-total]');
  if (total) total.textContent = count;
  setSideBadge('reviews', count);
  toast(res.message, failed.length ? (done.length ? 'warning' : 'error') : 'success');
}

const TITLES = { reject: ['Từ chối', 'Từ chối'], hide: ['Ẩn', 'Ẩn đánh giá'] };

function askReason(action, ids) {
  pending = { action, ids };
  resetReason(reasonForm);
  const [verb, btn] = TITLES[action];
  modal.querySelector('[data-reason-title]').textContent = ids.length > 1 ? `${verb} ${ids.length} đánh giá` : `${verb} đánh giá #${ids[0]}`;
  modal.querySelector('[data-reason-submit]').textContent = btn;
  openModal('reject-modal');
}

async function run(action, ids, btn) {
  if (!ids.length) return;
  if (action === 'reject' || action === 'hide') { askReason(action, ids); return; }
  if (action === 'delete') {
    const { confirmed } = await confirmDialog({ title: 'Xóa hẳn đánh giá', message: 'Xóa vĩnh viễn đánh giá này cùng ảnh/video? Không thể khôi phục.', confirmText: 'Xóa hẳn' });
    if (!confirmed) return;
    try {
      const res = await apiFetch(btn.dataset.url, { method: 'POST' });
      removeCards([ids[0]]);
      toast(res.message, 'success');
    } catch (e) { /* đã báo lỗi */ }
    return;
  }
  if (ids.length > 1) {
    const { confirmed } = await confirmDialog({
      title: action === 'approve' ? 'Duyệt hàng loạt' : 'Hiện lại hàng loạt',
      message: `${action === 'approve' ? 'Duyệt' : 'Hiện lại'} ${ids.length} đánh giá?`, confirmText: 'Đồng ý', danger: false,
    });
    if (!confirmed) return;
  }
  if (btn) btn.disabled = true;
  try { await send(action, ids); } catch (e) { if (btn) btn.disabled = false; }
}

reasonForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  const reason = readReason(reasonForm);
  if (!reason || !pending) return;
  const submit = reasonForm.querySelector('[data-reason-submit]');
  submit.disabled = true;
  try {
    await send(pending.action, pending.ids, reason);
    closeModal(modal);
  } catch (err) { /* đã báo lỗi */ } finally { submit.disabled = false; }
});

list.addEventListener('click', (e) => {
  const btn = e.target.closest('[data-act]');
  if (btn) run(btn.dataset.act, [Number(btn.dataset.id)], btn);
});
list.addEventListener('change', (e) => { if (e.target.matches('[data-select]')) refreshBar(); });
selectAll?.addEventListener('change', () => {
  cards().forEach((c) => { c.querySelector('[data-select]').checked = selectAll.checked; });
  refreshBar();
});
bar.querySelector('[data-clear-selection]').addEventListener('click', () => {
  cards().forEach((c) => { c.querySelector('[data-select]').checked = false; });
  refreshBar();
});
bar.querySelectorAll('[data-bulk]').forEach((b) => b.addEventListener('click', () => run(b.dataset.bulk, selected())));

// Trả lời đánh giá (AJAX, không tải lại trang)
list.addEventListener('submit', async (e) => {
  const form = e.target.closest('[data-reply-form]');
  if (!form) return;
  e.preventDefault();
  const box = form.closest('[data-reply-box]');
  try {
    const res = await apiFetch(form.action, { method: 'POST', body: new FormData(form) });
    box.querySelector('[data-reply-text]').textContent = res.data.reply;
    box.querySelector('[data-reply-view]').classList.toggle('hidden', !res.data.reply);
    box.querySelector('[data-reply-summary]').textContent = res.data.reply ? 'Sửa / xóa phản hồi' : 'Trả lời đánh giá';
    form.closest('details').open = false;
    toast(res.message, 'success');
  } catch (err) { /* đã báo lỗi */ }
});
