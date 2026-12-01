"""Đánh giá: kiểm duyệt (từ chối/ẩn có lý do), phản hồi shop, ảnh/video, "Hữu ích", sửa 1 lần (SPEC_DANH_GIA_SAN_PHAM).

- admin_reply -> shop_reply (giữ nguyên dữ liệu).
- Đánh giá cũ: approved / pending giữ nguyên; variant_label lấy từ OrderItem.
- Tính lại rating_avg / rating_count / rating_1..5 cho mọi sản phẩm từ các đánh giá approved.
"""
from decimal import ROUND_HALF_UP, Decimal

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

import reviews.models


def forwards(apps, schema_editor):
    Review = apps.get_model('reviews', 'Review')
    Product = apps.get_model('products', 'Product')
    for review in Review.objects.select_related('order_item'):
        item = review.order_item
        warranty = f'BH {item.warranty_months} tháng' if item.warranty_months else ''
        label = ' · '.join(p for p in (item.option_name, item.color_name, warranty) if p)
        Review.objects.filter(pk=review.pk).update(variant_label=label[:200])
    for product in Product.objects.all():
        counts = {n: 0 for n in range(1, 6)}
        rows = Review.objects.filter(product=product, status='approved').values_list('rating').annotate(c=models.Count('id'))
        for rating, c in rows:
            counts[rating] = c
        total = sum(counts.values())
        avg = Decimal('0')
        if total:
            avg = (Decimal(sum(n * c for n, c in counts.items())) / total).quantize(Decimal('0.01'), ROUND_HALF_UP)
        Product.objects.filter(pk=product.pk).update(rating_avg=avg, rating_count=total,
                                                     **{f'rating_{n}': counts[n] for n in range(1, 6)})


class Migration(migrations.Migration):
    dependencies = [
        ('reviews', '0001_initial'),
        ('products', '0013_rating_distribution'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RenameField(model_name='review', old_name='admin_reply', new_name='shop_reply'),
        migrations.AlterField(model_name='review', name='status', field=models.CharField(
            choices=[('pending', 'Chờ duyệt'), ('approved', 'Đã đăng'), ('rejected', 'Bị từ chối'), ('hidden', 'Đã ẩn')],
            db_index=True, default='pending', max_length=10, verbose_name='Trạng thái')),
        migrations.AlterField(model_name='review', name='created_at', field=models.DateTimeField(
            auto_now_add=True, db_index=True, verbose_name='Ngày viết')),
        migrations.AddField(model_name='review', name='variant_label', field=models.CharField(
            blank=True, max_length=200, verbose_name='Phiên bản đã mua')),
        migrations.AddField(model_name='review', name='reject_reason', field=models.TextField(
            blank=True, verbose_name='Lý do từ chối / ẩn')),
        migrations.AddField(model_name='review', name='moderated_by', field=models.ForeignKey(
            blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+',
            to=settings.AUTH_USER_MODEL, verbose_name='Người duyệt')),
        migrations.AddField(model_name='review', name='moderated_at', field=models.DateTimeField(
            blank=True, null=True, verbose_name='Duyệt lúc')),
        migrations.AddField(model_name='review', name='shop_reply_at', field=models.DateTimeField(
            blank=True, null=True, verbose_name='Phản hồi lúc')),
        migrations.AddField(model_name='review', name='shop_reply_by', field=models.ForeignKey(
            blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+',
            to=settings.AUTH_USER_MODEL, verbose_name='Người phản hồi')),
        migrations.AddField(model_name='review', name='helpful_count', field=models.PositiveIntegerField(
            default=0, verbose_name='Lượt hữu ích')),
        migrations.AddField(model_name='review', name='edited_at', field=models.DateTimeField(
            blank=True, null=True, verbose_name='Sửa lúc')),
        migrations.AddField(model_name='review', name='edit_count', field=models.PositiveSmallIntegerField(
            default=0, verbose_name='Số lần sửa')),
        migrations.AddIndex(model_name='review', index=models.Index(
            fields=['product', 'status', '-created_at'], name='review_product_status')),
        migrations.CreateModel(
            name='ReviewMedia',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('media_type', models.CharField(choices=[('image', 'Ảnh'), ('video', 'Video')], max_length=5,
                                                verbose_name='Loại')),
                ('file', models.FileField(max_length=255, upload_to=reviews.models.review_media_path, verbose_name='Tệp')),
                ('thumbnail', models.ImageField(blank=True, max_length=255, upload_to=reviews.models.review_thumb_path,
                                                verbose_name='Ảnh nhỏ')),
                ('width', models.PositiveIntegerField(blank=True, null=True)),
                ('height', models.PositiveIntegerField(blank=True, null=True)),
                ('duration', models.FloatField(blank=True, null=True, verbose_name='Thời lượng (giây)')),
                ('size', models.PositiveIntegerField(default=0, verbose_name='Dung lượng (byte)')),
                ('order', models.PositiveSmallIntegerField(default=0, verbose_name='Thứ tự')),
                ('review', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='media',
                                             to='reviews.review')),
            ],
            options={'verbose_name': 'Ảnh/video đánh giá', 'verbose_name_plural': 'Ảnh/video đánh giá',
                     'ordering': ['order', 'id']},
        ),
        migrations.CreateModel(
            name='ReviewHelpful',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('review', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='helpful_votes',
                                             to='reviews.review')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+',
                                           to=settings.AUTH_USER_MODEL)),
            ],
            options={'verbose_name': 'Lượt hữu ích'},
        ),
        migrations.AddConstraint(model_name='reviewhelpful', constraint=models.UniqueConstraint(
            fields=('review', 'user'), name='review_helpful_once')),
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
