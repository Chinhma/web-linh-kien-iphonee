"""Dọn file media của Banner để không rác ổ đĩa.

- Thay ảnh/video mới (pre_save) -> xóa file cũ.
- Xóa banner (post_delete) -> xóa mọi file của banner.
An toàn:
- Chỉ xóa SAU KHI transaction commit (rollback thì file vẫn còn).
- Không xóa nếu còn banner khác dùng chung file đó (vd các slide seed dùng chung 1 video).
"""
from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_delete, pre_save
from django.dispatch import receiver

from .models import Banner

FILE_FIELDS = ('image', 'image_mobile', 'video', 'video_poster')


def _delete_if_unused(name: str, exclude_pk=None) -> None:
    if not name:
        return
    still_used = Banner.objects.filter(Q(image=name) | Q(image_mobile=name) | Q(video=name) | Q(video_poster=name))
    if exclude_pk is not None:
        still_used = still_used.exclude(pk=exclude_pk)
    if still_used.exists():
        return
    storage = Banner._meta.get_field('image').storage
    try:
        if storage.exists(name):
            storage.delete(name)
    except OSError:  # file đang bị khóa / không có quyền: bỏ qua, không làm hỏng thao tác lưu
        pass


@receiver(pre_save, sender=Banner, dispatch_uid='banner_replace_files')
def banner_replace_files(sender, instance, raw=False, **kwargs):
    if raw or not instance.pk:
        return
    old = Banner.objects.filter(pk=instance.pk).values(*FILE_FIELDS).first()
    if not old:
        return
    for field in FILE_FIELDS:
        old_name, new_name = old[field] or '', getattr(instance, field).name or ''
        if old_name and old_name != new_name:
            transaction.on_commit(lambda n=old_name: _delete_if_unused(n))


@receiver(post_delete, sender=Banner, dispatch_uid='banner_delete_files')
def banner_delete_files(sender, instance, **kwargs):
    for field in FILE_FIELDS:
        name = getattr(instance, field).name or ''
        if name:
            transaction.on_commit(lambda n=name: _delete_if_unused(n))
