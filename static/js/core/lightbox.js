// Lightbox xem ảnh/video của một đánh giá: bấm ô nhỏ [data-lightbox-item] trong [data-lightbox-group] để mở.
// Chuyển trái/phải (nút, phím ←/→, vuốt), đóng bằng Esc / nút ✕ / bấm nền / vuốt xuống. Video không tự phát.
let box = null;
let items = [];
let index = 0;
let lastFocus = null;

function build() {
  box = document.createElement('div');
  box.className = 'fixed inset-0 z-[120] flex items-center justify-center bg-black/90';
  box.hidden = true;
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-modal', 'true');
  box.setAttribute('aria-label', 'Xem ảnh/video đánh giá');
  box.innerHTML = `
    <div class="flex h-full w-full items-center justify-center p-4 sm:p-12" data-lb-stage></div>
    <button type="button" class="absolute right-3 top-3 flex h-11 w-11 items-center justify-center rounded-full bg-white/10 text-2xl text-white hover:bg-white/20" data-lb-close aria-label="Đóng">✕</button>
    <button type="button" class="absolute left-2 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full bg-white/10 text-2xl text-white hover:bg-white/20" data-lb-prev aria-label="Ảnh trước">‹</button>
    <button type="button" class="absolute right-2 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full bg-white/10 text-2xl text-white hover:bg-white/20" data-lb-next aria-label="Ảnh sau">›</button>
    <p class="absolute bottom-4 left-1/2 -translate-x-1/2 rounded-full bg-white/10 px-3 py-1 text-sm text-white" data-lb-count></p>`;
  document.body.appendChild(box);
  box.addEventListener('click', (e) => {
    if (e.target.closest('[data-lb-close]') || e.target === box || e.target.matches('[data-lb-stage]')) close();
    else if (e.target.closest('[data-lb-prev]')) show(index - 1);
    else if (e.target.closest('[data-lb-next]')) show(index + 1);
  });
  let sx = 0;
  let sy = 0;
  box.addEventListener('touchstart', (e) => { sx = e.touches[0].clientX; sy = e.touches[0].clientY; }, { passive: true });
  box.addEventListener('touchend', (e) => {
    const dx = e.changedTouches[0].clientX - sx;
    const dy = e.changedTouches[0].clientY - sy;
    if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy)) show(index + (dx < 0 ? 1 : -1));
    else if (dy > 80) close();
  });
}

function show(i) {
  index = (i + items.length) % items.length;
  const item = items[index];
  const stage = box.querySelector('[data-lb-stage]');
  stage.querySelectorAll('video').forEach((v) => v.pause());
  stage.replaceChildren();
  let node;
  if (item.dataset.type === 'video') {
    node = document.createElement('video');
    node.controls = true;
    node.preload = 'metadata';
    node.playsInline = true;
  } else {
    node = document.createElement('img');
    node.alt = `Ảnh ${index + 1}`;
  }
  node.src = item.dataset.src;
  node.className = 'max-h-full max-w-full rounded-lg object-contain';
  stage.appendChild(node);
  box.querySelector('[data-lb-count]').textContent = `${index + 1} / ${items.length}`;
  const many = items.length > 1;
  box.querySelector('[data-lb-prev]').hidden = !many;
  box.querySelector('[data-lb-next]').hidden = !many;
}

function close() {
  box.querySelectorAll('video').forEach((v) => v.pause());
  box.hidden = true;
  document.body.classList.remove('overflow-hidden');
  lastFocus?.focus();
}

document.addEventListener('click', (e) => {
  const trigger = e.target.closest('[data-lightbox-item]');
  if (!trigger) return;
  e.preventDefault();
  if (!box) build();
  const group = trigger.closest('[data-lightbox-group]');
  items = group ? [...group.querySelectorAll('[data-lightbox-item]')] : [trigger];
  lastFocus = trigger;
  box.hidden = false;
  document.body.classList.add('overflow-hidden');
  show(items.indexOf(trigger));
  box.querySelector('[data-lb-close]').focus();
});

document.addEventListener('keydown', (e) => {
  if (!box || box.hidden) return;
  if (e.key === 'Escape') { e.stopPropagation(); close(); }
  if (e.key === 'ArrowLeft') show(index - 1);
  if (e.key === 'ArrowRight') show(index + 1);
}, true);
