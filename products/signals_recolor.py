"""Tự động nhuộm ảnh theo màu NGAY KHI admin tải/đổi ảnh sản phẩm hoặc thêm màu mới.

Đăng ký trong products/apps.py:
    class ProductsConfig(AppConfig):
        ...
        def ready(self):
            from . import signals_recolor  # noqa: F401
"""
import logging

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import ProductColor, ProductImage
from .recolor import category_enabled, tao_anh_mau_cho_san_pham

log = logging.getLogger(__name__)


def _safe(fn):
    try:
        fn()
    except Exception:  # không bao giờ làm hỏng việc lưu sản phẩm vì lỗi nhuộm ảnh
        log.exception('Lỗi khi tự tạo ảnh theo màu')


@receiver(post_save, sender=ProductImage, dispatch_uid='recolor_on_product_image')
def nhuom_khi_luu_anh(sender, instance, raw=False, **kwargs):
    if raw:
        return
    product = instance.product
    if not category_enabled(product):
        return
    # Ảnh gốc mới/đổi -> làm lại các ảnh màu do hệ thống tạo, giữ nguyên ảnh màu admin tải tay
    transaction.on_commit(lambda: _safe(lambda: tao_anh_mau_cho_san_pham(product, lam_lai_anh_tu_dong=True)))


@receiver(post_save, sender=ProductColor, dispatch_uid='recolor_on_new_color')
def nhuom_khi_them_mau(sender, instance, created=False, raw=False, **kwargs):
    if raw or not created or instance.image:
        return
    product = instance.product
    if not category_enabled(product):
        return
    transaction.on_commit(lambda: _safe(lambda: tao_anh_mau_cho_san_pham(product, colors=[instance])))
