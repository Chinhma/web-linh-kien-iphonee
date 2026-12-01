// Modal viết / sửa đánh giá: chọn sao (kèm chữ), đếm ký tự, thêm ảnh/video (chọn nhiều, kéo thả, xem trước, bỏ từng tệp),
// kiểm tra tệp ngay ở trình duyệt, gửi bằng XHR để có thanh tiến trình. Server vẫn kiểm tra lại toàn bộ.
import { getCookie } from '../core/api.js';
import { closeModal, openLoginModal, openModal } from '../core/modal.js';
import { toast } from '../core/toast.js';
import { escapeHtml, refreshIcons } from '../core/utils.js';

const modal = document.getElementById('review-modal');
const LABELS = { 1: 'Rất tệ', 2: 'Tệ', 3: 'Bình thường', 4: 'Tốt', 5: 'Tuyệt vời' };
const MAX_IMAGES = 5;
const MAX_IMAGE_MB = 5;
const MAX_VIDEO_MB = 20;
const MAX_VIDEO_SECONDS = 30;
const IMAGE_TYPES = ['image/jpeg', 'image/png', 'image/webp', 'image/heic', 'image/heif'];
const IMAGE_EXT = /\.(jpe?g|png|webp|heic|heif)$/i;
const VIDEO_TYPES = ['video/mp4', 'video/webm', 'video/quicktime'];
const VIDEO_EXT = /\.(mp4|webm|mov)$/i;

