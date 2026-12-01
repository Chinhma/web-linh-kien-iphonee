// Trang sản phẩm – khối đánh giá: lọc theo sao / có ảnh-video, sắp xếp, "Xem thêm" (AJAX), nút "Hữu ích", lightbox.
import '../core/lightbox.js';
import { apiFetch } from '../core/api.js';
import { refreshIcons } from '../core/utils.js';

const root = document.querySelector('[data-reviews]');
const list = root?.querySelector('[data-review-list]');
if (root && list) {
  const more = root.querySelector('[data-review-more]');
  const empty = root.querySelector('[data-review-empty]');
  const sortSelect = root.querySelector('[data-review-sort]');
  const state = { filter: 'all', sort: 'new', page: 1 };

  const query = () => {
    const p = new URLSearchParams({ sort: state.sort, page: state.page });
    if (state.filter === 'media') p.set('media', '1');
    else if (state.filter !== 'all') p.set('sao', state.filter);
    return p.toString();
  };

  async function load(append = false) {
    list.classList.add('opacity-50');
    more.disabled = true;
    try {
      const { data } = await apiFetch(`${root.dataset.api}?${query()}`);
      if (append) list.insertAdjacentHTML('beforeend', data.html);
      else list.innerHTML = data.html;
      more.classList.toggle('hidden', !data.has_more);
      empty.classList.toggle('hidden', !!list.children.length);
      refreshIcons();
    } catch (e) { /* apiFetch đã báo lỗi */ } finally {
      list.classList.remove('opacity-50');
      more.disabled = false;
    }
  }

  const setFilter = (value) => {
    state.filter = value;
    state.page = 1;
    root.querySelectorAll('[data-filter]').forEach((b) => b.classList.toggle('is-active', b.dataset.filter === value));
    load();
  };
  root.querySelectorAll('[data-filter]').forEach((b) => b.addEventListener('click', () => setFilter(b.dataset.filter)));
  root.querySelectorAll('[data-filter-star]').forEach((b) => b.addEventListener('click', () => {
    setFilter(b.dataset.filterStar);
    root.querySelector('[role=toolbar]')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }));
  sortSelect.addEventListener('change', () => { state.sort = sortSelect.value; state.page = 1; load(); });
  more.addEventListener('click', () => { state.page += 1; load(true); });

  // "Hữu ích": bấm lần 2 để bỏ
  list.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-helpful]');
    if (!btn) return;
    btn.disabled = true;
    try {
      const { data } = await apiFetch(btn.dataset.helpful, { method: 'POST' });
      btn.setAttribute('aria-pressed', data.voted ? 'true' : 'false');
      btn.querySelector('[data-helpful-count]').textContent = data.count;
    } catch (err) { /* 401 -> modal đăng nhập; lỗi khác đã báo */ } finally { btn.disabled = false; }
  });
}
