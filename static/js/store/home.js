// Trang chủ: slider banner (ảnh / video) đọc từ DB.
// - Slide ảnh tự chuyển sau 5 giây; slide video giữ đến hết 1 vòng video (tối đa 15 giây).
// - Chỉ phát video của slide đang hiện, slide khác pause.
// - Mũi tên trái/phải, chấm điều hướng, vuốt trên điện thoại, dừng tự chuyển khi rê chuột / focus vào banner.
const IMAGE_MS = 5000;
const VIDEO_MAX_MS = 15000;
const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function playSafe(video) {
  if (!video) return;
  const p = video.play();
  if (p && typeof p.catch === 'function') p.catch(() => { /* trình duyệt chặn tự phát: giữ ảnh poster */ });
}

document.querySelectorAll('[data-slider]').forEach((slider) => {
  const track = slider.querySelector('[data-slider-track]');
  if (!track) return;
  const slides = [...track.children];
  const dots = [...slider.querySelectorAll('[data-slider-dots] button')];
  const videoOf = (slide) => slide?.querySelector('[data-slide-video]');
  const total = slides.length;
  let index = 0;
  let timer = null;
  let paused = false;

  const setVisibility = () => {
    slides.forEach((slide, n) => {
      const active = n === index;
      slide.setAttribute('aria-hidden', String(!active));
      slide.inert = !active;  // không tab được vào nút của slide đang ẩn
      const video = videoOf(slide);
      if (!video) return;
      if (active) playSafe(video);
      else video.pause();
    });
    dots.forEach((d, n) => {
      d.classList.toggle('is-active', n === index);
      d.setAttribute('aria-current', n === index ? 'true' : 'false');
    });
  };

  const durationMs = () => {
    const video = videoOf(slides[index]);
    if (!video) return IMAGE_MS;
    const d = video.duration;
    return Number.isFinite(d) && d > 0 ? Math.min(d * 1000, VIDEO_MAX_MS) : VIDEO_MAX_MS;
  };

  const schedule = () => {
    clearTimeout(timer);
    if (paused || reduceMotion || total < 2) return;
    const video = videoOf(slides[index]);
    if (video && !(video.duration > 0)) {  // chưa có metadata: chờ biết thời lượng rồi hẹn giờ
      video.addEventListener('loadedmetadata', schedule, { once: true });
    }
    timer = setTimeout(() => go(index + 1), durationMs());
  };

  const go = (i) => {
    index = (i + total) % total;
    track.style.transform = `translateX(-${index * 100}%)`;
    const video = videoOf(slides[index]);
    if (video) { try { video.currentTime = 0; } catch (e) { /* bỏ qua */ } }
    setVisibility();
    schedule();
  };

  if (total < 2) {  // 1 banner: không chấm / mũi tên / tự chuyển, chỉ phát video nếu có
    setVisibility();
    return;
  }

  slider.querySelector('[data-slider-prev]')?.addEventListener('click', () => go(index - 1));
  slider.querySelector('[data-slider-next]')?.addEventListener('click', () => go(index + 1));
  dots.forEach((d, n) => d.addEventListener('click', () => go(n)));

  // Dừng tự chuyển khi rê chuột / focus bàn phím vào banner
  const pause = () => { paused = true; clearTimeout(timer); };
  const resume = () => { paused = false; schedule(); };
  slider.addEventListener('mouseenter', pause);
  slider.addEventListener('mouseleave', resume);
  slider.addEventListener('focusin', pause);
  slider.addEventListener('focusout', (e) => { if (!slider.contains(e.relatedTarget)) resume(); });

  // Vuốt trên điện thoại
  let startX = null;
  let startY = null;
  track.addEventListener('touchstart', (e) => { startX = e.touches[0].clientX; startY = e.touches[0].clientY; }, { passive: true });
  track.addEventListener('touchend', (e) => {
    if (startX === null) return;
    const dx = e.changedTouches[0].clientX - startX;
    const dy = e.changedTouches[0].clientY - startY;
    if (Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy)) go(index + (dx < 0 ? 1 : -1));
    startX = null;
  });

  // Chuyển tab khác thì dừng video, quay lại thì phát tiếp
  document.addEventListener('visibilitychange', () => {
    const video = videoOf(slides[index]);
    if (document.hidden) { video?.pause(); clearTimeout(timer); } else { if (video) playSafe(video); schedule(); }
  });

  go(0);
});
