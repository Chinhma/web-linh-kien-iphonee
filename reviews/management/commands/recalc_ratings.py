"""Tính lại điểm đánh giá (rating_avg, rating_count, rating_1..5) cho MỌI sản phẩm từ các đánh giá Đã đăng.

    python manage.py recalc_ratings
"""
from django.core.management.base import BaseCommand

from reviews.services import recalc_all_ratings


class Command(BaseCommand):
    help = 'Tính lại điểm trung bình và phân bố số sao của mọi sản phẩm (đối soát).'

    def handle(self, *args, **opts):
        n = recalc_all_ratings()
        self.stdout.write(self.style.SUCCESS(f'Đã tính lại điểm đánh giá cho {n} sản phẩm.'))
