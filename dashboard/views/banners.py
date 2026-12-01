"""Banner trang chủ: form thêm/sửa có xem trước trực tiếp + đổi thứ tự bằng ô nhập số.

Danh sách, xóa, bật/tắt và kéo thả dùng lại CRUD chung (crud.py / extra.toggle_field / extra.reorder).
"""
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.models import Banner
from core.permissions import staff_required

from ..forms import BannerForm, banner_image_warning


@staff_required
def banner_form(request, pk=None):
    instance = get_object_or_404(Banner, pk=pk) if pk else None
    form = BannerForm(request.POST or None, request.FILES or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        banner = form.save()  # không chọn file mới -> giữ file cũ (ClearableFileInput)
        messages.success(request, f'Đã lưu banner "{banner}".')
        warning = banner_image_warning(banner)
        if warning:
            messages.warning(request, warning)
        return redirect('dashboard:banner_add' if request.POST.get('save_add') else 'dashboard:banner_list')
    return render(request, 'dashboard/banner_form.html', {
        'form': form, 'instance': instance, 'menu': 'banner',
        'page_title': f'Sửa banner: {instance}' if instance else 'Thêm banner',
        'extra_crumb': str(instance) if instance else None,
    })


@staff_required
@require_POST
def banner_set_order(request, pk):
    """Cách dự phòng khi không kéo thả được: nhập số thứ tự trực tiếp trong bảng."""
    try:
        order = int(request.POST.get('display_order', ''))
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'message': 'Thứ tự phải là số.'}, status=400)
    if not 0 <= order <= 9999:
        return JsonResponse({'ok': False, 'message': 'Thứ tự từ 0 đến 9999.'}, status=400)
    get_object_or_404(Banner, pk=pk)
    Banner.objects.filter(pk=pk).update(display_order=order)
    return JsonResponse({'ok': True, 'message': 'Đã lưu thứ tự.', 'data': {'display_order': order}})
