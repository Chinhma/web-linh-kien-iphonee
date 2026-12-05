"""Xoá cache danh sách iPhone của thanh điều hướng điện thoại khi dòng máy thay đổi."""

from django.core.cache import cache
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import IPhoneModel
from .selectors import NAV_IPHONE_CACHE_KEY


@receiver([post_save, post_delete], sender=IPhoneModel, dispatch_uid='nav_iphone_cache_clear')
def clear_nav_iphone_cache(**kwargs):
    cache.delete(NAV_IPHONE_CACHE_KEY)
