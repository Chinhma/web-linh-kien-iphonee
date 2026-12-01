"""Giữ Product.search_text và cache từ vựng tìm kiếm luôn mới.

- Lưu/xoá lựa chọn, màu, tương thích -> tạo lại search_text của sản phẩm đó (dùng .update(), không gọi save()).
- Lưu/xoá danh mục, dòng iPhone -> tạo lại search_text các sản phẩm liên quan (đổi tên thì vẫn tìm đúng).
- Mọi thay đổi trên -> xoá cache từ vựng sửa chính tả (search_vocab_v1).
"""
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import Category, Compatibility, IPhoneModel, Product, ProductColor, ProductOption
from .search import clear_vocab_cache, refresh_search_text


@receiver([post_save, post_delete], sender=Product, dispatch_uid='search_product')
def _product_changed(sender, raw=False, **kwargs):
    if not raw:
        clear_vocab_cache()


@receiver([post_save, post_delete], sender=ProductOption, dispatch_uid='search_option')
@receiver([post_save, post_delete], sender=ProductColor, dispatch_uid='search_color')
@receiver([post_save, post_delete], sender=Compatibility, dispatch_uid='search_compat')
def _child_changed(sender, instance, raw=False, **kwargs):
    if raw:
        return
    refresh_search_text(instance.product_id)
    clear_vocab_cache()


@receiver(post_save, sender=Category, dispatch_uid='search_category')
def _category_changed(sender, instance, raw=False, **kwargs):
    if raw:
        return
    for pk in Product.objects.filter(category_id__in=instance.descendant_ids()).values_list('pk', flat=True):
        refresh_search_text(pk)
    clear_vocab_cache()


@receiver(post_save, sender=IPhoneModel, dispatch_uid='search_iphone')
def _iphone_changed(sender, instance, raw=False, created=False, **kwargs):
    if raw:
        return
    if not created:
        for pk in instance.compatibilities.values_list('product_id', flat=True).distinct():
            refresh_search_text(pk)
    clear_vocab_cache()


@receiver(post_delete, sender=Category, dispatch_uid='search_category_del')
@receiver(post_delete, sender=IPhoneModel, dispatch_uid='search_iphone_del')
def _deleted(sender, **kwargs):
    clear_vocab_cache()
