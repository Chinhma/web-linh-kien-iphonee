// 6 ô nhập mã OTP (quên mật khẩu – bước 2): nhập / xóa / dán, gom vào ô ẩn "code", tự gửi khi đủ 6 số,
// đếm ngược nút "Gửi lại mã" theo data-cooldown (server tính), gửi lại bằng apiFetch (AJAX).
// Không có JavaScript: trang vẫn dùng 1 ô nhập 6 số (input name="code").
import { apiFetch } from '../core/api.js?v=2';
import { toast } from '../core/toast.js';

const form = document.querySelector('[data-otp-form]');
const hidden = form?.querySelector('[data-otp-hidden]');
const boxWrap = form?.querySelector('[data-otp-boxes]');
const boxes = boxWrap ? [...boxWrap.querySelectorAll('[data-otp-digit]')] : [];

if (form && hidden && boxes.length === 6) {
  // Bật giao diện 6 ô: ẩn ô gốc (vẫn submit giá trị gom từ 6 ô)
  hidden.type = 'hidden';
  hidden.removeAttribute('required');
  boxWrap.classList.remove('hidden');
  boxWrap.classList.add('flex');
  form.querySelector('label[for="otp-code"]')?.setAttribute('for', '');

  let submitting = false;
  const value = () => boxes.map((b) => b.value).join('');
  const sync = () => {
    hidden.value = value();
    if (hidden.value.length === 6 && !submitting) {
      submitting = true;
      form.querySelector('[data-otp-submit]')?.setAttribute('disabled', '');
      form.submit();
    }
  };
  const fill = (digits, start = 0) => {
    digits.split('').forEach((d, k) => { if (boxes[start + k]) boxes[start + k].value = d; });
    const next = Math.min(start + digits.length, boxes.length - 1);
    boxes[next].focus();
    sync();
  };

  boxes.forEach((box, i) => {
    box.addEventListener('input', () => {
      const digits = box.value.replace(/\D/g, '');
      if (digits.length > 1) { box.value = ''; fill(digits.slice(0, 6 - i), i); return; }  // gõ nhanh / tự điền SMS
      box.value = digits;
      boxWrap.classList.remove('otp-error');
      if (digits && i < boxes.length - 1) boxes[i + 1].focus();
      sync();
    });
    box.addEventListener('keydown', (e) => {
      if (e.key === 'Backspace' && !box.value && i > 0) { boxes[i - 1].value = ''; boxes[i - 1].focus(); e.preventDefault(); }
      if (e.key === 'ArrowLeft' && i > 0) boxes[i - 1].focus();
      if (e.key === 'ArrowRight' && i < boxes.length - 1) boxes[i + 1].focus();
    });
    box.addEventListener('paste', (e) => {
      const digits = (e.clipboardData?.getData('text') || '').replace(/\D/g, '').slice(0, 6);
      if (!digits) return;
      e.preventDefault();
      boxes.forEach((b) => { b.value = ''; });
      fill(digits, 0);
    });
    box.addEventListener('focus', () => box.select());
  });
  form.addEventListener('submit', (e) => {
    hidden.value = value();
    if (hidden.value.length !== 6) {
      e.preventDefault();
      boxWrap.classList.remove('otp-error');
      void boxWrap.offsetWidth;  // chạy lại hiệu ứng rung
      boxWrap.classList.add('otp-error');
      toast('Vui lòng nhập đủ 6 chữ số của mã xác thực.', 'warning');
      boxes.find((b) => !b.value)?.focus();
    }
  });
  boxes[0].focus();
}

// ---------- Nút "Gửi lại mã": đếm ngược theo server, gửi bằng AJAX ----------
const resendForm = document.querySelector('[data-resend-form]');
const resendBtn = resendForm?.querySelector('[data-resend]');
let timer = null;

function countdown(seconds) {
  if (!resendBtn) return;
  clearInterval(timer);
  let left = Math.max(0, Math.ceil(Number(seconds) || 0));
  const render = () => {
    resendBtn.disabled = left > 0;
    resendBtn.textContent = left > 0 ? `Gửi lại mã (${left}s)` : 'Gửi lại mã';
  };
  render();
  if (left > 0) {
    timer = setInterval(() => { left -= 1; render(); if (left <= 0) clearInterval(timer); }, 1000);
  }
}

if (resendForm && resendBtn) {
  countdown(resendBtn.dataset.cooldown);
  resendForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (resendBtn.disabled) return;
    resendBtn.disabled = true;
    resendBtn.textContent = 'Đang gửi...';
    try {
      const res = await apiFetch(resendForm.action, { method: 'POST', silent: true });
      toast(res.message, 'success');
      boxes.forEach((b) => { b.value = ''; });
      form?.querySelector('[data-otp-error]')?.remove();
      boxWrap?.classList.remove('otp-error');
      boxes[0]?.focus();
      countdown(res.data?.cooldown || 60);
    } catch (err) {
      toast(err?.data?.message || 'Không gửi lại được mã, vui lòng thử lại.', 'error');
      countdown(err?.data?.cooldown || 0);
    }
  });
}
