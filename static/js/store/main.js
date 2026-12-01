// Script chung cho mọi trang khách hàng: header, tìm kiếm gợi ý, thêm giỏ, yêu thích, newsletter.
import { apiFetch } from '../core/api.js';
import { initConfirmForms, initModals, openLoginModal } from '../core/modal.js';
import { toast } from '../core/toast.js';
import { debounce, el, formatVnd, refreshIcons, setLoading, updateCounters } from '../core/utils.js';

const IP = window.IPARTS || {};
const PENDING_KEY = 'iparts_pending_action';

// ---------- Django messages -> toast ----------
function flushMessages() {
  const node = document.getElementById('django-messages');
  if (!node) return;
  JSON.parse(node.textContent || '[]').forEach((m) => toast(m.message, m.level));
}

// ---------- Header ----------
function initAdminToolbar() {
  const bar = document.querySelector('[data-admin-toolbar]');
  if (!bar) return;
  const KEY = 'iparts_admin_toolbar_collapsed';
  const text = bar.querySelector('[data-admin-toolbar-text]');
  const btn = bar.querySelector('[data-admin-toolbar-toggle]');
  const apply = (collapsed) => {
    text.hidden = collapsed;
    btn.style.transform = collapsed ? 'rotate(180deg)' : '';
    btn.setAttribute('aria-label', collapsed ? 'Mở rộng thanh quản trị' : 'Thu gọn thanh quản trị');
  };
  apply(localStorage.getItem(KEY) === '1');
  btn.addEventListener('click', () => {
    const collapsed = !text.hidden;
    localStorage.setItem(KEY, collapsed ? '1' : '0');
    apply(collapsed);
  });
}

function initHeader() {
  const header = document.getElementById('site-header');
  if (header) {
    const onScroll = () => header.classList.toggle('shadow-card-hover', window.scrollY > 8);
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
  }
  const bar = document.getElementById('announcement-bar');
  if (bar) {
    const key = 'iparts_announcement_' + (bar.dataset.hash || '');
    if (localStorage.getItem(key)) bar.remove();
    bar.querySelector('[data-close]')?.addEventListener('click', () => {
      localStorage.setItem(key, '1');
      bar.remove();
    });
  }
  // Dropdown (tài khoản, mega menu)
  document.querySelectorAll('[data-dropdown]').forEach((wrap) => {
    const trigger = wrap.querySelector('[data-dropdown-trigger]');
    const menu = wrap.querySelector('[data-dropdown-menu]');
    trigger?.addEventListener('click', (e) => {
      e.stopPropagation();
      const willOpen = menu.hidden;
      document.querySelectorAll('[data-dropdown-menu]').forEach((m) => { m.hidden = true; });
      menu.hidden = !willOpen;
      trigger.setAttribute('aria-expanded', String(willOpen));
    });
  });
  document.addEventListener('click', (e) => {
    if (!e.target.closest('[data-dropdown]')) document.querySelectorAll('[data-dropdown-menu]').forEach((m) => { m.hidden = true; });
  });
  // Drawer: menu trượt trái + bảng lọc trượt từ dưới. Nền mờ, bấm ra ngoài / ✕ / Esc để đóng, khoá cuộn trang.
  let drawerOpener = null;
  const closeDrawer = (drawer) => {
    if (!drawer || drawer.hidden) return;
    drawer.hidden = true;
    document.body.classList.remove('overflow-hidden');
    document.querySelectorAll(`[data-drawer-open="${drawer.id}"]`).forEach((b) => b.setAttribute('aria-expanded', 'false'));
    drawerOpener?.focus({ preventScroll: true });
  };
  document.querySelectorAll('[data-drawer-open]').forEach((btn) => btn.addEventListener('click', () => {
    const drawer = document.getElementById(btn.dataset.drawerOpen);
    if (!drawer) return;
    drawerOpener = btn;
    drawer.hidden = false;
    document.body.classList.add('overflow-hidden');
    btn.setAttribute('aria-expanded', 'true');
    drawer.querySelector('[data-drawer-close]')?.focus({ preventScroll: true });
  }));
  document.querySelectorAll('[data-drawer]').forEach((drawer) => drawer.addEventListener('click', (e) => {
    if (e.target === drawer || e.target.closest('[data-drawer-close]')) closeDrawer(drawer);
  }));
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') document.querySelectorAll('[data-drawer]:not([hidden])').forEach(closeDrawer);
  });
}

