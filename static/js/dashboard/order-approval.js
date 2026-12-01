// Trang Duyệt đơn: duyệt / từ chối từng đơn hoặc hàng loạt (AJAX), đơn biến mất có hiệu ứng, báo đơn mới mỗi 5 giây.
import { apiFetch } from '../core/api.js';
import { closeModal, confirmDialog, openModal } from '../core/modal.js';
import { toast } from '../core/toast.js';
import { setSideBadge, startOrderFeed } from './order-feed.js';
import { readReason, resetReason } from './reason-modal.js';

const root = document.querySelector('[data-approval]');
const list = root.querySelector('[data-card-list]');
const bar = root.querySelector('[data-bulk-actions]');
const selectAll = root.querySelector('[data-select-all]');
const modal = document.getElementById('reject-modal');
const rejectForm = modal.querySelector('form');
const known = new Set(JSON.parse(document.getElementById('shown-codes').textContent));
let rejectCodes = [];

const cards = () => [...list.querySelectorAll('[data-card]')];
const selected = () => cards().filter((c) => c.querySelector('[data-select]').checked).map((c) => c.dataset.card);

function refreshBar() {
  const codes = selected();
  bar.classList.toggle('hidden', !codes.length);
  bar.classList.toggle('flex', !!codes.length);
  bar.querySelector('[data-selected-count]').textContent = codes.length;
  if (selectAll) {
    const total = cards().length;
    selectAll.checked = !!total && codes.length === total;
    selectAll.indeterminate = !!codes.length && codes.length < total;
  }
}

function removeCards(codes) {
  codes.forEach((code) => {
    const card = list.querySelector(`[data-card="${CSS.escape(code)}"]`);
    if (!card) return;
    card.style.maxHeight = `${card.offsetHeight}px`;
    requestAnimationFrame(() => {
      card.style.opacity = '0';
      card.style.transform = 'translateX(24px)';
      card.style.maxHeight = '0';
      card.style.marginTop = '0';
      card.style.borderWidth = '0';
    });
    setTimeout(() => {
      card.remove();
      refreshBar();
      if (!cards().length) {
        root.querySelector('[data-empty]').classList.remove('hidden');
        selectAll?.closest('label').remove();
      }
    }, 320);
  });
}

function setPending(count) {
  root.querySelector('[data-pending-total]').textContent = count;
  setSideBadge('orders', count);
}

async function send(action, codes, extra = {}) {
  const res = await apiFetch(root.dataset.actionUrl, { method: 'POST', body: { action, codes, ...extra } });
  const { done, failed, pending_count: pending } = res.data;
  removeCards(done);
  // Đơn không còn chờ duyệt (khách vừa hủy...) cũng bỏ khỏi danh sách
  removeCards(failed.filter((f) => f.gone).map((f) => f.code));
  setPending(pending);
  toast(res.message, failed.length ? (done.length ? 'warning' : 'error') : 'success');
}

async function approve(codes) {
  const { confirmed } = await confirmDialog({
    title: codes.length > 1 ? 'Duyệt hàng loạt' : 'Duyệt đơn',
    message: codes.length > 1 ? `Duyệt ${codes.length} đơn?` : `Duyệt đơn ${codes[0]}? Đơn sẽ chuyển sang Đã xác nhận.`,
    confirmText: 'Duyệt', danger: false,
  });
  if (confirmed) await send('approve', codes).catch(() => {});
}

function openReject(codes) {
  rejectCodes = codes;
  resetReason(rejectForm);
  modal.querySelector('[data-reason-title]').textContent = codes.length > 1 ? `Từ chối ${codes.length} đơn` : `Từ chối đơn ${codes[0]}`;
  const paid = codes.some((code) => list.querySelector(`[data-card="${CSS.escape(code)}"]`)?.dataset.paid === '1');
  modal.querySelector('[data-reason-paid-hint]').hidden = !paid;
  openModal('reject-modal');
}

rejectForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  const reason = readReason(rejectForm);
  if (!reason) return;
  const btn = rejectForm.querySelector('[data-reason-submit]');
  btn.disabled = true;
  try {
    await send('reject', rejectCodes, reason);
    closeModal(modal);
  } catch (err) { /* apiFetch đã báo lỗi */ } finally { btn.disabled = false; }
});

list.addEventListener('click', (e) => {
  const a = e.target.closest('[data-approve]');
  if (a) approve([a.dataset.approve]);
  const r = e.target.closest('[data-reject]');
  if (r) openReject([r.dataset.reject]);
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
bar.querySelector('[data-bulk-approve]').addEventListener('click', () => approve(selected()));
bar.querySelector('[data-bulk-reject]').addEventListener('click', () => openReject(selected()));

// Đơn mới (COD vừa đặt / online vừa thanh toán) -> "Có X đơn mới"
const banner = root.querySelector('[data-new-banner]');
const fresh = new Set();
startOrderFeed((data) => {
  root.querySelector('[data-pending-total]').textContent = data.counts.pending;
  data.new_pending.forEach((code) => { if (!known.has(code)) fresh.add(code); });
  // đơn đang hiện mà không còn chờ duyệt (khách hủy / admin khác duyệt) -> bỏ khỏi danh sách
  const gone = data.changed.filter((c) => c.status !== 'pending' && known.has(c.code)).map((c) => c.code);
  if (gone.length) removeCards(gone);
  if (fresh.size) {
    banner.querySelector('[data-new-text]').textContent = `Có ${fresh.size} đơn mới`;
    banner.classList.remove('hidden');
    banner.classList.add('flex');
  }
});
