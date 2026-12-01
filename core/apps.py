from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'core'
    verbose_name = 'Nội dung & cài đặt cửa hàng'

    def ready(self):
        from django.db.backends.signals import connection_created

        from . import signals  # noqa: F401  – dọn file media của Banner khi thay / xóa

        connection_created.connect(enable_sqlite_wal, dispatch_uid='iparts-sqlite-wal')


def enable_sqlite_wal(sender, connection, **kwargs):
    """SQLite WAL: người đọc không chặn người ghi (polling 5 giây, webhook SePay, tự chuyển trạng thái chạy cùng lúc).

    Ổ đĩa VM là SSD cục bộ nên WAL an toàn; synchronous=NORMAL đủ bền với WAL và ghi nhanh hơn.
    """
    if connection.vendor != 'sqlite':
        return
    with connection.cursor() as cursor:
        cursor.execute('PRAGMA journal_mode=WAL;')
        cursor.execute('PRAGMA synchronous=NORMAL;')