// ---------- Thanh dính đáy (mua hàng / thanh toán) ----------
// Ghi chiều cao thật vào --bottom-bar-h: nút chat nổi né lên trên, cuối trang chừa đủ chỗ (không bị che).
function initBottomBar() {
  const bar = document.querySelector('[data-bottom-bar]');
  if (!bar) return;
  const update = () => {
    const visible = bar.offsetParent !== null || getComputedStyle(bar).position === 'fixed';
    document.documentElement.style.setProperty('--bottom-bar-h', `${visible ? bar.offsetHeight : 0}px`);
  };
  update();
  if ('ResizeObserver' in window) new ResizeObserver(update).observe(bar);
  window.addEventListener('resize', update, { passive: true });
}

// ---------- Tìm kiếm gợi ý ----------
// Bỏ dấu từng ký tự (giữ nguyên độ dài chuỗi) để tìm vị trí cần in đậm trong tên có dấu.
const plainChar = (ch) => ch.normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[đĐ]/g, 'd').toLowerCase().charAt(0) || ch;

// Tên sản phẩm -> các node (text thường + <strong> cho phần khớp từ khóa). Chỉ dùng textContent, không innerHTML.
function highlightNodes(name, words) {
  const plain = Array.from(name).map(plainChar).join('');
  const chars = Array.from(name);
  const marked = new Array(chars.length).fill(false);
  words.filter((w) => w && w.length >= 1).forEach((w) => {
    let from = 0;
    while (from < plain.length) {
      const i = plain.indexOf(w, from);
      if (i < 0) break;
      const atWordStart = i === 0 || !/[a-z0-9]/.test(plain[i - 1]);
      if (atWordStart) for (let k = i; k < i + w.length; k += 1) marked[k] = true;
      from = i + 1;
    }
  });
  const nodes = [];
  let buf = '';
  let bold = false;
  const flush = () => {
    if (!buf) return;
    nodes.push(bold ? el('strong', 'font-bold text-text', buf) : document.createTextNode(buf));
    buf = '';
  };
  chars.forEach((ch, i) => {
    if (marked[i] !== bold) { flush(); bold = marked[i]; }
    buf += ch;
  });
  flush();
  return nodes;
}

