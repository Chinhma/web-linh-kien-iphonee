"""Thuật toán nhuộm màu ảnh linh kiện (chỉ dùng Pillow, không phụ thuộc Django).

Ý tưởng: tách vật thể khỏi nền trắng / nền trong suốt -> lấy độ sáng tối (grayscale) của vật thể ->
ánh xạ độ sáng đó sang dải màu đích (tối -> màu -> sáng) -> ghép lại lên nền gốc.
Nhờ vậy giữ nguyên bóng đổ, vệt sáng, chi tiết của ảnh chụp thật, chỉ đổi sắc màu.
"""
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageStat

NEN_THRESH = 60          # độ lệch cho phép so với màu nền (đủ lớn để ăn luôn bóng đổ nhạt quanh vật thể)
MAGENTA = (255, 0, 255)


def hex_rgb(h):
    h = (h or '#FFFFFF').lstrip('#')
    if len(h) == 3:
        h = ''.join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _mix(c, t, a):
    return tuple(max(0, min(255, int(round(c[i] * (1 - a) + t[i] * a)))) for i in range(3))


def _lum(c):
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def object_mask(img):
    """Mặt nạ vật thể: 255 = vật thể, 0 = nền."""
    if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
        alpha = img.convert('RGBA').getchannel('A')
        if alpha.getextrema()[0] < 250:          # ảnh có nền trong suốt
            return alpha
    rgb = img.convert('RGB')
    tmp = rgb.copy()
    w, h = tmp.size
    seeds = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]
    for s in seeds:
        px = tmp.getpixel(s)
        if px != MAGENTA and _lum(px) > 200:      # chỉ loang từ điểm nền sáng
            ImageDraw.floodfill(tmp, s, MAGENTA, thresh=NEN_THRESH)
    diff = ImageChops.difference(tmp, Image.new('RGB', tmp.size, MAGENTA)).convert('L')
    mask = diff.point(lambda v: 255 if v > 0 else 0)
    # Co mặt nạ vào trong vài px để bỏ phần bóng đổ đậm sát viền, rồi làm mềm mép
    return mask.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.GaussianBlur(1.5))


def recolor(img, hex_color, contrast=1.1):
    """Trả về ảnh mới đã nhuộm sang hex_color (giữ nền, giữ độ trong suốt nếu có)."""
    src = img.convert('RGBA')
    mask = object_mask(img)
    target = hex_rgb(hex_color)
    gray = ImageOps.grayscale(src.convert('RGB'))
    st = ImageStat.Stat(gray, mask=mask.point(lambda v: 255 if v > 128 else 0))
    mean = st.mean[0] if st.count[0] else 128
    # Đưa độ sáng trung bình của vật thể về giữa dải (128) để màu đích hiện đúng tông
    shift = 128 - mean
    adj = gray.point(lambda v: max(0, min(255, int((v - mean) * contrast + mean + shift))))
    t_l = _lum(target)
    black = _mix(target, (0, 0, 0), 0.82 if t_l > 60 else 0.6)
    white = _mix(target, (255, 255, 255), 0.55 if t_l < 200 else 0.35)
    colored = ImageOps.colorize(adj, black=black, white=white, mid=target).convert('RGBA')
    out = Image.composite(colored, src, mask)
    if src.getchannel('A').getextrema()[0] < 250:
        out.putalpha(src.getchannel('A'))
    return out
