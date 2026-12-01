from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('products', '0012_sale_price_lte')]

    operations = [
        migrations.AddField(model_name='product', name=f'rating_{n}', field=models.PositiveIntegerField(
            default=0, editable=False, verbose_name=f'Số lượt {n} sao'))
        for n in range(1, 6)
    ]
