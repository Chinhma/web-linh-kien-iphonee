"""Duyệt đơn + trạng thái giao không thành công / hoàn hàng (SPEC_DUYET_DON_VA_TRANG_THAI).

- cancel_reason (chữ tự do) -> đổi tên thành cancel_note (giữ nguyên dữ liệu); cancel_reason mới là mã lựa chọn.
- Đơn online đang `pending` mà CHƯA thanh toán -> `awaiting_payment` (không vào hàng chờ duyệt).
- status_changed_at = thời điểm đổi trạng thái gần nhất (lấy từ lịch sử).
- Đơn đã hủy cũ: suy ra cancel_reason; đơn đang chờ hoàn tiền -> refund_status = pending_refund.
"""
from django.db import migrations, models
from django.db.models import Max


def forwards(apps, schema_editor):
    Order = apps.get_model('orders', 'Order')
    History = apps.get_model('orders', 'OrderStatusHistory')
    online = ['vnpay', 'momo', 'bank_transfer']
    # 1. Online chưa trả tiền: rời hàng chờ duyệt
    Order.objects.filter(status='pending', payment_method__in=online).exclude(payment_status='paid').update(
        status='awaiting_payment')
    # 2. Mốc đổi trạng thái gần nhất
    last = dict(History.objects.values('order_id').annotate(t=Max('created_at')).values_list('order_id', 't'))
    for order in Order.objects.only('pk', 'updated_at', 'created_at'):
        Order.objects.filter(pk=order.pk).update(status_changed_at=last.get(order.pk) or order.updated_at or order.created_at)
    # 3. Kiểu hủy của đơn cũ
    for order in Order.objects.filter(status='cancelled').only('pk', 'cancel_note', 'cancelled_by'):
        if 'quá hạn' in (order.cancel_note or '').lower():
            reason = 'payment_expired'
        elif order.cancelled_by == 'customer':
            reason = 'customer_cancelled'
        elif order.cancelled_by == 'admin':
            reason = 'rejected_by_admin'
        else:
            reason = 'other'
        Order.objects.filter(pk=order.pk).update(cancel_reason=reason)
    # 4. Đơn đang chờ hoàn tiền
    Order.objects.filter(payment_status='refund_pending', refund_status='none').update(refund_status='pending_refund')


def backwards(apps, schema_editor):
    Order = apps.get_model('orders', 'Order')
    Order.objects.filter(status='awaiting_payment').update(status='pending')
    Order.objects.filter(status__in=['delivery_failed', 'returning', 'returned']).update(status='cancelled')
    Order.objects.filter(refund_status='pending_refund').update(refund_status='none')


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0009_order_payment_code_order_refund_note_and_more'),
    ]

    operations = [
        migrations.RenameField(model_name='order', old_name='cancel_reason', new_name='cancel_note'),
        migrations.AlterField(model_name='order', name='cancel_note',
                              field=models.TextField(blank=True, verbose_name='Lý do hủy / từ chối')),
        migrations.AddField(model_name='order', name='cancel_reason', field=models.CharField(
            blank=True, choices=[('customer_cancelled', 'Khách hủy'), ('rejected_by_admin', 'Shop từ chối'),
                                 ('payment_expired', 'Quá hạn thanh toán'), ('other', 'Khác')],
            max_length=20, verbose_name='Kiểu hủy')),
        migrations.AddField(model_name='order', name='failed_reason', field=models.CharField(
            blank=True, max_length=255, verbose_name='Lý do giao không thành công')),
        migrations.AddField(model_name='order', name='status_changed_at', field=models.DateTimeField(
            blank=True, db_index=True, null=True, verbose_name='Đổi trạng thái lúc')),
        migrations.AddField(model_name='order', name='returned_at', field=models.DateTimeField(
            blank=True, null=True, verbose_name='Hoàn về shop lúc')),
        migrations.AlterField(model_name='order', name='status', field=models.CharField(
            choices=[('awaiting_payment', 'Chờ thanh toán'), ('pending', 'Chờ duyệt'), ('confirmed', 'Đã xác nhận'),
                     ('preparing', 'Đang chuẩn bị hàng'), ('shipping', 'Đang giao hàng'), ('delivered', 'Giao thành công'),
                     ('delivery_failed', 'Giao không thành công'), ('returning', 'Đang hoàn về shop'),
                     ('returned', 'Đã hoàn về shop'), ('cancelled', 'Đã hủy')],
            db_index=True, default='pending', max_length=20, verbose_name='Trạng thái')),
        migrations.AlterField(model_name='order', name='refund_status', field=models.CharField(
            choices=[('none', 'Không'), ('pending_refund', 'Cần hoàn tiền'), ('refunded', 'Đã hoàn tiền')],
            db_index=True, default='none', max_length=20, verbose_name='Hoàn tiền')),
        migrations.AddField(model_name='orderstatushistory', name='source', field=models.CharField(
            blank=True, choices=[('admin', 'Quản trị viên'), ('system', 'Hệ thống'), ('customer', 'Khách hàng'),
                                 ('payment', 'Cổng thanh toán')], max_length=10, verbose_name='Nguồn')),
        migrations.RunPython(forwards, backwards),
    ]
