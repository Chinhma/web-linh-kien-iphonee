from django.apps import AppConfig


class ProductsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'products'
    verbose_name = 'Sản phẩm & tương thích'

    def ready(self):
        from . import signals_recolor  # noqa: F401  – tự nhuộm ảnh theo màu (Kính lưng)
        from . import signals_search  # noqa: F401  – giữ search_text / từ vựng tìm kiếm luôn mới
        from . import signals_nav  # noqa: F401  – xoá cache dòng iPhone của thanh điều hướng điện thoại
