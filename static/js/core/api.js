// apiFetch(): gắn CSRF + header AJAX, xử lý 401 (mở Login Required Modal), 429 và lỗi mạng.
import { toast } from './toast.js';
import { openLoginModal } from './modal.js';

export function getCookie(name) {
  const match = document.cookie.match(new RegExp('(^|;\\s*)' + name + '=([^;]*)'));
  return match ? decodeURIComponent(match[2]) : '';
}

// Token CSRF: ưu tiên thẻ <meta name="csrf-token"> (có ngay lần truy cập đầu), cookie csrftoken làm dự phòng.
export function getCsrfToken() {
  const meta = document.querySelector('meta[name="csrf-token"]')?.content || '';
  return meta && meta !== 'NOTPROVIDED' ? meta : getCookie('csrftoken');
}

// Thông báo dễ hiểu theo mã lỗi HTTP (dùng khi server không trả message JSON).
export function friendlyError(status) {
  if (status === 403) return 'Phiên làm việc đã hết hạn, vui lòng tải lại trang.';
  if (status === 429) return 'Bạn gửi quá nhanh, thử lại sau ít giây.';
  if (status >= 500) return 'Hệ thống đang bận, vui lòng thử lại sau ít phút.';
  return 'Đã có lỗi xảy ra, vui lòng thử lại.';
}

async function send(url, method, body, token) {
  const headers = { 'X-Requested-With': 'XMLHttpRequest', Accept: 'application/json' };
  if (method !== 'GET') headers['X-CSRFToken'] = token;
  if (body && !(body instanceof FormData)) headers['Content-Type'] = 'application/json';
  return fetch(url, {
    method,
    headers,
    credentials: 'same-origin',
    body: body ? (body instanceof FormData ? body : JSON.stringify(body)) : null,
  });
}

export async function apiFetch(url, { method = 'GET', body = null, silent = false } = {}) {
  let response;
  try {
    const token = getCsrfToken();
    response = await send(url, method, body, token);
    // Token trong meta có thể cũ (vd đăng nhập ở tab khác làm đổi token) -> thử lại 1 lần bằng cookie mới.
    const cookieToken = getCookie('csrftoken');
    if (response.status === 403 && method !== 'GET' && cookieToken && cookieToken !== token) {
      response = await send(url, method, body, cookieToken);
    }
  } catch (err) {
    console.error('[apiFetch] lỗi mạng', method, url, err);
    if (!silent) toast('Không thể kết nối máy chủ. Vui lòng kiểm tra mạng và thử lại.', 'error');
    throw err;
  }
  let data = {};
  let isJson = true;
  try { data = await response.json(); } catch (e) { isJson = false; data = { ok: false }; }
  if (!isJson || !response.ok) {
    console.error('[apiFetch]', method, url, 'HTTP', response.status, isJson ? data : '(phản hồi không phải JSON)');
  }
  if (!isJson || !data.message) data.message = response.ok ? 'Phản hồi không hợp lệ, vui lòng thử lại.' : friendlyError(response.status);
  if (response.status === 401) {
    openLoginModal();
    throw Object.assign(new Error('LOGIN_REQUIRED'), { data, status: 401 });
  }
  if (response.status === 429) {
    if (!silent) toast(data.message || 'Bạn thao tác hơi nhanh, vui lòng thử lại sau ít phút.', 'warning');
    throw Object.assign(new Error('RATE_LIMITED'), { data, status: 429 });
  }
  if (!response.ok || data.ok === false) {
    if (!silent) toast(data.message || 'Đã có lỗi xảy ra, vui lòng thử lại.', 'error');
    throw Object.assign(new Error(data.code || 'ERROR'), { data, status: response.status });
  }
  return data;
}