function initSearchSuggest() {
  document.querySelectorAll('[data-search-suggest]').forEach((form) => {
    const input = form.querySelector('input[name="q"]');
    const box = form.querySelector('[data-suggest-box]');
    let data = null;
    let links = [];       // các mục chọn được bằng bàn phím (theo thứ tự hiển thị)
    let active = -1;
    let controller = null;

    const close = () => { box.hidden = true; active = -1; };
    const setActive = (i) => {
      active = i;
      links.forEach((a, k) => a.classList.toggle('bg-slate-100', k === active));
      if (links[active]) links[active].scrollIntoView({ block: 'nearest' });
    };
    const heading = (text) => el('div', 'px-3 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wider text-muted', text);

    const render = () => {
      box.replaceChildren();
      links = [];
      active = -1;
      const hasAny = data && (data.products.length || data.categories.length || data.models.length || data.corrected_query);
      if (!hasAny) {
        if (data && input.value.trim().length >= 2) {
          box.appendChild(el('div', 'px-3 py-3 text-sm text-muted', `Không có gợi ý cho "${input.value.trim()}". Nhấn Enter để tìm.`));
          box.hidden = false;
        } else close();
        return;
      }
      if (data.corrected_query) {
        const a = el('a', 'flex items-center gap-2 px-3 py-2 text-sm hover:bg-slate-50');
        a.href = data.corrected_url;
        a.append(el('span', 'text-muted', 'Có phải bạn tìm:'), el('strong', 'text-primary', data.corrected_query));
        box.appendChild(a);
        links.push(a);
      }
      const chips = [...data.categories.map((c) => ({ ...c, icon: 'folder' })), ...data.models.map((m) => ({ ...m, icon: 'smartphone' }))];
      if (chips.length) {
        box.appendChild(heading('Danh mục & dòng máy'));
        const wrap = el('div', 'flex flex-wrap gap-1.5 px-3 pb-2');
        chips.forEach((c) => {
          const a = el('a', 'chip text-xs');
          a.href = c.url;
          const icon = el('i', 'h-3.5 w-3.5');
          icon.dataset.lucide = c.icon;
          a.append(icon, document.createTextNode(c.name));
          wrap.appendChild(a);
          links.push(a);
        });
        box.appendChild(wrap);
      }
      if (data.products.length) {
        box.appendChild(heading('Sản phẩm'));
        data.products.forEach((p) => {
          const a = el('a', 'flex items-center gap-3 px-3 py-2 hover:bg-slate-50');
          a.href = p.url;
          const img = el('img', 'h-10 w-10 rounded-lg object-cover bg-slate-100');
          img.src = p.image;
          img.alt = '';
          img.loading = 'lazy';
          const info = el('div', 'min-w-0 flex-1');
          const name = el('div', 'truncate text-sm text-slate-600');
          name.append(...highlightNodes(p.name, data.highlight || []));
          info.append(name, el('div', 'text-xs font-semibold text-primary', formatVnd(p.price)));
          a.append(img, info);
          box.appendChild(a);
          links.push(a);
        });
      }
      const all = el('button', 'w-full border-t border-border px-3 py-2 text-left text-sm text-primary hover:bg-slate-50', `Xem tất cả kết quả cho "${input.value.trim()}"`);
      all.type = 'submit';
      box.appendChild(all);
      box.hidden = false;
      refreshIcons();
    };

    const load = debounce(async () => {
      const q = input.value.trim();
      if (controller) controller.abort();  // huỷ request cũ khi khách gõ tiếp
      if (q.length < 2) {
        data = null;
        render();
        return;
      }
      controller = new AbortController();
      try {
        const res = await fetch(`/api/search/suggest/?q=${encodeURIComponent(q)}`, {
          headers: { 'X-Requested-With': 'XMLHttpRequest', Accept: 'application/json' },
          credentials: 'same-origin',
          signal: controller.signal,
        });
        const json = await res.json();
        if (!res.ok || json.ok === false) return;
        data = json.data;
        render();
      } catch (e) { /* bị huỷ hoặc lỗi mạng: bỏ qua */ }
    }, 200);

    input.addEventListener('input', load);
    input.addEventListener('focus', () => { if (data && box.childElementCount) box.hidden = false; });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { close(); return; }
      if (box.hidden || !links.length) return;
      if (e.key === 'ArrowDown') { setActive(Math.min(active + 1, links.length - 1)); e.preventDefault(); }
      if (e.key === 'ArrowUp') { setActive(Math.max(active - 1, -1)); e.preventDefault(); }
      if (e.key === 'Enter' && active >= 0) { window.location.href = links[active].href; e.preventDefault(); }
      // Enter khi chưa chọn mục nào -> form được gửi như bình thường
    });
    document.addEventListener('click', (e) => { if (!form.contains(e.target)) close(); });
  });
}

