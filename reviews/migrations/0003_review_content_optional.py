import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    """Nhận xét không bắt buộc: chỉ chọn sao (kèm hoặc không kèm ảnh/video) cũng gửi được."""

    dependencies = [('reviews', '0002_review_moderation_media')]

    operations = [
        migrations.AlterField(model_name='review', name='content', field=models.TextField(
            blank=True, validators=[django.core.validators.MaxLengthValidator(1000)], verbose_name='Nội dung')),
    ]
