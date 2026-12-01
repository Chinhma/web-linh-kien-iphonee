"""Tạo lại Product.search_text cho toàn bộ sản phẩm: python manage.py rebuild_search_index"""

from django.core.management.base import BaseCommand
from django.db import transaction

from products.models import Product
from products.search import build_search_text, clear_vocab_cache


class Command(BaseCommand):
    help = 'Tạo lại chuỗi tìm kiếm (search_text) cho mọi sản phẩm và xoá cache từ vựng.'

    def handle(self, *args, **opts):
        n = 0
        with transaction.atomic():
            for p in Product.objects.select_related('category', 'category__parent').iterator():
                text = build_search_text(p)
                if text != p.search_text:
                    Product.objects.filter(pk=p.pk).update(search_text=text)
                    n += 1
        clear_vocab_cache()
        self.stdout.write(self.style.SUCCESS(f'Xong: cập nhật search_text cho {n} sản phẩm.'))