// ---------- Giỏ hàng / Mua ngay ----------
export async function addToCart(productId, quantity = 1, { buyNow = false, button = null, variantId = null } = {}) {
  if (!IP.isAuthenticated) {
    sessionStorage.setItem(PENDING_KEY, JSON.stringify({ type: 'add_to_cart', product_id: productId, variant_id: variantId, qty: quantity, name: button?.dataset.productName || '', path: location.pathname }));
    openLoginModal();
    return null;
  }
  if (IP.isStaff) {
    toast('Tài khoản quản trị không dùng để mua hàng.', 'warning');
    return null;
  }
  setLoading(button, true);
  try {
    const res = await apiFetch('/api/cart/add/', { method: 'POST', body: { product_id: productId, variant_id: variantId, quantity, buy_now: buyNow } });
    updateCounters(res.data);
    if (buyNow) {
      window.location.href = '/thanh-toan/';
      return res;
    }
    toast(res.message || 'Đã thêm vào giỏ hàng.', res.data.limited ? 'warning' : 'success');
    return res;
  } catch (e) {
    return null;
  } finally {
    setLoading(button, false);
  }
}

function initCartButtons() {
  document.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-add-to-cart]');
    if (!btn) return;
    e.preventDefault();
    e.stopPropagation();
    const qtyInput = btn.dataset.qtyInput ? document.querySelector(btn.dataset.qtyInput) : null;
    // Biến thể (loại màn × màu) đang chọn – server render sẵn trên nút; server kiểm tra lại giá & tồn kho
    addToCart(Number(btn.dataset.addToCart), qtyInput ? Number(qtyInput.value) || 1 : 1, {
      buyNow: btn.hasAttribute('data-buy-now'), button: btn,
      variantId: btn.dataset.variantId ? Number(btn.dataset.variantId) : null,
    });
  });
}

// ---------- Yêu thích ----------
function initWishlist() {
  document.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-wishlist-toggle]');
    if (!btn) return;
    e.preventDefault();
    e.stopPropagation();
    if (!IP.isAuthenticated) {
      openLoginModal();
      return;
    }
    if (IP.isStaff) {
      toast('Tài khoản quản trị không dùng chức năng yêu thích.', 'warning');
      return;
    }
    btn.disabled = true;
    try {
      const res = await apiFetch('/api/wishlist/toggle/', { method: 'POST', body: { product_id: Number(btn.dataset.wishlistToggle) } });
      document.querySelectorAll(`[data-wishlist-toggle="${btn.dataset.wishlistToggle}"]`).forEach((b) => {
        b.classList.toggle('is-wishlisted', res.data.in_wishlist);
        b.setAttribute('aria-pressed', String(res.data.in_wishlist));
      });
      updateCounters(res.data);
      toast(res.message, 'success');
      if (!res.data.in_wishlist && btn.dataset.removeCard !== undefined) btn.closest('[data-product-card]')?.remove();
    } catch (err) { /* đã toast */ } finally {
      btn.disabled = false;
    }
  });
}

// ---------- Hành động dang dở sau khi đăng nhập ----------
async function resumePendingAction() {
  const raw = sessionStorage.getItem(PENDING_KEY);
  if (!raw || !IP.isAuthenticated || IP.isStaff) return;
  sessionStorage.removeItem(PENDING_KEY);
  let action;
  try { action = JSON.parse(raw); } catch (e) { return; }
  if (action.type !== 'add_to_cart') return;
  const { confirmDialog } = await import('../core/modal.js');
  const result = await confirmDialog({
    title: 'Tiếp tục mua hàng?',
    message: `Bạn có muốn thêm sản phẩm ${action.name ? `"${action.name}" ` : ''}vào giỏ hàng không?`,
    confirmText: 'Thêm vào giỏ',
    danger: false,
  });
  if (result.confirmed) addToCart(action.product_id, action.qty || 1, { variantId: action.variant_id || null });
}

