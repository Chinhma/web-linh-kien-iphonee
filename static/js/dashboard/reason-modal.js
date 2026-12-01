// Modal bắt buộc chọn lý do (Từ chối đơn / Báo giao không thành công).
// Form có action -> gửi bình thường sau khi kiểm tra; form không có action do trang Duyệt đơn tự xử lý (AJAX).
export function readReason(form) {
  const picked = form.querySelector('input[name="reason"]:checked');
  const other = form.querySelector('[data-reason-other]');
  const error = form.querySelector('[data-reason-error]');
  const text = other ? other.value.trim() : '';
  const ok = picked && (picked.value !== 'Khác' || text);
  if (error) error.hidden = !!ok;
  if (!ok) (picked ? other : form.querySelector('input[name="reason"]'))?.focus();
  return ok ? { reason: picked.value, reason_other: text } : null;
}

export function resetReason(form) {
  form.reset();
  const error = form.querySelector('[data-reason-error]');
  if (error) error.hidden = true;
}

document.querySelectorAll('form[data-reason-form][action]').forEach((form) => {
  form.addEventListener('submit', (e) => {
    if (!readReason(form)) { e.preventDefault(); return; }
    form.querySelector('[data-reason-submit]').disabled = true;
  });
});
// Gõ vào ô "lý do khác" thì tự chọn "Khác"
document.querySelectorAll('form[data-reason-form] [data-reason-other]').forEach((box) => {
  box.addEventListener('input', () => {
    const radio = box.form.querySelector('[data-reason-other-radio]');
    if (radio && box.value.trim()) radio.checked = true;
  });
});
