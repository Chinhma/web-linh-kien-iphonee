// Form banner: chọn Ảnh/Video thì chỉ hiện ô upload của loại đó; xem trước trực tiếp (chọn file là hiện ngay,
// gõ tiêu đề/mô tả/nút đến đâu đổi đến đó, đổi vị trí chữ / lớp phủ). Kiểm tra sớm dung lượng & định dạng ở trình duyệt
// (server vẫn kiểm tra lại đầy đủ).
const form = document.querySelector('[data-banner-form]');

if (form) {
  const $ = (sel) => form.querySelector(sel);
  const field = (name) => form.elements[name];
  const box = $('[data-pv-box]');
  const frame = $('[data-pv-frame]');
  const img = $('[data-pv-image]');
  const video = $('[data-pv-video]');
  const empty = $('[data-pv-empty]');
  const overlay = $('[data-pv-overlay]');
  const grid = $('[data-pv-grid]');
  const textBox = $('[data-pv-text]');
  const pvTitle = $('[data-pv-title]');
  const pvSubtitle = $('[data-pv-subtitle]');
  const pvButton = $('[data-pv-button]');

  const LIMITS = {
    image: { max: 5 * 1024 * 1024, ext: ['jpg', 'jpeg', 'png', 'webp'], label: 'ảnh', size: '5 MB' },
    video: { max: 20 * 1024 * 1024, ext: ['mp4', 'webm'], label: 'video', size: '20 MB' },
  };
  const KIND = { image: 'image', image_mobile: 'image', video_poster: 'image', video: 'video' };

  // URL hiện tại của từng file (file đã lưu, hoặc file vừa chọn – blob:)
  const urls = {
    image: box.dataset.imageUrl, image_mobile: box.dataset.imageMobileUrl,
    video: box.dataset.videoUrl, video_poster: box.dataset.posterUrl,
  };
  let device = 'desktop';

  const mediaType = () => form.querySelector('input[name="media_type"]:checked')?.value || 'image';
  const position = () => form.querySelector('input[name="text_position"]:checked')?.value || 'left';

  function showGroups() {
    const type = mediaType();
    form.querySelectorAll('[data-media-group]').forEach((g) => { g.hidden = g.dataset.mediaGroup !== type; });
  }

  function renderMedia() {
    const type = mediaType();
    const imageUrl = device === 'mobile' && urls.image_mobile ? urls.image_mobile : urls.image;
    img.classList.add('hidden');
    video.classList.add('hidden');
    if (type === 'video' && urls.video) {
      if (video.dataset.src !== urls.video) {
        video.src = urls.video;
        video.dataset.src = urls.video;
      }
      video.poster = urls.video_poster || '';
      video.classList.remove('hidden');
      video.play().catch(() => {});
    } else if (type === 'image' && imageUrl) {
      img.src = imageUrl;
      img.classList.remove('hidden');
      video.pause();
    } else {
      video.pause();
    }
    const hasMedia = (type === 'video' && urls.video) || (type === 'image' && imageUrl);
    empty.classList.toggle('hidden', !!hasMedia);
    empty.classList.toggle('flex', !hasMedia);
    // Ảnh: giữ tỉ lệ 8:3 trên máy tính như trang chủ
    box.classList.toggle('md:aspect-[8/3]', type === 'image' && device === 'desktop');
  }

  function renderText() {
    const title = field('title').value.trim();
    const subtitle = field('subtitle').value.trim();
    const buttonText = field('button_text').value.trim();
    const buttonUrl = field('button_url').value.trim();
    pvTitle.textContent = title;             // textContent: không chèn HTML
    pvTitle.hidden = !title;
    pvSubtitle.textContent = subtitle;
    pvSubtitle.hidden = !subtitle;
    pvButton.textContent = buttonText;
    pvButton.hidden = !(buttonText && buttonUrl);
    grid.hidden = !(title || subtitle || (buttonText && buttonUrl));

    const pos = position();
    const desktop = device === 'desktop';
    pvTitle.classList.toggle('md:text-4xl', desktop);  // xem trước "Điện thoại": cỡ chữ như màn hình nhỏ
    box.classList.toggle('md:min-h-[296px]', desktop);
    grid.className = `relative grid w-full items-center gap-6 p-6 pb-12 text-white${desktop ? ' md:p-14' : ''}${pos === 'center' ? ' text-center' : (desktop ? ' md:grid-cols-2' : '')}`;
    textBox.className = pos === 'right' && desktop ? 'md:col-start-2' : (pos === 'center' ? 'mx-auto max-w-2xl' : '');
    pvSubtitle.classList.toggle('mx-auto', pos === 'center');
    overlay.className = 'pointer-events-none absolute inset-0';
    if (field('overlay').checked) {
      overlay.classList.add(...(pos === 'center' ? ['bg-[#0F172A]/60']
        : [pos === 'right' ? 'bg-gradient-to-l' : 'bg-gradient-to-r', 'from-[#0F172A]/90', 'via-[#0F172A]/50', 'to-transparent']));
    }
  }

  function setWarning(name, text) {
    const el = form.querySelector(`[data-file-warning="${name}"]`);
    if (!el) return;
    el.textContent = text;
    el.classList.toggle('hidden', !text);
  }

  // Chọn file: kiểm tra sớm + hiện xem trước ngay (chưa cần lưu)
  Object.keys(KIND).forEach((name) => {
    const input = field(name);
    if (!input) return;
    input.addEventListener('change', () => {
      const file = input.files?.[0];
      setWarning(name, '');
      if (!file) return;
      const rule = LIMITS[KIND[name]];
      const ext = (file.name.split('.').pop() || '').toLowerCase();
      if (!rule.ext.includes(ext)) {
        setWarning(name, `Định dạng .${ext} không hợp lệ – chỉ nhận ${rule.ext.join(', ')}.`);
        return;
      }
      if (file.size > rule.max) {
        setWarning(name, `File ${(file.size / 1024 / 1024).toFixed(1)} MB vượt quá ${rule.size} – máy chủ sẽ từ chối.`);
        return;
      }
      if (urls[name]?.startsWith('blob:')) URL.revokeObjectURL(urls[name]);
      urls[name] = URL.createObjectURL(file);
      if (name === 'image') {  // cảnh báo tỉ lệ (không chặn)
        const probe = new Image();
        probe.onload = () => {
          const ratio = probe.naturalWidth / probe.naturalHeight;
          if (Math.abs(ratio - 8 / 3) / (8 / 3) > 0.15 || probe.naturalWidth < 1200) {
            setWarning(name, `Ảnh ${probe.naturalWidth}×${probe.naturalHeight}px – khuyến nghị 1920×720 (8:3), ảnh có thể bị cắt hoặc mờ.`);
          }
        };
        probe.src = urls[name];
      }
      renderMedia();
    });
    // Tick "Xóa" file hiện tại -> bỏ khỏi xem trước
    const clear = form.querySelector(`input[name="${name}-clear"]`);
    clear?.addEventListener('change', () => {
      if (clear.checked) urls[name] = '';
      renderMedia();
    });
  });

  form.querySelectorAll('input[name="media_type"]').forEach((r) => r.addEventListener('change', () => { showGroups(); renderMedia(); }));
  form.querySelectorAll('input[name="text_position"]').forEach((r) => r.addEventListener('change', renderText));
  ['title', 'subtitle', 'button_text', 'button_url'].forEach((n) => field(n)?.addEventListener('input', renderText));
  field('overlay')?.addEventListener('change', renderText);

  // Xem trước dạng máy tính / điện thoại (điện thoại dùng ảnh riêng nếu có)
  form.querySelectorAll('[data-pv-device]').forEach((btn) => btn.addEventListener('click', () => {
    device = btn.dataset.pvDevice;
    form.querySelectorAll('[data-pv-device]').forEach((b) => {
      const on = b === btn;
      b.setAttribute('aria-pressed', String(on));
      b.classList.toggle('bg-primary', on);
      b.classList.toggle('text-white', on);
      b.classList.toggle('text-muted', !on);
    });
    frame.style.maxWidth = device === 'mobile' ? '390px' : '';
    renderMedia();
    renderText();
  }));

  showGroups();
  renderMedia();
  renderText();
}