// ---------- Newsletter ----------
function initNewsletter() {
  document.querySelectorAll('[data-newsletter-form]').forEach((form) => form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = form.querySelector('button[type="submit"]');
    setLoading(btn, true);
    try {
      const res = await apiFetch('/api/newsletter/', { method: 'POST', body: { email: form.email.value } });
      toast(res.message, 'success');
      form.reset();
    } catch (err) { /* đã toast */ } finally {
      setLoading(btn, false);
    }
  }));
}

// ---------- Tiện ích form: hiện/ẩn mật khẩu, chặn submit 2 lần, accordion ----------
function initFormHelpers() {
  document.querySelectorAll('[data-toggle-password]').forEach((btn) => btn.addEventListener('click', () => {
    const input = document.getElementById(btn.dataset.togglePassword);
    input.type = input.type === 'password' ? 'text' : 'password';
    btn.setAttribute('aria-label', input.type === 'password' ? 'Hiện mật khẩu' : 'Ẩn mật khẩu');
  }));
  document.querySelectorAll('form[data-once]').forEach((form) => form.addEventListener('submit', (e) => {
    if (form.dataset.submitting) {
      e.preventDefault();
      return;
    }
    if (e.defaultPrevented) return;
    form.dataset.submitting = '1';
    setLoading(form.querySelector('button[type="submit"]'), true);
  }));
  document.querySelectorAll('[data-accordion] [data-accordion-trigger]').forEach((btn) => btn.addEventListener('click', () => {
    const panel = btn.closest('[data-accordion]').querySelector('[data-accordion-panel]') || btn.nextElementSibling;
    const isOpen = !panel.classList.toggle('hidden');
    btn.setAttribute('aria-expanded', String(isOpen));
    btn.querySelector('[data-accordion-icon]')?.classList.toggle('rotate-180', isOpen);
  }));
  document.querySelectorAll('[data-google-disabled]').forEach((btn) => btn.addEventListener('click', (e) => {
    e.preventDefault();
    toast('Đăng nhập Google chưa được cấu hình. Quản trị viên vui lòng xem README mục Google OAuth.', 'warning');
  }));
  document.querySelectorAll('[data-copy]').forEach((btn) => btn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(btn.dataset.copy);
      toast('Đã sao chép.', 'success');
    } catch (e) { toast('Không sao chép được, vui lòng chọn và sao chép thủ công.', 'warning'); }
  }));
  document.querySelectorAll('select[data-autosubmit], input[data-autosubmit]').forEach((s) => s.addEventListener('change', () => s.form.submit()));
}

// ---------- Quantity stepper ----------
export function initSteppers(root = document) {
  root.querySelectorAll('[data-stepper]').forEach((wrap) => {
    if (wrap.dataset.bound) return;
    wrap.dataset.bound = '1';
    const input = wrap.querySelector('input');
    const clamp = () => {
      const max = Number(input.max) || 10;
      let v = Math.round(Number(input.value) || 1);
      v = Math.min(Math.max(v, 1), max);
      input.value = v;
      input.dispatchEvent(new CustomEvent('stepper:change', { bubbles: true }));
    };
    wrap.querySelector('[data-step="-1"]').addEventListener('click', () => { input.value = Number(input.value) - 1; clamp(); });
    wrap.querySelector('[data-step="1"]').addEventListener('click', () => {
      if (Number(input.value) >= (Number(input.max) || 10)) toast(`Chỉ còn ${input.max} sản phẩm có thể mua.`, 'warning');
      input.value = Number(input.value) + 1;
      clamp();
    });
    input.addEventListener('change', clamp);
  });
}

document.addEventListener('DOMContentLoaded', () => {
  refreshIcons();
  initModals();
  initConfirmForms();
  flushMessages();
  initAdminToolbar();
  initHeader();
  initSearchSuggest();
  initBottomBar();
  initCartButtons();
  initWishlist();
  initNewsletter();
  initFormHelpers();
  initSteppers();
  resumePendingAction();
});