if (modal) {
  const form = modal.querySelector('[data-review-form]');
  const content = form.querySelector('[data-review-content]');
  const counter = form.querySelector('[data-char-count]');
  const starText = form.querySelector('[data-star-text]');
  const previews = form.querySelector('[data-previews]');
  const submitBtn = form.querySelector('[data-review-submit]');
  const editData = JSON.parse(document.getElementById('review-edit-data')?.textContent || '{}');
  let files = [];        // tệp mới: {kind, file, url, duration}
  let existing = [];     // ảnh/video đã có (khi sửa): {id, type, url, thumb}
  let removed = new Set();
  let mode = 'create';
  let opener = null;

  const showError = (field, message) => {
    const node = form.querySelector(`[data-error="${field}"]`);
    if (!node) return;
    node.textContent = message || '';
    node.hidden = !message;
  };
  const clearErrors = () => form.querySelectorAll('[data-error]').forEach((n) => { n.hidden = true; });
  const rating = () => Number(form.querySelector('input[name="rating"]:checked')?.value || 0);

  // ---------- sao
  const paintStars = (value) => {
    form.querySelectorAll('[data-star]').forEach((label) => {
      label.querySelector('svg').classList.toggle('text-amber-400', Number(label.dataset.star) <= value);
      label.querySelector('svg').classList.toggle('text-slate-200', Number(label.dataset.star) > value);
    });
    starText.textContent = value ? LABELS[value] : '';
  };
  form.querySelectorAll('[data-star]').forEach((label) => {
    label.addEventListener('mouseenter', () => paintStars(Number(label.dataset.star)));
    label.addEventListener('mouseleave', () => paintStars(rating()));
    label.querySelector('input').addEventListener('change', () => { paintStars(rating()); showError('rating', ''); });
  });

  // ---------- nội dung
  const updateCount = () => {
    const n = content.value.trim().length;
    counter.textContent = `${content.value.length}/1000`;
    counter.classList.toggle('text-danger', n > 1000);
  };
  content.addEventListener('input', () => { updateCount(); showError('content', ''); });

  // ---------- ảnh / video
  const counts = () => ({
    images: files.filter((f) => f.kind === 'image').length + existing.filter((m) => m.type === 'image' && !removed.has(m.id)).length,
    videos: files.filter((f) => f.kind === 'video').length + existing.filter((m) => m.type === 'video' && !removed.has(m.id)).length,
  });
  const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`;

  function renderPreviews() {
    previews.replaceChildren();
    const tile = (inner, onRemove, label) => {
      const li = document.createElement('li');
      li.className = 'relative aspect-square overflow-hidden rounded-lg border border-border bg-slate-900';
      li.innerHTML = inner;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'absolute right-1 top-1 flex h-7 w-7 items-center justify-center rounded-full bg-black/60 text-white hover:bg-black/80';
      btn.setAttribute('aria-label', `Bỏ ${label}`);
      btn.textContent = '✕';
      btn.addEventListener('click', onRemove);
      li.appendChild(btn);
      previews.appendChild(li);
    };
    existing.filter((m) => !removed.has(m.id)).forEach((m) => {
      const img = m.type === 'video'
        ? `${m.thumb ? `<img src="${escapeHtml(m.thumb)}" class="h-full w-full object-cover opacity-80" alt="">` : ''}<span class="absolute inset-0 flex items-center justify-center text-2xl text-white">▶</span>`
        : `<img src="${escapeHtml(m.thumb || m.url)}" class="h-full w-full object-cover" alt="">`;
      tile(img, () => { removed.add(m.id); renderPreviews(); }, m.type === 'video' ? 'video' : 'ảnh');
    });
    files.forEach((f, i) => {
      const inner = f.kind === 'video'
        ? `<video src="${f.url}" class="h-full w-full object-cover" muted playsinline preload="metadata"></video><span class="absolute inset-0 flex items-center justify-center text-2xl text-white">▶</span>${f.duration ? `<span class="absolute bottom-1 left-1 rounded bg-black/60 px-1 text-[10px] text-white">${mmss(f.duration)}</span>` : ''}`
        : `<img src="${f.url}" class="h-full w-full object-cover" alt="">`;
      tile(inner, () => { URL.revokeObjectURL(f.url); files.splice(i, 1); renderPreviews(); }, f.kind === 'video' ? 'video' : 'ảnh');
    });
  }

  const videoDuration = (url) => new Promise((resolve) => {
    const v = document.createElement('video');
    v.preload = 'metadata';
    v.onloadedmetadata = () => resolve(Number.isFinite(v.duration) ? v.duration : null);
    v.onerror = () => resolve(null);  // trình duyệt không đọc được (vd .mov) -> để server kiểm tra
    v.src = url;
  });

  async function addFiles(list, forced) {
    const errors = [];
    for (const file of list) {
      const isVideo = forced === 'video' || (!forced && (VIDEO_TYPES.includes(file.type) || VIDEO_EXT.test(file.name)));
      const c = counts();
      if (!isVideo) {
        if (!IMAGE_TYPES.includes(file.type) && !IMAGE_EXT.test(file.name)) { errors.push(`"${file.name}" không phải ảnh JPG, PNG hoặc WEBP.`); continue; }
        if (file.size > MAX_IMAGE_MB * 1024 * 1024) { errors.push(`Ảnh "${file.name}" quá ${MAX_IMAGE_MB} MB.`); continue; }
        if (c.images >= MAX_IMAGES) { errors.push(`Tối đa ${MAX_IMAGES} ảnh cho mỗi đánh giá.`); break; }
        files.push({ kind: 'image', file, url: URL.createObjectURL(file) });
      } else {
        if (!VIDEO_TYPES.includes(file.type) && !VIDEO_EXT.test(file.name)) { errors.push(`"${file.name}" không phải video MP4, WEBM hoặc MOV.`); continue; }
        if (file.size > MAX_VIDEO_MB * 1024 * 1024) { errors.push(`Video "${file.name}" quá ${MAX_VIDEO_MB} MB.`); continue; }
        if (c.videos >= 1) { errors.push('Mỗi đánh giá chỉ được 1 video.'); continue; }
        const url = URL.createObjectURL(file);
        const duration = await videoDuration(url);
        if (duration && duration > MAX_VIDEO_SECONDS + 0.5) {
          URL.revokeObjectURL(url);
          errors.push(`Video "${file.name}" dài ${Math.round(duration)} giây, tối đa ${MAX_VIDEO_SECONDS} giây.`);
          continue;
        }
        files.push({ kind: 'video', file, url, duration });
      }
    }
    showError('media', errors.join(' '));
    renderPreviews();
  }

  form.querySelectorAll('[data-pick]').forEach((b) => b.addEventListener('click', () => form.querySelector(`[data-file-input="${b.dataset.pick}"]`).click()));
  form.querySelectorAll('[data-file-input]').forEach((input) => input.addEventListener('change', () => {
    addFiles([...input.files], input.dataset.fileInput);
    input.value = '';
  }));
  const zone = form.querySelector('[data-dropzone]');
  ['dragenter', 'dragover'].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.add('is-drag'); }));
  ['dragleave', 'drop'].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.remove('is-drag'); }));
  zone.addEventListener('drop', (e) => addFiles([...(e.dataTransfer?.files || [])]));

  // ---------- mở modal
  function reset() {
    form.reset();
    files.forEach((f) => URL.revokeObjectURL(f.url));
    files = [];
    existing = [];
    removed = new Set();
    clearErrors();
    paintStars(0);
    updateCount();
    renderPreviews();
    form.querySelector('[data-progress-wrap]').hidden = true;
  }

  document.addEventListener('click', (e) => {
    const create = e.target.closest('[data-review-item]');
    const edit = e.target.closest('[data-review-edit]');
    if (!create && !edit) return;
    e.preventDefault();
    reset();
    opener = create || edit;
    mode = create ? 'create' : 'edit';
    form.querySelector('[data-review-product]').textContent = opener.dataset.reviewName || '';
    form.querySelector('[data-review-variant]').textContent = opener.dataset.reviewVariant || '';
    form.querySelector('[data-edit-note]').classList.toggle('hidden', mode !== 'edit');
    form.querySelector('[data-review-heading]').textContent = mode === 'edit' ? 'Sửa đánh giá' : 'Đánh giá sản phẩm';
    submitBtn.textContent = mode === 'edit' ? 'Lưu chỉnh sửa' : 'Gửi đánh giá';
    if (mode === 'create') {
      form.action = form.dataset.createUrl;
      form.querySelector('[data-review-input]').value = opener.dataset.reviewItem;
    } else {
      const data = editData[opener.dataset.reviewEdit];
      form.action = `/danh-gia/${opener.dataset.reviewEdit}/sua/`;
      form.querySelector(`input[name="rating"][value="${data.rating}"]`).checked = true;
      paintStars(data.rating);
      content.value = data.content;
      updateCount();
      existing = data.media;
      renderPreviews();
    }
    openModal('review-modal');
    refreshIcons();
  });

  // ---------- gửi
  function markReviewed(data) {
    // Nút "Đánh giá" ở chi tiết đơn / trang sản phẩm -> "Xem đánh giá · Chờ duyệt"
    document.querySelectorAll(`[data-review-item="${data.order_item_id}"]`).forEach((btn) => {
      const a = document.createElement('a');
      a.href = data.url;
      a.className = 'badge-warning min-h-[36px] px-3';
      a.textContent = `Xem đánh giá · ${data.status_label}`;
      btn.replaceWith(a);
    });
  }

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    clearErrors();
    let bad = false;
    if (!rating()) { showError('rating', 'Vui lòng chọn số sao.'); bad = true; }
    const len = content.value.trim().length;
    if (len > 1000) { showError('content', 'Nội dung đánh giá tối đa 1000 ký tự.'); bad = true; }
    if (bad) return;
    const body = new FormData(form);
    files.forEach((f) => body.append(f.kind === 'video' ? 'videos' : 'images', f.file, f.file.name));
    removed.forEach((id) => body.append('remove_media', id));
    const xhr = new XMLHttpRequest();
    const wrap = form.querySelector('[data-progress-wrap]');
    const bar = form.querySelector('[data-progress]');
    const text = form.querySelector('[data-progress-text]');
    submitBtn.disabled = true;
    wrap.hidden = !files.length;
    bar.style.width = '0%';
    xhr.upload.onprogress = (ev) => {
      if (!ev.lengthComputable) return;
      const pct = Math.round((ev.loaded / ev.total) * 100);
      bar.style.width = `${pct}%`;
      text.textContent = pct < 100 ? `Đang tải lên… ${pct}%` : 'Đang xử lý ảnh/video…';
    };
    xhr.onload = () => {
      submitBtn.disabled = false;
      let res = {};
      try { res = JSON.parse(xhr.responseText); } catch (err) { res = { ok: false, message: 'Phản hồi không hợp lệ, vui lòng thử lại.' }; }
      if (xhr.status === 401) { closeModal(modal); openLoginModal(); return; }
      if (!res.ok) {
        wrap.hidden = true;
        const field = Object.keys(res.errors || {})[0];
        showError({ rating: 'rating', content: 'content', images: 'media', videos: 'media' }[field] || 'form', res.message);
        return;
      }
      closeModal(modal);
      if (mode === 'edit') { window.location.reload(); return; }
      toast(res.message, 'success');
      markReviewed(res.data);
      if (document.querySelector('[data-reload-after-review]')) setTimeout(() => window.location.reload(), 1200);
    };
    xhr.onerror = () => {
      submitBtn.disabled = false;
      wrap.hidden = true;
      showError('form', 'Không thể kết nối máy chủ. Vui lòng kiểm tra mạng và thử lại.');
    };
    xhr.open('POST', form.action);
    xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
    xhr.setRequestHeader('X-CSRFToken', getCookie('csrftoken'));
    xhr.setRequestHeader('Accept', 'application/json');
    xhr.send(body);
  });
}
