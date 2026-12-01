"""Tự tạo ẢNH THEO MÀU cho sản phẩm từ ảnh chính (dùng cho Kính lưng, có thể bật cho danh mục khác).

Luồng dùng: admin tải 1 ảnh thật (ảnh chính) cho sản phẩm -> lưu -> hệ thống tự nhuộm ảnh đó sang từng màu
(ProductColor.hex_code) và gắn vào ProductColor.image. Trên web, khách chọn màu nào thì ảnh đổi theo màu đó
(products/variants.py đã ưu tiên ảnh của màu khi hiển thị).

Quy tắc an toàn:
- Chỉ tạo ảnh cho màu CHƯA có ảnh, hoặc màu có ảnh do chính hệ thống tạo trước đó (ghi trong sổ đăng ký).
- Ảnh màu admin tự tải tay -> KHÔNG BAO GIỜ bị ghi đè (trừ khi chạy lệnh với --ghi-de-ca-anh-tay).
- Sổ đăng ký: MEDIA_ROOT/auto_mau/registry.json  { "<color_id>": "<tên file ảnh đã tạo>" }
"""
import io
import json
import logging
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from PIL import Image

from .recolor_core import recolor

log = logging.getLogger(__name__)

# Mã danh mục được tự nhuộm màu (danh mục con của chúng cũng được tính). Có thể ghi đè trong settings.
RECOLOR_CATEGORY_CODES = tuple(getattr(settings, 'RECOLOR_CATEGORY_CODES', ('KLG',)))
REGISTRY = Path(settings.MEDIA_ROOT) / 'auto_mau' / 'registry.json'


def _load():
    try:
        return json.loads(REGISTRY.read_text(encoding='utf-8'))
    except Exception:
        return {}


def _save(reg):
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    REGISTRY.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding='utf-8')


def category_enabled(product):
    cat = getattr(product, 'category', None)
    while cat is not None:
        if (cat.code or '').upper() in RECOLOR_CATEGORY_CODES:
            return True
        cat = getattr(cat, 'parent', None)
    return False


def base_image(product):
    """Ảnh gốc để nhuộm = ảnh chính của sản phẩm (ProductImage.is_primary, rồi theo thứ tự)."""
    return product.images.order_by('-is_primary', 'display_order', 'id').first()


def tao_anh_mau_cho_san_pham(product, colors=None, lam_lai_anh_tu_dong=False, ghi_de_ca_anh_tay=False):
    """Trả về số ảnh màu đã tạo."""
    pimg = base_image(product)
    if pimg is None or not pimg.image:
        return 0
    try:
        with pimg.image.open('rb') as fh:
            src = Image.open(fh)
            src.load()
    except Exception as exc:  # ảnh hỏng / không đọc được
        log.warning('Không đọc được ảnh gốc của %s: %s', product, exc)
        return 0
    has_alpha = src.mode in ('RGBA', 'LA', 'P')
    reg = _load()
    made = 0
    qs = colors if colors is not None else product.colors.filter(is_active=True)
    for color in qs:
        key = str(color.pk)
        is_auto = bool(color.image) and reg.get(key) == color.image.name
        if color.image and not ghi_de_ca_anh_tay and not (is_auto and lam_lai_anh_tu_dong):
            continue  # đã có ảnh (ảnh tay, hoặc ảnh tự động không cần làm lại)
        out = recolor(src, color.hex_code)
        buf = io.BytesIO()
        if has_alpha:
            out.save(buf, 'PNG', optimize=True)
            ext = 'png'
        else:
            out.convert('RGB').save(buf, 'JPEG', quality=90, optimize=True)
            ext = 'jpg'
        if color.image and (is_auto or ghi_de_ca_anh_tay):
            color.image.delete(save=False)
        color.image.save(f'auto-mau-{product.slug}-{color.slug or color.pk}.{ext}', ContentFile(buf.getvalue()), save=False)
        type(color).objects.filter(pk=color.pk).update(image=color.image.name)  # không gọi lại save() / signal
        reg[key] = color.image.name
        made += 1
    if made:
        _save(reg)
    return made
